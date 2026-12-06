"""Emit public NY Metro residential property records as newline-delimited JSON."""

import argparse
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


NYC = {
    "Bronx": ("BX", 2, "Bronx"),
    "Kings": ("BK", 3, "Brooklyn"),
    "New York": ("MN", 1, "New York"),
    "Queens": ("QN", 4, "Queens"),
    "Richmond": ("SI", 5, "Staten Island"),
}
SUBURBS = ("Nassau", "Suffolk", "Westchester", "Rockland")
NYC_HOST = "https://data.cityofnewyork.us"
NY_HOST = "https://data.ny.gov"
PLUTO = (NYC_HOST, "64uk-42ks")
ASSESSMENT = (NY_HOST, "7vem-aaz7")
NYC_ASSESSMENT = (NYC_HOST, "8y4t-faws")
NYC_SALES = (NYC_HOST, "usep-8jbt")
STATE_CENTROIDS = (
    "https://nysgeohub.ny.gov/arcgis/rest/services/Parcels/"
    "NYS_Tax_Parcel_Centroid_Points/FeatureServer/0"
)
RESIDENTIAL_ROLL = (
    "((property_class between 200 and 299 AND property_class != 242) "
    "OR property_class IN(411,416))"
)
SITE_ADDRESS = (
    "parcel_address_number IS NOT NULL AND parcel_address_street IS NOT NULL "
    "AND print_key_code IS NOT NULL AND swis_code IS NOT NULL"
)
NYC_HOUSING = "(unitsres > 0 OR landuse IN(1,2,3,4)) AND address IS NOT NULL"
CONDO_CLASSES = ("R1", "R2", "R3", "R4", "R6")
STREET_SUFFIXES = {
    "AVENUE": "AVE", "BOULEVARD": "BLVD", "CIRCLE": "CIR", "COURT": "CT",
    "DRIVE": "DR", "LANE": "LN", "LA": "LN", "PLACE": "PL", "ROAD": "RD",
    "STREET": "ST", "TERRACE": "TER", "TURNPIKE": "TPKE", "TRAIL": "TRL",
}


def cleaned(value):
    return " ".join(str(value).strip().split()) if value is not None else ""


def dollars(value):
    try:
        amount = Decimal(str(value))
        if amount.is_finite() and amount >= 1:
            return int(amount)
    except InvalidOperation:
        pass
    return None


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def dataset_url(dataset):
    return f"{dataset[0]}/d/{dataset[1]}"


def load_json(url, params=None):
    target = f"{url}?{urlencode(params)}" if params else url
    for attempt in range(3):
        try:
            try:
                request = Request(target, headers={"User-Agent": "Buggy Maps public property import/1.0"})
                with urlopen(request, timeout=45) as response:
                    payload = json.load(response)
            except URLError as exc:
                # Windows curl can validate certificates through Schannel on hosts
                # whose OpenSSL certificate store omits the applicable CA.
                curl = shutil.which("curl.exe") if isinstance(exc.reason, ssl.SSLCertVerificationError) else None
                if not curl:
                    raise
                result = subprocess.run(
                    [curl, "--silent", "--show-error", "--fail", "--max-time", "45", target],
                    capture_output=True, check=True,
                )
                payload = json.loads(result.stdout)

            if isinstance(payload, dict):
                if payload.get("errorCode") == "service-unavailable":
                    raise RuntimeError("Source reported service unavailable")
                if payload.get("error") or payload.get("errorCode"):
                    detail = payload.get("error") or payload.get("message")
                    raise ValueError(f"Source rejected query: {detail}")
            return payload
        except (URLError, TimeoutError, subprocess.CalledProcessError, RuntimeError) as exc:
            if isinstance(exc, HTTPError) and exc.code < 500 and exc.code not in (408, 429):
                try:
                    error = json.load(exc)
                except (ValueError, OSError):
                    error = {}
                raise ValueError(f"{url} rejected the query: {error.get('message') or exc.reason}") from exc
            if attempt == 2:
                raise RuntimeError(f"Could not retrieve {url}: {exc}") from exc
            delay = None
            if isinstance(exc, HTTPError):
                delay = exc.headers.get("Retry-After")
            time.sleep(min(int(delay), 30) if delay and delay.isdecimal() else 2 ** attempt)


def soda(dataset, **params):
    return load_json(f"{dataset[0]}/resource/{dataset[1]}.json", params)


@lru_cache(maxsize=4)
def source_date(dataset):
    metadata = load_json(f"{dataset[0]}/api/views/{dataset[1]}.json")
    modified = metadata.get("rowsUpdatedAt")
    return datetime.fromtimestamp(modified, timezone.utc).date().isoformat() if modified else None


def soda_rows(dataset, select, where, order, limit=None):
    offset = 0
    while limit is None or offset < limit:
        size = min(20000, limit - offset) if limit is not None else 20000
        params = {"$select": select, "$where": where, "$limit": size, "$offset": offset}
        if order:
            params["$order"] = order
        rows = soda(dataset, **params)
        if not isinstance(rows, list):
            raise ValueError("Unrecognized Socrata response")
        yield from rows
        if len(rows) < size:
            break
        offset += size


def arcgis_rows(source, where, fields):
    previous_id = 0
    while True:
        page = load_json(f"{source}/query", {
            "f": "json", "where": f"({where}) AND OBJECTID > {previous_id}",
            "outFields": f"OBJECTID,{fields}", "outSR": 4326, "returnGeometry": "true",
            "orderByFields": "OBJECTID ASC", "resultType": "standard", "resultRecordCount": 20000,
        })
        rows = page.get("features")
        if not isinstance(rows, list):
            raise ValueError("Unrecognized ArcGIS response")
        yield from rows
        if not page.get("exceededTransferLimit"):
            break
        if not rows:
            raise RuntimeError("ArcGIS returned an empty page before the end of the result")
        last_id = rows[-1]["attributes"]["OBJECTID"]
        if last_id <= previous_id:
            raise RuntimeError("ArcGIS repeated the prior page")
        previous_id = last_id


def zip_code(value):
    match = re.fullmatch(r"([0-9]{5})(?:-[0-9]{4})?", cleaned(value))
    return match[1] if match and match[1] != "00000" else None


def coordinate_fields(latitude, longitude, source):
    try:
        lat, lon = float(latitude), float(longitude)
        if 40 <= lat <= 42 and -75 <= lon <= -71:
            return {"latitude": round(lat, 7), "longitude": round(lon, 7), "locationSourceUrl": source}
    except (TypeError, ValueError):
        pass
    return {}


def stable_id(county, parcel):
    return f"ny:{county.lower().replace(' ', '-')}:{quote(parcel, safe='-._')}"


def housing_record(county, parcel, address, source, property_type, level, **fields):
    record = {
        "id": stable_id(county, parcel), "parcelId": parcel, "region": "ny-metro",
        "county": county, "address": address, "state": "NY", "propertyType": property_type,
        "recordLevel": level, "sourceUrl": source, **fields,
    }
    return {key: value for key, value in record.items() if value is not None and value != ""}


def bbl(boro, block, lot):
    try:
        boro, block, lot = int(boro), int(block), int(lot)
    except (TypeError, ValueError):
        return None
    if 1 <= boro <= 5 and 0 < block <= 99999 and 0 < lot <= 9999:
        return f"{boro}{block:05d}{lot:04d}"
    return None


def sale_index(borough, max_rows):
    if max_rows is not None:
        return {}
    sales = {}
    where = f"borough = {literal(borough)} AND sale_price > 0 AND sale_date IS NOT NULL"
    for row in soda_rows(NYC_SALES, "borough,block,lot,apartment_number,sale_price,sale_date",
                         where, "block,lot,sale_date,:id"):
        parcel = bbl(row.get("borough"), row.get("block"), row.get("lot"))
        sold_on = cleaned(row.get("sale_date"))[:10]
        price = dollars(row.get("sale_price"))
        if parcel and price and sold_on:
            key = (parcel, clean_unit(row.get("apartment_number")))
            previous = sales.get(key)
            if not previous or previous[0] < sold_on:
                sales[key] = (sold_on, price)
            elif previous[0] == sold_on and previous[1] != price:
                # Multiple transfers on the same day may describe different interests.
                sales[key] = (sold_on, None)
    return sales


def clean_unit(value):
    return cleaned(value).upper().lstrip("#").strip()


def sale_fields(sales, parcel, unit=None):
    # A co-op unit's sale must never become the sale price of the whole building.
    # Separately taxed condo parcels can have a sale that omits the apartment label.
    sale = sales.get((parcel, clean_unit(unit)))
    if unit and not sale:
        sale = sales.get((parcel, ""))
    if sale and sale[1]:
        return {"lastSaleDate": sale[0], "lastSalePriceUsd": sale[1], "lastSaleSourceUrl": dataset_url(NYC_SALES)}
    return {}


def nyc_property_type(row):
    code = cleaned(row.get("bldgclass"))
    if code in ("A8", "C6", "C8", "CC", "D0", "D4", "R9"):
        return "coop"
    if cleaned(row.get("condono")) not in ("", "0"):
        return "condo"
    if code == "A5":
        return "townhouse"
    if code.startswith("A"):
        return "single_family"
    if code[:1] in ("B", "C", "D") or dollars(row.get("unitsres")) not in (None, 1):
        return "multifamily"
    return "residential"


def nyc_core(county, limit, audit):
    code, _, city = NYC[county]
    pluto_url = dataset_url(PLUTO)
    pluto_date = source_date(PLUTO)
    where = f"borough = {literal(code)} AND {NYC_HOUSING}"
    audit["plutoSource"] = soda(PLUTO, **{"$select": "count(*) as total", "$where": where})[0]["total"]
    for row in soda_rows(PLUTO, "bbl,address,zipcode,bldgclass,unitsres,assesstot,latitude,longitude,condono",
                         where, "bbl,:id", limit):
        audit["plutoRead"] += 1
        parcel = cleaned(row.get("bbl")).partition(".")[0]
        address = cleaned(row.get("address"))
        if not re.fullmatch(r"[1-5][0-9]{9}", parcel) or not re.match(r"\d", address):
            audit["skippedInvalidAddressOrId"] += 1
            continue
        location = coordinate_fields(row.get("latitude"), row.get("longitude"), pluto_url)
        prop_type = nyc_property_type(row)
        audit["plutoImported"] += 1
        yield housing_record(county, parcel, address, pluto_url, prop_type,
                             "building" if prop_type in ("condo", "coop", "multifamily") else "parcel",
                             city=city, zip=zip_code(row.get("zipcode")), sourceDate=pluto_date,
                             assessedValueUsd=dollars(row.get("assesstot")), **location)


def read_core(county, rows_path):
    with rows_path.open(encoding="utf-8-sig") as source:
        for line in source:
            row = json.loads(line)
            if row.get("county") != county or row.get("region") != "ny-metro":
                raise ValueError("Core input contains records from another jurisdiction")
            yield row


def nyc_records(county, limit, audit, include_enrichment, core_path=None, skip_sales=False):
    _, borough, city = NYC[county]
    core = read_core(county, core_path) if core_path else nyc_core(county, limit, audit)
    if not include_enrichment:
        yield from core
        return

    sales = {} if skip_sales else sale_index(borough, limit)
    pluto_url, assessment_url = dataset_url(PLUTO), dataset_url(NYC_ASSESSMENT)
    condo_locations = {}
    for row in core:
        if core_path:
            audit["coreInput"] += 1
        parcel = row["parcelId"]
        if row["propertyType"] in ("condo", "coop") and row.get("latitude") is not None:
            location = coordinate_fields(row["latitude"], row["longitude"], pluto_url)
            # A unit inherits the building point only from a unique condo or co-op
            # on the same tax block and at the same normalized street address.
            key = (parcel[:6], street_key(row["address"], city))
            select_unique(condo_locations, key, location)
        # A condo billing lot and a co-op building can both refer to a group
        # of independently transferred homes. Display sale amounts at unit level.
        recorded_sale = {} if row["propertyType"] in ("condo", "coop") else sale_fields(sales, parcel)
        yield {**row, **recorded_sale}

    fields = "parid,boro,block,lot,housenum_lo,street_name,aptno,zip_code,finacttot"
    where = (
        f"boro = {borough} AND rectype = 1 AND period = 3 AND aptno IS NOT NULL AND condo_number > 0 "
        f"AND bldg_class IN({','.join(map(literal, CONDO_CLASSES))})"
    )
    assessment_date = source_date(NYC_ASSESSMENT)
    published = date.fromisoformat(assessment_date)
    fiscal_year = published.year + (published.month >= 7)
    # The public assessment dataset retains several years. Its September
    # publication is for the fiscal year ending the following June.
    for row in soda_rows(NYC_ASSESSMENT, fields, f"{where} AND year = {literal(fiscal_year)}",
                         "parid,:id" if limit is None else None, limit):
        audit["condoSource"] += 1
        parcel = bbl(row.get("boro"), row.get("block"), row.get("lot"))
        number, street, unit = (cleaned(row.get(field)) for field in ("housenum_lo", "street_name", "aptno"))
        if not parcel or not number or not street or not unit or not re.match(r"\d", number):
            audit["skippedInvalidAddressOrId"] += 1
            continue
        unit_address = f"{number} {street}"
        audit["condoImported"] += 1
        yield housing_record(
            county, parcel, unit_address, assessment_url, "condo", "unit",
            unit=unit, city=city, zip=zip_code(row.get("zip_code")), sourceDate=assessment_date,
            sourceYear=fiscal_year, assessedValueUsd=dollars(row.get("finacttot")),
            **(condo_locations.get((parcel[:6], street_key(unit_address, city))) or {}), **sale_fields(sales, parcel, unit),
        )


def street_key(address, municipality):
    tokens = re.findall(r"[A-Z0-9-]+", address.upper())
    if not tokens or not re.match(r"\d", tokens[0]):
        return None
    if len(tokens) > 1:
        tokens[-1] = STREET_SUFFIXES.get(tokens[-1], tokens[-1])
    town = re.sub(r"^(?:TOWN|CITY|VILLAGE) OF ", "", cleaned(municipality).upper())
    return (" ".join(tokens), town) if town else None


def property_address(row):
    number = cleaned(row.get("parcel_address_number"))
    street = cleaned(row.get("parcel_address_street"))
    suffix = cleaned(row.get("parcel_address_suff"))
    return f"{number}{suffix} {street}" if re.match(r"\d", number) and street else None


def parcel_key(swis, print_key):
    return (cleaned(swis), cleaned(print_key).upper())


def select_unique(locations, key, entry):
    if key:
        if key in locations and locations[key] != entry:
            locations[key] = None
        else:
            locations[key] = entry


def parcel_locations(county, sample):
    locations = {}
    where = f"COUNTY_NAME = {literal(county)} AND SWIS IS NOT NULL AND PRINT_KEY IS NOT NULL"
    if sample is not None:
        keys = {parcel_key(row.get("swis_code"), row.get("print_key_code")) for row in sample}
        if not keys:
            return {}
        allowed = [f"(SWIS = {literal(swis)} AND PRINT_KEY = {literal(print_key)})" for swis, print_key in sorted(keys)]
        where += " AND (" + " OR ".join(allowed) + ")"
    fields = "SWIS,PRINT_KEY,LOC_ZIP,LOC_UNIT,PROP_CLASS,BLDG_STYLE_DESC"
    for row in arcgis_rows(STATE_CENTROIDS, where, fields):
        attr, centroid = row["attributes"], row.get("geometry") or {}
        key = parcel_key(attr.get("SWIS"), attr.get("PRINT_KEY"))
        location = coordinate_fields(centroid.get("y"), centroid.get("x"), STATE_CENTROIDS)
        location.update({"zip": zip_code(attr.get("LOC_ZIP")), "unit": cleaned(attr.get("LOC_UNIT")),
                         "class_code": cleaned(attr.get("PROP_CLASS")).upper(),
                         "building_style": cleaned(attr.get("BLDG_STYLE_DESC")).upper()})
        select_unique(locations, key, location)
    return locations


def suburbs_property_type(code, desc, class_code, building_style):
    ownership = class_code[-1:] if re.fullmatch(r"[0-9]{3}[A-Z]", class_code) else ""
    if ownership in ("P", "Q") or "COOPERATIVE" in desc or "CO-OP" in desc:
        return "coop"
    if ownership in ("C", "D") or "CONDOMINIUM" in desc:
        return "condo"
    if "TOWNHOUSE" in desc or "TOWNHOUSE" in building_style or "TOWN HOUSE" in building_style:
        return "townhouse"
    if code in ("210", "215", "250", "260", "270"):
        return "single_family"
    if code in ("220", "230", "271", "281", "411", "416"):
        return "multifamily"
    return "residential"


def suburban_records(county, limit, audit, include_enrichment):
    county_where = f"county_name = {literal(county)}"
    year = soda(ASSESSMENT, **{"$select": "max(roll_year) as latest", "$where": county_where})[0].get("latest")
    if not year:
        raise RuntimeError(f"Assessment roll has no year for {county}")
    where = f"{county_where} AND roll_year = {int(year)} AND {RESIDENTIAL_ROLL} AND {SITE_ADDRESS}"
    audit["assessmentSource"] = soda(ASSESSMENT, **{"$select": "count(*) as total", "$where": where})[0]["total"]
    fields = ("swis_code,print_key_code,parcel_address_number,parcel_address_street,parcel_address_suff,"
              "municipality_name,property_class,property_class_description,assessment_total")
    rows = soda_rows(ASSESSMENT, fields, where, "swis_code,print_key_code,:id", limit)
    sample = list(rows) if limit is not None else None
    locations = {}
    if include_enrichment:
        locations = parcel_locations(county, sample)
    assessment_date, url = source_date(ASSESSMENT), dataset_url(ASSESSMENT)
    for row in sample if sample is not None else rows:
        audit["assessmentRead"] += 1
        address = property_address(row)
        swis, print_key = parcel_key(row.get("swis_code"), row.get("print_key_code"))
        if not address or not re.fullmatch(r"\d{6}", swis) or not print_key:
            audit["skippedInvalidAddressOrId"] += 1
            continue
        city = cleaned(row.get("municipality_name"))
        location = {**(locations.get((swis, print_key)) or {})}
        prop_type = suburbs_property_type(
            cleaned(row.get("property_class")), cleaned(row.get("property_class_description")).upper(),
            location.pop("class_code", ""), location.pop("building_style", ""),
        )
        city = location.pop("city", None) or city
        audit["assessmentImported"] += 1
        yield housing_record(
            county, f"{swis}:{print_key}", address, url, prop_type,
            "unit" if location.get("unit") and prop_type in ("condo", "coop") else
            "building" if prop_type in ("coop", "condo", "multifamily") else "parcel",
            city=city, sourceDate=assessment_date, sourceYear=int(year),
            assessedValueUsd=dollars(row.get("assessment_total")), **location,
        )


def enrich_suburban_core(county, rows_path, audit):
    locations = parcel_locations(county, None)
    for row in read_core(county, rows_path):
        swis, print_key = row["parcelId"].split(":", 1)
        location = {**(locations.get((swis, print_key)) or {})}
        class_code = location.pop("class_code", "")
        style = location.pop("building_style", "")
        prop_type = suburbs_property_type(class_code[:3], "", class_code, style)
        if prop_type in ("coop", "condo", "townhouse"):
            row["propertyType"] = prop_type
        if row["propertyType"] in ("condo", "coop"):
            row["recordLevel"] = "unit" if location.get("unit") else "building"
        audit["coreInput"] += 1
        yield {**row, **{key: value for key, value in location.items() if value}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--county", choices=(*NYC, *SUBURBS), help="Import one county. Default is all nine.")
    parser.add_argument("--limit", type=int, help="Read at most this many rows per source in each county for a preview.")
    parser.add_argument("--core-only", action="store_true", help="Import core lot/assessment records before secondary sources.")
    parser.add_argument("--enrich-core", type=Path, help="Supplement a complete core NDJSON file for one county.")
    parser.add_argument("--skip-sales", action="store_true", help="Run NYC condo enrichment separately from rolling sales.")
    args = parser.parse_args()
    if args.limit is not None and not 1 <= args.limit <= 100:
        parser.error("--limit must be between 1 and 100; omit it to read the full sources")
    if args.enrich_core and (not args.county or args.core_only or args.limit):
        parser.error("--enrich-core requires one --county and a complete core file")

    for county in [args.county] if args.county else (*NYC, *SUBURBS):
        audit = Counter()
        ids = set()
        try:
            if county in NYC:
                rows = nyc_records(county, args.limit, audit, not args.core_only, args.enrich_core, args.skip_sales)
            elif args.enrich_core:
                rows = enrich_suburban_core(county, args.enrich_core, audit)
            else:
                rows = suburban_records(county, args.limit, audit, not args.core_only)
            for row in rows:
                if row["id"] in ids:
                    audit["duplicateIds"] += 1
                    continue
                ids.add(row["id"])
                audit["outputRows"] += 1
                audit["mappedRows"] += int("latitude" in row)
                audit[f'{row["recordLevel"]}Rows'] += 1
                print(json.dumps(row, ensure_ascii=True, separators=(",", ":")))
        except (ValueError, RuntimeError, OSError) as exc:
            print(f"{county}: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"county": county, "sample": args.limit is not None,
                          "coreOnly": args.core_only, "skipSales": args.skip_sales, **audit}), file=sys.stderr)
        if args.limit is None:
            for source, actual in (("plutoSource", "plutoRead"), ("assessmentSource", "assessmentRead")):
                if source in audit and int(audit[source]) != audit[actual]:
                    print(f"{county}: {actual} does not reconcile to the provider count", file=sys.stderr)
                    return 1
        if not ids:
            print(f"{county}: no importable residential records", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Stream public, situs-only Broward residential property records as NDJSON."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
from itertools import islice
import io
import json
import math
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
import zipfile


DOR = "https://www.floridarevenue.com"
DOR_DIRECTORY = "/property/dataportal/Documents/PTO Data Portal/Tax Roll Data Files"
ADDRESS_SOURCE = "https://www.arcgis.com/home/item.html?id=c415a6976be14c4898911cae7137c7da"
ADDRESS_QUERY = "https://services.arcgis.com/JMAJrTsHNLrSsWf5/arcgis/rest/services/OpenDataAddressPoints/FeatureServer/0/query"
CENTROID_SOURCE = "https://www.arcgis.com/home/item.html?id=0307355f1818412fa97fbde39b30f640"
CENTROID_QUERY = "https://services9.arcgis.com/Gh9awoU677aKree0/arcgis/rest/services/Florida_Statewide_Parcel_Centroid_Version/FeatureServer/0/query"
PROPERTY_TYPES = {
    "001": "single_family",
    "002": "residential",
    "003": "multifamily",
    "004": "condo",
    "005": "coop",
    "006": "residential",
    "007": "residential",
    "008": "multifamily",
    "009": "residential",
}
SITUS_NUMBER = re.compile(r"^[1-9]\d*(?:[A-Z]|-\d+)?\s")
FOLIO = re.compile(r"^[A-Z0-9]{12}$")
WITHHELD = re.compile(r"\b(?:CONFIDENTIAL|REDACTED|WITHHELD|PROTECTED(?: ADDRESS| RECORD)|PUBLIC RECORDS EXEMPT)\b", re.I)
ZIP = re.compile(r"^(\d{5})(?:-?\d{4})?$")
UNIT_PREFIX = re.compile(r"^(?:#\s*|(?:APT|UNIT)\.?\s+)", re.I)


def request_json(url):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={"Accept": "application/json;odata=nometadata"}), timeout=35) as response:
                data = json.load(response)
            if "error" in data:
                raise ValueError(f"Source API returned an error: {data['error'].get('code', 'unknown')}")
            return data
        except HTTPError as error:
            if attempt == 2 or error.code not in (429, 500, 502, 503, 504):
                raise
        except OSError:
            if attempt == 2:
                raise
        time.sleep(2 ** attempt)


def dor_directory(path, collection, fields):
    address = f"{DOR}/property/dataportal/_api/web/GetFolderByServerRelativeUrl('{quote(path)}')/{collection}"
    return request_json(f"{address}?{urlencode({'$select': fields})}")["value"]


def current_archive(kind):
    directory = f"{DOR_DIRECTORY}/{kind}"
    folders = dor_directory(directory, "Folders", "Name,ServerRelativeUrl")
    current = sorted((row for row in folders if re.fullmatch(r"20\d\d[FP]", row["Name"])),
                     key=lambda row: (row["Name"][:4], row["Name"].endswith("F")), reverse=True)
    for folder in current:
        files = dor_directory(folder["ServerRelativeUrl"], "Files", "Name,ServerRelativeUrl,TimeLastModified,Length")
        for archive in files:
            if re.fullmatch(rf"Broward 16 (?:Final|Preliminary) {kind} 20\d\d\.zip", archive["Name"], re.I):
                return archive
    raise ValueError(f"DOR public directory contains no Broward {kind} archive")


def source_url(archive):
    return DOR + quote(archive["ServerRelativeUrl"])


@contextmanager
def records(archive, cache_dir, required_columns):
    destination = cache_dir / archive["Name"]
    length = int(archive["Length"])
    if not destination.exists() or destination.stat().st_size != length:
        partial = destination.with_suffix(".partial")
        print(f"Downloading {archive['Name']} ({length:,} bytes)", file=sys.stderr)
        try:
            with urlopen(source_url(archive), timeout=120) as response, partial.open("wb") as output:
                shutil.copyfileobj(response, output, length=256 * 1024)
            if partial.stat().st_size != length:
                raise ValueError(f"Incomplete download for {archive['Name']}")
            partial.replace(destination)
        finally:
            partial.unlink(missing_ok=True)
    with zipfile.ZipFile(destination) as compressed:
        [member] = [name for name in compressed.namelist() if name.lower().endswith(".csv")]
        with compressed.open(member) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="cp1252", newline=""))
            header = [field.lstrip("\xef\xbb\xbfï»¿") for field in next(reader)]
            positions = [header.index(field) for field in required_columns]
            yield (tuple(row[index].strip() for index in positions) for row in reader if len(row) == len(header))


def get_zip(value):
    match = ZIP.fullmatch(value or "")
    return match.group(1) if match and match.group(1) != "00000" else None


def number(value):
    return int(value) if value.isascii() and value.isdigit() else 0


def sale(qualification, multi_parcel, condition, year, month, amount, source_year):
    if qualification not in ("01", "02") or multi_parcel or condition != "I":
        return None
    if not (1950 <= number(year) <= source_year and 1 <= number(month) <= 12 and number(amount) > 0):
        return None
    return (number(year), number(month), number(amount))


def sales_from_archive(archive, cache_dir):
    latest = {}
    years = ("PARCEL_ID", "QUAL_CD", "MULTI_PAR_SAL", "VI_CD", "SALE_YR", "SALE_MO", "SALE_PRC", "ASMNT_YR")
    with records(archive, cache_dir, years) as rows:
        for folio, *fields, roll_year in rows:
            candidate = sale(*fields, number(roll_year))
            if candidate and (folio not in latest or candidate[:2] > latest[folio][:2]):
                latest[folio] = candidate
    return latest


def arcgis(endpoint, **params):
    return request_json(f"{endpoint}?{urlencode({'f': 'json', **params})}")


def point_features(endpoint, columns, **params):
    payload = arcgis(endpoint, outFields=f"OBJECTID,{columns}", returnGeometry="true", outSR=4326, **params)
    if payload.get("exceededTransferLimit"):
        raise ValueError("Broward GIS batch exceeded the transfer limit")
    return payload["features"]


def canon(value):
    return " ".join(re.sub(r"[^A-Z0-9 -]", "", (value or "").upper()).split())


def groups(values, size):
    iterator = iter(values)
    while group := list(islice(iterator, size)):
        yield group


def coordinates_limited(homes):
    for batch in groups(homes, 20):
        folios = ",".join(f"'{home['parcelId']}'" for home in batch)
        addresses = ",".join("'" + home["address"].replace("'", "''") + "'" for home in batch)
        yield from point_features(ADDRESS_QUERY, "FOLIONUMBER,SITUSFULLADDRESS,ZIPCODE,CITYNAME",
                                  where=f"FOLIONUMBER IN ({folios}) OR SITUSFULLADDRESS IN ({addresses})")


def coordinates_countywide(endpoint, label, where, columns, page_size):
    ids = arcgis(endpoint, where=where, returnIdsOnly="true")["objectIds"]
    print(f"{label} returned {len(ids):,} Broward point IDs", file=sys.stderr)

    def fetch_batch(batch):
        features = point_features(endpoint, columns, where=f"({where}) AND OBJECTID BETWEEN {batch[0]} AND {batch[-1]}",
                                  resultRecordCount=page_size)
        if {item["attributes"]["OBJECTID"] for item in features} != set(batch):
            raise ValueError(f"{label} point IDs changed during download. Retry against a stable snapshot.")
        return features

    with ThreadPoolExecutor(max_workers=4) as workers:
        for page_number, page in enumerate(workers.map(fetch_batch, groups(sorted(ids), page_size)), start=1):
            if page_number % 100 == 0:
                print(f"Retrieved {page_number * page_size:,} of {len(ids):,} {label} points", file=sys.stderr)
            yield from page


def point(feature):
    shape = feature.get("geometry") or {}
    lat, lon = shape.get("y"), shape.get("x")
    if (isinstance(lat, (float, int)) and isinstance(lon, (float, int))
            and 25.9 <= lat <= 26.4 and -81.0 <= lon <= -79.9):
        return lat, lon
    return None


def remember(points, key, location):
    if key not in points:
        points[key] = location
    elif points[key] and math.dist(points[key], location) > 0.0002:
        points[key] = None


def index_coordinates(features):
    points = {}

    for feature in features:
        item = feature["attributes"]
        location = point(feature)
        if not location:
            continue
        folio = (item.get("FOLIONUMBER") or "").strip()
        if FOLIO.fullmatch(folio):
            remember(points, ("folio", folio), location)
        street = canon(item.get("SITUSFULLADDRESS"))
        city = canon(item.get("CITYNAME"))
        zip_code = get_zip(str(item.get("ZIPCODE") or ""))
        if street and zip_code:
            remember(points, ("zip", street, zip_code), location)
        if street and city:
            remember(points, ("city", street, city), location)
    return points


def parcel_centroids_countywide():
    index = {}
    for feature in coordinates_countywide(CENTROID_QUERY, "FloridaGIO parcel centroids", "CO_NO = 16",
                                          "PARCELNO,PARCEL_ID,CO_NO", 2000):
        item = feature["attributes"]
        folio = (item.get("PARCEL_ID") or "").strip()
        # PARCELNO independently identifies the source geometry's folio. Require agreement with the roll ID.
        if item.get("CO_NO") == 16 and FOLIO.fullmatch(folio) and folio == item.get("PARCELNO"):
            if location := point(feature):
                remember(index, folio, location)
    return index


def broward_homes(archive, sales_archive, sales, cache_dir, counts):
    columns = ("PARCEL_ID", "ASMNT_YR", "DOR_UC", "AV_NSD", "PHY_ADDR1", "PHY_ADDR2", "PHY_CITY", "PHY_ZIPCD",
               "OWN_NAME", "QUAL_CD1", "MULTI_PAR_SAL1", "VI_CD1", "SALE_YR1", "SALE_MO1", "SALE_PRC1",
               "QUAL_CD2", "MULTI_PAR_SAL2", "VI_CD2", "SALE_YR2", "SALE_MO2", "SALE_PRC2")
    nals_url = source_url(archive)
    sales_url = source_url(sales_archive)
    with records(archive, cache_dir, columns) as rows:
        for folio, year, use, assessed, address, unit, city, zip_raw, owner_status, *roll_sales in rows:
            counts["all"] += 1
            property_type = PROPERTY_TYPES.get(use)
            if not property_type:
                continue
            counts["residential"] += 1
            if (not SITUS_NUMBER.match(address) or not FOLIO.fullmatch(folio)
                    or any(WITHHELD.search(field) for field in (owner_status, address, unit))):
                counts["excluded"] += 1
                continue
            unit = UNIT_PREFIX.sub("", unit).strip()
            source_year = number(year)
            home = {
                "id": f"fl-12011-{folio}", "region": "broward", "county": "Broward", "state": "FL",
                "address": address.title(), "parcelId": folio, "propertyType": property_type,
                "recordLevel": "unit" if unit else ("building" if property_type == "multifamily" else "parcel"),
                "sourceUrl": nals_url, "sourceDate": archive["TimeLastModified"][:10], "sourceYear": source_year,
            }
            if city:
                home["city"] = city.title()
            if unit:
                home["unit"] = unit
            if zip_code := get_zip(zip_raw):
                home["zip"] = zip_code
            if assessed_value := number(assessed):
                home["assessedValueUsd"] = assessed_value
            recent = sales.get(folio)
            sale_source = sales_url
            for fields in (roll_sales[:6], roll_sales[6:]):
                candidate = sale(*fields, source_year)
                if candidate and (recent is None or candidate[:2] > recent[:2]):
                    recent, sale_source = candidate, nals_url
            if recent:
                home["lastSalePriceUsd"] = recent[2]
                home["lastSaleMonth"] = f"{recent[0]:04d}-{recent[1]:02d}"
                home["lastSaleSourceUrl"] = sale_source
            yield home


def export(cache_dir, limit, with_locations, with_centroids):
    counts = {"all": 0, "residential": 0, "excluded": 0, "emitted": 0, "mapped": 0, "sales": 0}
    nal = current_archive("NAL")
    sdf = current_archive("SDF")
    sales = sales_from_archive(sdf, cache_dir)
    homes = broward_homes(nal, sdf, sales, cache_dir, counts)
    if limit is not None:
        homes = list(islice(homes, limit))
    points = {}
    centroids = {}
    if with_locations:
        features = (coordinates_countywide(ADDRESS_QUERY, "Broward GIS", "1=1",
                                           "FOLIONUMBER,SITUSFULLADDRESS,ZIPCODE,CITYNAME", 1000)
                    if limit is None else coordinates_limited(homes))
        points = index_coordinates(features)
        if with_centroids and limit is None:
            centroids = parcel_centroids_countywide()
    for home in homes:
        address = canon(home["address"])
        folio_key = ("folio", home["parcelId"])
        zip_key = ("zip", address, home.get("zip"))
        city_key = ("city", address, canon(home.get("city")))
        # Ambiguous exact matches remain ambiguous. A lower-fidelity match cannot override them.
        location = next((points[key] for key in (folio_key, zip_key, city_key) if key in points), None)
        location_source = ADDRESS_SOURCE
        if location is None and (centroid := centroids.get(home["parcelId"])):
            location = centroid
            location_source = CENTROID_SOURCE
        if location:
            home["latitude"], home["longitude"] = location
            home["locationSourceUrl"] = location_source
            counts["mapped"] += 1
        counts["emitted"] += 1
        counts["sales"] += "lastSalePriceUsd" in home
        print(json.dumps(home, ensure_ascii=True, separators=(",", ":")))
    print(json.dumps({"county": "Broward", "partial": limit is not None, **counts}), file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--county", type=str.title, choices=["Broward"], default="Broward")
    parser.add_argument("--limit", type=int, help="Read only enough NAL rows for this many normalized results")
    parser.add_argument("--skip-locations", action="store_true", help="Generate the address index without map coordinates")
    parser.add_argument("--skip-parcel-centroids", action="store_true", help="Use only county address-point coordinates")
    parser.add_argument("--cache-dir", type=Path, help="Cache raw official ZIP downloads outside the repository")
    options = parser.parse_args()
    if options.limit is not None and options.limit <= 0:
        parser.error("--limit must be positive")
    if options.cache_dir:
        options.cache_dir.mkdir(parents=True, exist_ok=True)
        export(options.cache_dir, options.limit, not options.skip_locations, not options.skip_parcel_centroids)
    else:
        with tempfile.TemporaryDirectory(prefix="buggy-broward-") as temp_dir:
            export(Path(temp_dir), options.limit, not options.skip_locations, not options.skip_parcel_centroids)


if __name__ == "__main__":
    main()

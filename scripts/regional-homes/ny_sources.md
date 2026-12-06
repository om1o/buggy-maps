# New York residential property sources

Run from the Buggy Maps repository root. The importer writes NDJSON to standard output and one coverage summary per county to standard error. Redirect production imports to a temporary file and reserve the final filename for a successful exit. A failed acquisition may leave partial output.

    python scripts/regional-homes/ny.py --county "New York" --limit 12
    python scripts/regional-homes/ny.py --county "Rockland" --core-only
    python scripts/regional-homes/ny.py --county "Rockland" --enrich-core Rockland.core.ndjson

Omit the county to process all nine counties. Omit the limit for complete source pages. The core option provides a resumable property snapshot. The enrichment option reads that snapshot without downloading the core rows again. The core has NYC property coordinates. It has assessment street addresses and values for Nassau, Suffolk, Westchester, and Rockland. Enrichment adds official parcel centroids and available ZIP or unit fields in the suburbs. It adds NYC condo tax lots and eligible recorded sales. Use `--skip-sales` to acquire condo assessments separately when the sales source is unavailable. Preview runs sample each source separately and omit the NYC sales download.

| Source | Fields and coverage |
| --- | --- |
| [NYC Planning PLUTO](https://data.cityofnewyork.us/d/64uk-42ks) | Tax lot, street address, ZIP, building class, assessed value, and published lot point across all five boroughs. Condo billing lots and co-ops can be building records. |
| [NYC Finance assessed values](https://data.cityofnewyork.us/d/8y4t-faws) | Residential condo tax lots with published apartment labels and final actual assessed values. Points can be inherited from a unique matching PLUTO building on the same tax block. |
| [NYC Finance rolling sales](https://data.cityofnewyork.us/d/usep-8jbt) | Most recent positive recorded consideration in the rolling file for a matched tax lot and applicable unit. The price can reflect a transfer and is not an asking price or a market estimate. |
| [New York assessment rolls](https://data.ny.gov/d/7vem-aaz7) | Latest available local roll for each suburban county. Includes site addresses and assessed values. Filters to residential codes and codes 411 and 416 under the [state classification](https://www.tax.ny.gov/research/property/assess/manuals/prclas.htm). Municipality names can differ from postal city names. |
| [New York statewide parcel centroids](https://nysgeohub.ny.gov/arcgis/rest/services/Parcels/NYS_Tax_Parcel_Centroid_Points/FeatureServer/0) | Parcel points, ZIPs, and unit labels where available. Joins on both SWIS and print key. The state's public centroid dataset includes Nassau and differs from the state's public polygon collection. County parcel boundaries are outside this import. |

The source queries select property facts and omit owner, mailing and contact fields. The publisher's [NYC Open Data terms](https://cityofnewyork.github.io/opendatatsm/publicpolicies.html) and [OPEN NY terms](https://data.ny.gov/dataset/OPEN-NY-Terms-Of-Use/77gx-ii52) apply. Credit the New York State Office of Information Technology Services Geospatial Services and the Office of Real Property Tax Services for the [parcel centroid program](https://gis.ny.gov/parcels). Parcel centroids are planning locations and may fall away from a building or driveway.

Coverage measures published, identifiable parcels and assessed condo units. A record without a usable street address and stable source ID cannot appear in address search. Ambiguous geometry stays unlocated. Co-op and rental units often share a building or tax lot and have no individual assessment record. The NY suburb import has no automated recorded-sales source.

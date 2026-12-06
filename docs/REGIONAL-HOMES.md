# Regional homes in Buggy Maps

Open **Regional homes** from the Miami map. Choose **New York Metro** or **Greater Fort Lauderdale**. Search by street address, town, borough or ZIP, filter by property type, or select **Search this area** on the map. The coverage panel shows imported records and mappable records by county. An apartment building can have one building record and additional unit records where the public source identifies them.

Asking prices require a current approved listing feed. The property cards separately label assessed values and recorded sale prices. **For sale** shows the public search links while verified listing data is unavailable in Buggy Maps. This feature covers for-sale listings. The existing trip and school planning tools cover Miami-Dade.

## Build the local index

Python 3.8+ with SQLite FTS5 is required. Run from the Buggy Maps checkout. On Windows the default index is `%LOCALAPPDATA%\BuggyMaps\regional-homes.sqlite3`. On macOS and Linux it is `~/.local/share/BuggyMaps/regional-homes.sqlite3`. Use `--db PATH` before the `regional_homes.py` command to use a different index. Pass `--regional-db PATH` when starting `run.py` to read that index.

Generate one complete UTF-8 NDJSON file per jurisdiction before importing it. Check the importer audit on stderr and compare counts with the upstream source. `--limit` is for inspection and `--core-only` in the New York importer prioritizes assessment records. A county replacement is atomic and retains the preceding snapshot on import failure.

```powershell
$records = Join-Path ([IO.Path]::GetTempPath()) 'buggy-regional-records'
New-Item -ItemType Directory -Force $records | Out-Null
foreach ($county in 'Bronx','Kings','New York','Queens','Richmond','Nassau','Suffolk','Westchester','Rockland') {
    $rows = Join-Path $records "$county.ndjson"
    python -B scripts/regional-homes/ny.py --county $county | Set-Content -Encoding utf8 $rows
    if ($LASTEXITCODE -ne 0) { throw "Source import failed for $county" }
    python -B regional_homes.py import-homes ny-metro $county $rows
    if ($LASTEXITCODE -ne 0) { throw "Index import failed for $county" }
}
$rows = Join-Path $records 'Broward.ndjson'
python -B scripts/regional-homes/fl.py --county Broward --cache-dir $records | Set-Content -Encoding utf8 $rows
if ($LASTEXITCODE -ne 0) { throw 'Source import failed for Broward' }
python -B regional_homes.py import-homes broward Broward $rows
if ($LASTEXITCODE -ne 0) { throw 'Index import failed for Broward' }
python -B run.py
```

The sources publish different vintages and levels of detail. MapPLUTO and NYC Finance supply lot and unit records. New York State supplies suburban assessment rolls and authorized geometry. Florida DOR supplies Broward assessment and sales files, and Broward GIS supplies address points. Reuse only sources with documented public-display terms. Keep owner data, confidential records, credentials and raw provider files out of the index and GitHub. [NYC Planning](https://www.nyc.gov/content/planning/pages/resources/datasets/mappluto-pluto-change) · [New York assessment rolls](https://data.ny.gov/Government-Finance/Property-Assessment-Data-from-Local-Assessment-Rol/7vem-aaz7) · [New York parcel metadata](https://nysgeohub.ny.gov/arcgis/rest/services/Parcels/NYS_Tax_Parcels_Public/FeatureServer) · [Florida DOR](https://floridarevenue.com/property/Pages/DataPortal_RequestAssessmentRollGISData.aspx) · [Broward GIS](https://www.arcgis.com/home/item.html?id=c415a6976be14c4898911cae7137c7da)

## Load listings with an approved feed

An operator needs a data agreement that permits the intended Buggy Maps display. Use the authorized public-display export from REBNY RLS (`rebny`), OneKey MLS Grid (`onekey`), or the combined MIAMI REALTORS + RWorld feed (`miami-rworld`). Normalize the current export to one UTF-8 JSON object per listing. Each row requires `id`, `region`, `county`, `state`, `address`, `propertyType`, `transactionType` (`sale` or `lease`), `status`, `askingPriceUsd`, `sourceUpdatedAt`, `sourceUrl`, `internetListingDisplay`, and `internetAddressDisplay`. Supply `zip`, `unit`, and the authoritative `parcelId` where available. Region IDs are `ny-metro` and `broward`. The importer displays active sale listings with both display flags set to `true` and a timezone-aware source timestamp. Provider links must be public HTTPS URLs without credentials.

```text
python -B regional_homes.py import-listings PROVIDER APPROVED.ndjson --idx-display-approved --checked-at ISO_TIMESTAMP --valid-until ISO_TIMESTAMP
```

Supply the time of the successful source retrieval and set the expiry to the earlier of the feed agreement's required interval and 24 hours after retrieval. Import complete snapshots after successful retrieval, including confirmed empty snapshots. Each import replaces the provider’s previous snapshot and removes listings that have sold, withdrawn, or lost permission for public display. Exact parcel and unit or address, ZIP and unit matches attach listing facts to a property record. Unmatched and ambiguous records keep their own listing cards. An expired snapshot drops out of search automatically. Refresh with a newly verified export on the provider’s agreed cadence. [REBNY data services](https://www.rebny.com/rls-technical-solutions/) · [OneKey MLS Grid](https://corporate.onekeymls.com/benefits-data-delivery) · [MIAMI REALTORS + RWorld IDX](https://www.miamiandrworld.com/idx)

## Hosted regional index

The published regional search uses immutable, compressed snapshots in the private `buggy-regional-records` Supabase Storage bucket. The Edge Function reads only the byte ranges needed for a search page. The December 6 snapshot is `v1-aa91fde-full` and contains 2,858,808 records in 88,503,343 bytes. The hosted index contains public property records and provides official search links for current listings.

Build a replacement snapshot from the verified local index with `python -B scripts/regional-homes/pack-hosted.py --output SNAPSHOT_DIRECTORY`. Load its data bundles and manifests under a new immutable prefix using `scripts/regional-homes/upload-hosted.py` with `--require-server-hash` and an authorized temporary upload endpoint. The runner uploads manifests after the data bundles and accepts upload credentials through hidden input. Verify the object sizes and both coverage totals, deploy the reader with the new `BUGGY_REGIONAL_SNAPSHOT` prefix, and close the temporary uploader after ingestion. Run `node --test scripts/verify-regional-packed.mjs` to exercise byte ranges, coverage, map filters, and pagination.

## Database-backed Supabase preview

For a PostgreSQL-backed setup, use a staging database with room for the full index and deploy the Edge Function with an empty `BUGGY_REGIONAL_SNAPSHOT` setting. Use `python -B regional_homes.py export-supabase REGION OUTPUT.sql` to generate the scoped transactional load. Keep the generated SQL outside GitHub. Run `psql -X --file OUTPUT.sql` using access scoped to the staging database. The browser API is a read-only bounded search. The database function and its backing schema require the server-side service role.

Confirm both regions return real coverage and that the public endpoint does not return owner details or restricted listings. Before enabling a listing feed, verify the displayed status and price for a real eligible listing against the source, confirm that a withheld listing does not appear, and test expiration. Local checks run with `python -B run.py --check`. To exercise the PostgreSQL migration in isolation, pass a path to the installed PGlite `dist/index.js` module to `node scripts/verify-regional-supabase.mjs`.

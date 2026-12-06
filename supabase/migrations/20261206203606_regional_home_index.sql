create schema regional_homes;
revoke all on schema regional_homes from public, anon, authenticated;
grant usage on schema regional_homes to service_role;

create table regional_homes.home (
    id text primary key,
    region text not null check (region in ('ny-metro', 'broward')),
    county text not null,
    property_type text not null,
    longitude double precision,
    latitude double precision,
    match_key text,
    parcel_key text,
    record jsonb not null,
    terms text not null,
    term_vector tsvector generated always as (to_tsvector('simple', terms)) stored,
    location point generated always as (point(longitude, latitude)) stored
);
create index on regional_homes.home (region, id);
create index on regional_homes.home (region, county);
create index on regional_homes.home (region, property_type, id);
create index on regional_homes.home (region, match_key) where match_key is not null;
create index on regional_homes.home using gist (location);
create index on regional_homes.home using gin (term_vector);

create table regional_homes.coverage (
    region text not null,
    county text not null,
    records integer not null check (records >= 0),
    mapped integer not null check (mapped between 0 and records),
    source_date text,
    source_year integer,
    primary key (region, county)
);

create table regional_homes.listing_feed (
    provider text primary key,
    region text not null,
    checked_at timestamptz not null,
    valid_until timestamptz not null check (valid_until > checked_at and valid_until <= checked_at + interval '24 hours')
);
create table regional_homes.listing (
    region text not null,
    provider text not null references regional_homes.listing_feed(provider),
    match_key text,
    parcel_key text,
    id text not null,
    county text not null,
    property_type text not null,
    longitude double precision,
    latitude double precision,
    terms text not null,
    home_id text,
    record jsonb not null,
    term_vector tsvector generated always as (to_tsvector('simple', terms)) stored,
    location point generated always as (point(longitude, latitude)) stored,
    primary key (provider, id)
);
create index on regional_homes.listing (region, home_id);

alter table regional_homes.home enable row level security;
alter table regional_homes.coverage enable row level security;
alter table regional_homes.listing_feed enable row level security;
alter table regional_homes.listing enable row level security;
revoke all on all tables in schema regional_homes from public, anon, authenticated;
grant select on all tables in schema regional_homes to service_role;

create function public.buggy_search_regional_homes(
    p_region text, p_mode text, p_property_type text, p_terms text, p_after text,
    p_limit integer, p_bounds double precision[]
) returns jsonb
language sql stable security invoker
set search_path = ''
as $$
    with feeds as materialized (
        select provider
        from regional_homes.listing_feed
        where region = p_region and checked_at <= now() and valid_until > now()
    ), eligible_listings as materialized (
        select l.*, count(*) over (partition by home_id) as matches
        from regional_homes.listing l join feeds f using (provider)
        where l.region = p_region
    ), matched_listings as materialized (
        select home_id, record -> 'listing' as listing, location,
            jsonb_build_object('latitude', latitude, 'longitude', longitude, 'locationSourceUrl', record -> 'sourceUrl') as mapping
        from eligible_listings
        where matches = 1 and home_id is not null
    ), page as materialized (
        (select h.id, case when h.location is null and matched.location is not null then h.record || matched.mapping else h.record end as record,
             matched.listing
         from regional_homes.home h left join matched_listings matched on matched.home_id = h.id
         where h.region = p_region
             and h.id > p_after
             and (p_property_type is null or h.property_type = p_property_type)
             and (p_terms is null or h.term_vector @@ to_tsquery('simple', p_terms))
             and (p_bounds is null or coalesce(h.location, matched.location) <@ box(point(p_bounds[1], p_bounds[2]), point(p_bounds[3], p_bounds[4])))
             and (p_mode = 'all' or matched.listing is not null)
         order by h.id
         limit least(greatest(p_limit, 1), 50) + 1)
        union all
        (select l.id, l.record, null::jsonb
         from eligible_listings l
         where (l.matches <> 1 or l.home_id is null or not exists (select 1 from regional_homes.home h where h.id = l.home_id))
             and l.id > p_after
             and (p_property_type is null or l.property_type = p_property_type)
             and (p_terms is null or l.term_vector @@ to_tsquery('simple', p_terms))
             and (p_bounds is null or l.location <@ box(point(p_bounds[1], p_bounds[2]), point(p_bounds[3], p_bounds[4])))
         order by l.id
         limit least(greatest(p_limit, 1), 50) + 1)
        order by id
        limit least(greatest(p_limit, 1), 50) + 1
    ), limited_page as (
        select * from page order by id limit least(greatest(p_limit, 1), 50)
    )
    select jsonb_build_object(
        'homes', coalesce((select jsonb_agg(case when listing is null then record else record || jsonb_build_object('listing', listing) end order by id) from limited_page), '[]'::jsonb),
        'nextCursor', case when (select count(*) from page) > least(greatest(p_limit, 1), 50) then (select max(id) from limited_page) end,
        'coverage', coalesce((select jsonb_agg(jsonb_build_object('county', county, 'records', records, 'mapped', mapped,
            'sourceDate', source_date, 'sourceYear', source_year) order by county) from regional_homes.coverage where region = p_region), '[]'::jsonb),
        'listingStatus', case when exists (select 1 from feeds) then 'available' else 'unavailable' end
    );
$$;
revoke all on function public.buggy_search_regional_homes(text, text, text, text, text, integer, double precision[]) from public, anon, authenticated;
grant execute on function public.buggy_search_regional_homes(text, text, text, text, text, integer, double precision[]) to service_role;

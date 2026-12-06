import { handleRegionalSearch } from './search.mjs';

Deno.serve((request) => handleRegionalSearch(request, {
  url: Deno.env.get('SUPABASE_URL'),
  serviceRole: Deno.env.get('SUPABASE_SERVICE_ROLE_KEY'),
  snapshotPrefix: Deno.env.get('BUGGY_REGIONAL_SNAPSHOT') ?? 'v1-aa91fde-full',
}));

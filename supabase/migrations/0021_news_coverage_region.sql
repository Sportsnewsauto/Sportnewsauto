-- Keep editorial coverage separate from a workspace's legal/home country and timezone.
-- Existing workspaces default to global coverage to preserve broad feed selection.
alter table public.workspace_settings
  add column if not exists news_coverage_region text not null default 'global';

alter table public.workspace_settings
  drop constraint if exists workspace_settings_news_coverage_region_check;

alter table public.workspace_settings
  add constraint workspace_settings_news_coverage_region_check
  check (news_coverage_region in (
    'global', 'US', 'KE', 'GB', 'CA', 'AU', 'IN', 'ZA',
    'NG', 'GH', 'NZ', 'IE'
  ));

comment on column public.workspace_settings.news_coverage_region is
  'Editorial region used to filter RSS stories and focus generated scripts; independent of workspace country and timezone.';

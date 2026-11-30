-- Give every workspace a neutral podcast identity unless it has chosen its own.
-- Existing explicitly named/category-configured shows are preserved. The old
-- "My Sports Podcast" pair was the product's generic signup default, not a
-- workspace-specific choice, so move only that exact legacy default to neutral.

alter table public.workspace_settings
  alter column podcast_name set default 'My Podcast',
  alter column category set default 'General';

update public.workspace_settings
set podcast_name = 'My Podcast',
    category = case when category = 'Sports' then 'General' else category end,
    updated_at = now()
where podcast_name = 'My Sports Podcast';

update public.workspace_settings
set podcast_name = 'My Podcast',
    updated_at = now()
where nullif(btrim(podcast_name), '') is null;

update public.workspace_settings
set category = 'General',
    updated_at = now()
where nullif(btrim(category), '') is null;

comment on column public.workspace_settings.podcast_name is
  'Workspace-specific podcast/show name. Defaults to My Podcast until customized.';
comment on column public.workspace_settings.category is
  'Workspace-specific podcast category. Defaults to General until customized.';

-- Per-workspace editorial preferences, separate from platform-controlled writing policy.
-- Existing workspace_settings owner RLS keeps this field private to its owner.

alter table public.workspace_settings
  add column if not exists editorial_instructions text not null default '';

alter table public.workspace_settings
  drop constraint if exists workspace_settings_editorial_instructions_length_check;

alter table public.workspace_settings
  add constraint workspace_settings_editorial_instructions_length_check
  check (char_length(editorial_instructions) <= 4000);

comment on column public.workspace_settings.editorial_instructions is
  'Optional user-authored editorial focus and exclusions for this workspace only. The worker applies these preferences to story selection and AI prompts; platform factuality and safety rules remain in force.';

-- Reduce the selectable minimum narration target for active Pro/Business workspaces.
-- This does not cap generated episode output or individual sections.
alter table public.workspace_settings
  alter column minimum_narration_characters set default 5000;

alter table public.workspace_settings
  drop constraint if exists workspace_settings_minimum_narration_characters_check;

alter table public.workspace_settings
  add constraint workspace_settings_minimum_narration_characters_check
  check (minimum_narration_characters >= 0);

create or replace function public.enforce_workspace_script_character_limit()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_plan text;
  v_subscription_status text;
  v_subscription_expires_at timestamptz;
begin
  select
    w.plan,
    w.subscription_status,
    w.subscription_expires_at
  into
    v_plan,
    v_subscription_status,
    v_subscription_expires_at
  from public.workspaces as w
  where w.owner_id = new.owner_id;

  if coalesce(v_plan, 'free') in ('admin', 'lifetime') then
    -- Admin and Lifetime keep their unlimited non-negative target.
    new.minimum_narration_characters := greatest(
      coalesce(new.minimum_narration_characters, 5000),
      0
    );
  elsif coalesce(v_plan, 'free') in ('pro', 'business')
    and v_subscription_status = 'active'
    and v_subscription_expires_at > now()
  then
    -- Active Pro and Business workspaces may select a minimum up to 9,000.
    new.minimum_narration_characters := least(
      9000,
      greatest(coalesce(new.minimum_narration_characters, 5000), 0)
    );
  else
    -- Free or inactive paid workspaces retain the Free target range.
    new.minimum_narration_characters := least(
      5000,
      greatest(coalesce(new.minimum_narration_characters, 5000), 0)
    );
  end if;

  return new;
end;
$$;

drop trigger if exists enforce_workspace_script_character_limit
  on public.workspace_settings;

create trigger enforce_workspace_script_character_limit
before insert or update of minimum_narration_characters
on public.workspace_settings
for each row
execute function public.enforce_workspace_script_character_limit();

-- Clamp older saved targets to the new plan ranges, preserving valid choices.
update public.workspace_settings as s
set minimum_narration_characters = case
  when coalesce(w.plan, 'free') in ('admin', 'lifetime')
    then greatest(coalesce(s.minimum_narration_characters, 5000), 0)
  when coalesce(w.plan, 'free') in ('pro', 'business')
    and w.subscription_status = 'active'
    and w.subscription_expires_at > now()
    then least(9000, greatest(coalesce(s.minimum_narration_characters, 5000), 0))
  else least(5000, greatest(coalesce(s.minimum_narration_characters, 5000), 0))
end,
updated_at = now()
from public.workspaces as w
where w.owner_id = s.owner_id;

comment on column public.workspace_settings.minimum_narration_characters is
  'User-selected minimum narration target per workspace. Free: 0–5,000; active Pro/Business: 0–9,000; Admin/Lifetime: any non-negative value. This does not cap generated output or individual sections.';

comment on function public.enforce_workspace_script_character_limit() is
  'Enforces selected-target input ranges: Free 0–5,000; active Pro/Business 0–9,000; Admin/Lifetime unlimited. It does not impose generated episode or per-section output ceilings.';

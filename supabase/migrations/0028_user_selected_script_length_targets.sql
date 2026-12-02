-- The workspace value is a user-selected minimum script length, not a plan-imposed
-- required floor or a maximum for the generated episode.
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
    -- Admin and Lifetime accounts may choose any non-negative target.
    new.minimum_narration_characters := greatest(
      coalesce(new.minimum_narration_characters, 5000),
      0
    );
  elsif coalesce(v_plan, 'free') in ('pro', 'business')
    and v_subscription_status = 'active'
    and v_subscription_expires_at > now()
  then
    -- Pro and Business users may choose a minimum target up to 16,000.
    new.minimum_narration_characters := least(
      16000,
      greatest(coalesce(new.minimum_narration_characters, 5000), 0)
    );
  else
    -- Free users may choose a minimum target from zero through 5,000.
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

-- Normalize older saved targets to the newly permitted input range while
-- preserving each workspace's existing choice whenever it remains valid.
update public.workspace_settings as s
set minimum_narration_characters = case
  when coalesce(w.plan, 'free') in ('admin', 'lifetime')
    then greatest(coalesce(s.minimum_narration_characters, 5000), 0)
  when coalesce(w.plan, 'free') in ('pro', 'business')
    and w.subscription_status = 'active'
    and w.subscription_expires_at > now()
    then least(16000, greatest(coalesce(s.minimum_narration_characters, 5000), 0))
  else least(5000, greatest(coalesce(s.minimum_narration_characters, 5000), 0))
end,
updated_at = now()
from public.workspaces as w
where w.owner_id = s.owner_id;

comment on column public.workspace_settings.minimum_narration_characters is
  'User-selected minimum narration target per workspace. Free: 0–5,000; active Pro/Business: 0–16,000; Admin/Lifetime: any non-negative value. This is a minimum target, not a maximum on generated output.';

comment on function public.enforce_workspace_script_character_limit() is
  'Enforces only the selected-target input range per plan: Free 0–5,000; active Pro/Business 0–16,000; Admin/Lifetime unlimited. It does not impose generated episode or per-section output ceilings.';

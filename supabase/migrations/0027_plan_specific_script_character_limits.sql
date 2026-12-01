-- Keep each workspace narration target inside its own plan's approved band.
-- The worker enforces the matching required minimum and hard maximum at generation time.
alter table public.workspace_settings
  alter column minimum_narration_characters set default 55000;

alter table public.workspace_settings
  drop constraint if exists workspace_settings_minimum_narration_characters_check;

alter table public.workspace_settings
  add constraint workspace_settings_minimum_narration_characters_check
  check (minimum_narration_characters between 5000 and 60000);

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
    new.minimum_narration_characters := case
      when new.minimum_narration_characters between 50000 and 60000
        then new.minimum_narration_characters
      else 55000
    end;
  elsif coalesce(v_plan, 'free') in ('pro', 'business')
    and v_subscription_status = 'active'
    and v_subscription_expires_at > now()
  then
    new.minimum_narration_characters := case
      when new.minimum_narration_characters between 15000 and 25000
        then new.minimum_narration_characters
      else 20000
    end;
  else
    new.minimum_narration_characters := case
      when new.minimum_narration_characters between 5001 and 7500
        then new.minimum_narration_characters
      else 6000
    end;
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

update public.workspace_settings as s
set minimum_narration_characters = case
  when w.plan in ('admin', 'lifetime')
    then case
      when s.minimum_narration_characters between 50000 and 60000
        then s.minimum_narration_characters
      else 55000
    end
  when w.plan in ('pro', 'business')
    and w.subscription_status = 'active'
    and w.subscription_expires_at > now()
    then case
      when s.minimum_narration_characters between 15000 and 25000
        then s.minimum_narration_characters
      else 20000
    end
  else case
    -- Earlier free accounts were fixed at 5,000; move that old default to 6,000.
    when s.minimum_narration_characters between 5001 and 7500
      then s.minimum_narration_characters
    else 6000
  end
end,
updated_at = now()
from public.workspaces as w
where w.owner_id = s.owner_id;

comment on column public.workspace_settings.minimum_narration_characters is
  'Workspace target: Free 5,000–7,500 (default 6,000); active Pro/Business 15,000–25,000 (default 20,000); Admin/Lifetime 50,000–60,000 (default 55,000). Required minimums are enforced by the worker.';

comment on function public.enforce_workspace_script_character_limit() is
  'Enforces plan-specific narration targets: Free 5,000–7,500; active Pro/Business 15,000–25,000; Admin/Lifetime 50,000–60,000.';

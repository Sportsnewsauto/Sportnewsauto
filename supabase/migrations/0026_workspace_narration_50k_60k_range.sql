-- Paid workspaces keep independent narration targets in the 50,000–60,000 range.
-- Free workspaces retain their separate 5,000-character setting and entitlement.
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
  v_paid boolean;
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

  v_paid := coalesce(v_plan, 'free') in ('admin', 'lifetime')
    or (
      coalesce(v_plan, 'free') in ('pro', 'business')
      and v_subscription_status = 'active'
      and v_subscription_expires_at > now()
    );

  if v_paid then
    new.minimum_narration_characters :=
      least(greatest(coalesce(new.minimum_narration_characters, 55000), 50000), 60000);
  else
    new.minimum_narration_characters := 5000;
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
    or (
      w.plan in ('pro', 'business')
      and w.subscription_status = 'active'
      and w.subscription_expires_at > now()
    )
  then least(greatest(s.minimum_narration_characters, 50000), 60000)
  else 5000
end,
updated_at = now()
from public.workspaces as w
where w.owner_id = s.owner_id;

comment on column public.workspace_settings.minimum_narration_characters is
  'Workspace-specific desired narration character target. Paid/admin/lifetime workspaces use 50,000–60,000; free workspaces are capped at 5,000.';

comment on function public.enforce_workspace_script_character_limit() is
  'Keeps each paid/admin/lifetime workspace target between 50,000 and 60,000 characters, while free workspaces remain at 5,000.';

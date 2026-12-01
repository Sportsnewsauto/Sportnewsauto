-- Admin-entitlement-only agent preferences, isolated per Podcasti workspace.
-- Eligible tiers are the protected platform Admin and permanent Lifetime tier
-- (the FREE4LIFE promo maps to Lifetime). Monthly/yearly Pro and 1MONTH are excluded.

create table if not exists public.workspace_agents (
  owner_id uuid not null references auth.users(id) on delete cascade,
  agent_key text not null check (agent_key in (
    'growth_analyst',
    'trend_scout',
    'fact_checker',
    'social_promoter',
    'directory_manager',
    'operations_monitor'
  )),
  enabled boolean not null default false,
  run_frequency text not null default 'weekly'
    check (run_frequency in ('manual', 'daily', 'weekly')),
  config jsonb not null default '{}'::jsonb
    check (jsonb_typeof(config) = 'object'),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id, agent_key)
);

create index if not exists workspace_agents_enabled_schedule_idx
  on public.workspace_agents (enabled, run_frequency)
  where enabled = true;

alter table public.workspace_agents enable row level security;

revoke all on table public.workspace_agents from anon, authenticated;
grant select, insert, update, delete on table public.workspace_agents to authenticated;
grant select, insert, update, delete on table public.workspace_agents to service_role;

drop policy if exists "Admin-tier owners can read their agent settings" on public.workspace_agents;
create policy "Admin-tier owners can read their agent settings"
  on public.workspace_agents for select
  to authenticated
  using (
    owner_id = (select auth.uid())
    and exists (
      select 1
      from public.workspaces as w
      where w.owner_id = (select auth.uid())
        and w.plan in ('admin', 'lifetime')
    )
  );

drop policy if exists "Admin-tier owners can create their agent settings" on public.workspace_agents;
create policy "Admin-tier owners can create their agent settings"
  on public.workspace_agents for insert
  to authenticated
  with check (
    owner_id = (select auth.uid())
    and exists (
      select 1
      from public.workspaces as w
      where w.owner_id = (select auth.uid())
        and w.plan in ('admin', 'lifetime')
    )
  );

drop policy if exists "Admin-tier owners can update their agent settings" on public.workspace_agents;
create policy "Admin-tier owners can update their agent settings"
  on public.workspace_agents for update
  to authenticated
  using (
    owner_id = (select auth.uid())
    and exists (
      select 1
      from public.workspaces as w
      where w.owner_id = (select auth.uid())
        and w.plan in ('admin', 'lifetime')
    )
  )
  with check (
    owner_id = (select auth.uid())
    and exists (
      select 1
      from public.workspaces as w
      where w.owner_id = (select auth.uid())
        and w.plan in ('admin', 'lifetime')
    )
  );

drop policy if exists "Admin-tier owners can delete their agent settings" on public.workspace_agents;
create policy "Admin-tier owners can delete their agent settings"
  on public.workspace_agents for delete
  to authenticated
  using (
    owner_id = (select auth.uid())
    and exists (
      select 1
      from public.workspaces as w
      where w.owner_id = (select auth.uid())
        and w.plan in ('admin', 'lifetime')
    )
  );

comment on table public.workspace_agents is
  'Per-workspace agent preferences. Access is restricted to the owning Admin or Lifetime account.';


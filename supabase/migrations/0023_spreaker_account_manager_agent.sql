-- Extend the account-scoped agent catalog with the guarded Spreaker manager.
-- Separate migration keeps existing deployments upgradeable after migration 0022.

alter table public.workspace_agents
  drop constraint if exists workspace_agents_agent_key_check;

alter table public.workspace_agents
  add constraint workspace_agents_agent_key_check
  check (agent_key in (
    'growth_analyst',
    'trend_scout',
    'fact_checker',
    'social_promoter',
    'directory_manager',
    'operations_monitor',
    'spreaker_account_manager'
  ));

comment on column public.workspace_agents.config is
  'Account-specific agent options. Spreaker Account Manager settings are constrained server-side to read-only or per-action owner approval; deletion, artificial traffic, scraping and automatic publishing permissions are unavailable.';

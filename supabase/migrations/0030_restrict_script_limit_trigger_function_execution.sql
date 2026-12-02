-- The character-limit helper is only intended to run from its table trigger.
-- Do not expose it as an RPC callable by anonymous or authenticated clients.
revoke all on function public.enforce_workspace_script_character_limit()
  from public, anon, authenticated;

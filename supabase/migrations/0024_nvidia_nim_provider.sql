-- Add optional NVIDIA NIM free-prototype inference as a per-workspace provider.
-- Credentials continue to use the existing server-side AES-256-GCM vault.

alter table public.integration_credentials
  drop constraint if exists integration_credentials_provider_check;
alter table public.integration_credentials
  add constraint integration_credentials_provider_check
  check (provider in ('spreaker', 'groq', 'gemini', 'openrouter', 'cloudflare_ai', 'zai', 'nvidia_nim'));

alter table public.integration_connections
  drop constraint if exists integration_connections_provider_check;
alter table public.integration_connections
  add constraint integration_connections_provider_check
  check (provider in ('spreaker', 'groq', 'gemini', 'openrouter', 'cloudflare_ai', 'zai', 'nvidia_nim'));

alter table public.workspace_settings
  drop constraint if exists workspace_settings_ai_provider_check;
alter table public.workspace_settings
  add constraint workspace_settings_ai_provider_check
  check (ai_provider in ('groq', 'gemini', 'openrouter', 'cloudflare_ai', 'zai', 'nvidia_nim'));

create or replace function public.save_integration_credential(
  p_provider text,
  p_ciphertext text,
  p_iv text,
  p_auth_tag text,
  p_key_version text default 'aes-256-gcm-v1'
)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  if p_provider not in ('spreaker', 'groq', 'gemini', 'openrouter', 'cloudflare_ai', 'zai', 'nvidia_nim') then
    raise exception 'Unsupported integration provider';
  end if;
  if coalesce(length(p_ciphertext), 0) = 0
     or coalesce(length(p_iv), 0) = 0
     or coalesce(length(p_auth_tag), 0) = 0 then
    raise exception 'Encrypted credential fields are required';
  end if;

  insert into public.integration_credentials (
    owner_id, provider, ciphertext, iv, auth_tag, key_version, updated_at
  ) values (
    auth.uid(), p_provider, p_ciphertext, p_iv, p_auth_tag, p_key_version, now()
  )
  on conflict (owner_id, provider) do update set
    ciphertext = excluded.ciphertext,
    iv = excluded.iv,
    auth_tag = excluded.auth_tag,
    key_version = excluded.key_version,
    updated_at = now();
end;
$$;

revoke all on function public.save_integration_credential(text, text, text, text, text) from public;
grant execute on function public.save_integration_credential(text, text, text, text, text) to authenticated;

create or replace function public.delete_integration_credential(p_provider text)
returns void
language plpgsql
security definer
set search_path = ''
as $$
begin
  if auth.uid() is null then
    raise exception 'Authentication required';
  end if;
  if p_provider not in ('spreaker', 'groq', 'gemini', 'openrouter', 'cloudflare_ai', 'zai', 'nvidia_nim') then
    raise exception 'Unsupported integration provider';
  end if;
  delete from public.integration_credentials
  where owner_id = auth.uid() and provider = p_provider;
end;
$$;

revoke all on function public.delete_integration_credential(text) from public;
grant execute on function public.delete_integration_credential(text) to authenticated;

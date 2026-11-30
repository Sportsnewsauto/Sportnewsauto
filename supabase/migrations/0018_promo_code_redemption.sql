-- Secure checkout promo-code redemption.
-- FREE4LIFE gives customers full Podcasti product entitlements indefinitely.
-- 1MONTH grants exactly one calendar month of Pro access.
-- Promo users are not assigned the platform-owner Admin role.

alter table public.workspaces drop constraint if exists workspaces_plan_check;
alter table public.workspaces add constraint workspaces_plan_check
  check (plan in ('free', 'pro', 'business', 'admin', 'lifetime'));

create table if not exists public.promo_code_redemptions (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  promo_code text not null check (promo_code in ('FREE4LIFE', '1MONTH')),
  redeemed_at timestamptz not null default now(),
  access_expires_at timestamptz,
  constraint promo_code_redemptions_owner_code_unique unique (owner_id, promo_code),
  constraint promo_code_redemptions_expiry_check check (
    (promo_code = 'FREE4LIFE' and access_expires_at is null)
    or (promo_code = '1MONTH' and access_expires_at is not null)
  )
);
alter table public.promo_code_redemptions enable row level security;
revoke all on table public.promo_code_redemptions from public, anon, authenticated, service_role;
comment on table public.promo_code_redemptions is
  'Private audit ledger. Each account can redeem each supported promo code once.';

-- Lifetime promo access maps to the same unrestricted product entitlements as
-- the Admin tier, while the raw workspace plan stays distinct from platform Admin.
create or replace function public.workspace_effective_plan(p_owner_id uuid)
returns text
language sql
stable
security definer
set search_path = ''
as $$
  select case
    when w.plan in ('admin', 'lifetime') then 'admin'
    when w.plan in ('pro', 'business')
      and w.subscription_status = 'active'
      and w.subscription_expires_at > now() then 'pro'
    else 'free'
  end
  from public.workspaces as w
  where w.owner_id = p_owner_id;
$$;

revoke all on function public.workspace_effective_plan(uuid) from public, anon, authenticated;

create or replace function public.sync_workspace_episode_allowances()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if coalesce(new.plan, 'free') in ('admin', 'lifetime') then
    return new;
  end if;

  if new.plan in ('pro', 'business')
    and new.subscription_status = 'active'
    and new.subscription_expires_at > now()
  then
    new.daily_episode_limit := 6;
    new.monthly_episode_limit := 180;
  else
    new.daily_episode_limit := 1;
    new.monthly_episode_limit := 1;
  end if;

  return new;
end;
$$;

revoke all on function public.sync_workspace_episode_allowances() from public, anon, authenticated;

create or replace function public.enforce_free_workspace_lifetime_episode()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_plan text;
  v_subscription_status text;
  v_subscription_expires_at timestamptz;
  v_is_paid boolean;
begin
  select w.plan, w.subscription_status, w.subscription_expires_at
    into v_plan, v_subscription_status, v_subscription_expires_at
    from public.workspaces as w
    where w.owner_id = new.owner_id
    for update;

  if not found then
    raise exception 'The podcast workspace for this episode could not be found.';
  end if;

  v_is_paid := v_plan = 'lifetime' or (
    v_plan in ('pro', 'business')
    and v_subscription_status = 'active'
    and v_subscription_expires_at > now()
  );

  if v_plan in ('admin', 'lifetime') or coalesce(v_is_paid, false) then
    return new;
  end if;

  -- Enforce the cap for new episodes and for failed rows being retried.
  -- Do not block status updates on older episodes created while this account
  -- had a paid subscription, after that subscription later expires.
  if new.status in ('draft', 'queued', 'processing', 'ready', 'published')
    and (
      tg_op = 'INSERT'
      or (tg_op = 'UPDATE' and old.status = 'failed')
    )
    and exists (
      select 1
      from public.episodes as e
      where e.owner_id = new.owner_id
        and e.id is distinct from new.id
        and e.status in ('draft', 'queued', 'processing', 'ready', 'published')
    )
  then
    raise exception 'The one Free lifetime episode has already been used. Upgrade to continue generating episodes.'
      using errcode = '42501';
  end if;

  return new;
end;
$$;

revoke all on function public.enforce_free_workspace_lifetime_episode() from public, anon, authenticated;

create or replace function public.request_manual_automation_run()
returns table(job_id uuid, free_trial boolean, already_queued boolean)
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_owner_id uuid;
  v_plan text;
  v_subscription_status text;
  v_subscription_expires_at timestamptz;
  v_is_paid boolean;
  v_daily_limit integer;
  v_workspace_timezone text;
  v_settings_timezone text;
  v_show_id text;
  v_day_start timestamptz;
  v_used_today integer;
  v_existing_job_id uuid;
  v_existing_trial boolean;
  v_job_id uuid;
  v_free_trial boolean;
begin
  v_owner_id := auth.uid();
  if v_owner_id is null then
    raise exception 'Please sign in before running the automation.'
      using errcode = '42501';
  end if;

  -- Serialize requests for this workspace to prevent duplicate queued runs.
  select w.plan, w.subscription_status, w.subscription_expires_at,
         w.daily_episode_limit, w.timezone
    into v_plan, v_subscription_status, v_subscription_expires_at,
         v_daily_limit, v_workspace_timezone
    from public.workspaces as w
    where w.owner_id = v_owner_id
    for update;

  if not found then
    raise exception 'Your podcast workspace could not be found.';
  end if;

  v_is_paid := v_plan = 'lifetime' or (
    v_plan in ('pro', 'business')
    and v_subscription_status = 'active'
    and v_subscription_expires_at > now()
  );

  -- A monthly promo or paid term that has expired immediately returns to the
  -- Free daily allowance, even though the stored quota was 6 while active.
  if not v_is_paid and v_plan <> 'admin' then
    v_daily_limit := 1;
  end if;

  select s.timezone, s.spreaker_show_id
    into v_settings_timezone, v_show_id
    from public.workspace_settings as s
    where s.owner_id = v_owner_id;

  if not found then
    raise exception 'Complete your podcast settings before running the automation.';
  end if;

  if coalesce(btrim(v_show_id), '') = '' then
    raise exception 'Connect Spreaker and select your show before running the automation.';
  end if;

  if not exists (
    select 1 from public.news_feeds as f
    where f.owner_id = v_owner_id and f.enabled = true
  ) then
    raise exception 'Add and enable at least one RSS feed before running the automation.';
  end if;

  if not exists (
    select 1
    from public.integration_connections as c
    join public.integration_credentials as k
      on k.owner_id = c.owner_id and k.provider = c.provider
    where c.owner_id = v_owner_id
      and c.provider = 'spreaker'
      and c.status = 'connected'
  ) then
    raise exception 'Connect and verify your Spreaker account before running the automation.';
  end if;

  if not exists (
    select 1
    from public.integration_connections as c
    join public.integration_credentials as k
      on k.owner_id = c.owner_id and k.provider = c.provider
    where c.owner_id = v_owner_id
      and c.provider in ('groq', 'gemini')
      and c.status = 'connected'
  ) then
    raise exception 'Connect and verify your Groq or Gemini API key before running the automation.';
  end if;

  -- Return an existing generation job rather than enqueueing another one.
  select j.id, (j.payload ->> 'free_trial') = 'true'
    into v_existing_job_id, v_existing_trial
    from public.publishing_jobs as j
    where j.owner_id = v_owner_id
      and j.job_type = 'generate_episode'
      and j.status in ('queued', 'processing')
      and j.payload ->> 'source' = 'manual'
    order by j.created_at desc
    limit 1;

  if found then
    return query select v_existing_job_id, coalesce(v_existing_trial, false), true;
    return;
  end if;

  if exists (
    select 1 from public.publishing_jobs as j
    where j.owner_id = v_owner_id
      and j.job_type = 'generate_episode'
      and j.status in ('queued', 'processing')
  ) then
    raise exception 'An episode is already queued or being generated for your workspace. Check Episodes before starting another run.';
  end if;

  if v_plan <> 'admin' and not coalesce(v_is_paid, false) and exists (
    select 1 from public.episodes as e
    where e.owner_id = v_owner_id
      and e.status in ('draft', 'queued', 'processing', 'ready', 'published')
  ) then
    raise exception 'Your one Free lifetime episode has already been used. Upgrade to continue generating episodes.'
      using errcode = '42501';
  end if;

  v_settings_timezone := coalesce(nullif(v_settings_timezone, ''), nullif(v_workspace_timezone, ''), 'Africa/Nairobi');
  if not exists (select 1 from pg_catalog.pg_timezone_names where name = v_settings_timezone) then
    v_settings_timezone := 'Africa/Nairobi';
  end if;

  v_day_start := (
    date_trunc('day', now() at time zone v_settings_timezone)
    at time zone v_settings_timezone
  );

  select count(*)::integer
    into v_used_today
    from public.episodes as e
    where e.owner_id = v_owner_id
      and e.created_at >= v_day_start
      and e.status in ('draft', 'queued', 'processing', 'ready', 'published');

  if v_plan not in ('admin', 'lifetime')
    and v_used_today >= greatest(coalesce(v_daily_limit, case when coalesce(v_is_paid, false) then 6 else 1 end), 1)
  then
    raise exception 'Your daily episode allowance has been reached. Try again after your daily allowance resets.';
  end if;

  v_free_trial := v_plan not in ('admin', 'lifetime') and not coalesce(v_is_paid, false);

  insert into public.publishing_jobs (
    owner_id, job_type, status, scheduled_at, payload
  ) values (
    v_owner_id,
    'generate_episode',
    'queued',
    now(),
    jsonb_build_object('source', 'manual', 'free_trial', v_free_trial)
  )
  returning id into v_job_id;

  return query select v_job_id, v_free_trial, false;
end;
$$;

revoke all on function public.request_manual_automation_run() from public;
grant execute on function public.request_manual_automation_run() to authenticated;

-- Callbacks cannot overwrite a lifetime promo grant.
create or replace function public.complete_mpesa_subscription(
  p_checkout_request_id text,
  p_amount integer,
  p_phone_number text,
  p_receipt text,
  p_callback_payload jsonb
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_payment public.billing_payments%rowtype;
  v_workspace public.workspaces%rowtype;
  v_period interval;
begin
  if coalesce(p_checkout_request_id, '') = ''
     or coalesce(p_receipt, '') = ''
     or coalesce(p_phone_number, '') = '' then
    raise exception 'The M-Pesa payment confirmation is incomplete.';
  end if;

  select * into v_payment
  from public.billing_payments
  where checkout_request_id = p_checkout_request_id
  for update;

  if not found then
    raise exception 'No pending Podcasti payment matches this M-Pesa checkout.';
  end if;

  if v_payment.status = 'paid' then
    return true;
  end if;

  if v_payment.status <> 'pending'
     or v_payment.amount_ksh <> p_amount
     or v_payment.phone_number <> p_phone_number then
    raise exception 'The M-Pesa confirmation does not match the pending payment.';
  end if;

  if (v_payment.plan_interval = 'monthly' and p_amount <> 3000)
     or (v_payment.plan_interval = 'yearly' and p_amount <> 15000) then
    raise exception 'The M-Pesa amount does not match the selected Podcasti plan.';
  end if;

  select * into v_workspace
  from public.workspaces
  where owner_id = v_payment.owner_id
  for update;

  if not found or v_workspace.plan in ('admin', 'lifetime') then
    raise exception 'This account cannot be upgraded through customer billing.';
  end if;

  v_period := case
    when v_payment.plan_interval = 'yearly' then interval '1 year'
    else interval '1 month'
  end;

  update public.billing_payments
  set status = 'paid',
      mpesa_receipt = p_receipt,
      result_code = 0,
      result_description = 'Payment confirmed by M-Pesa callback.',
      callback_payload = coalesce(p_callback_payload, '{}'::jsonb),
      paid_at = now(),
      updated_at = now()
  where id = v_payment.id;

  update public.workspaces
  set plan = 'pro',
      subscription_interval = v_payment.plan_interval,
      subscription_status = 'active',
      subscription_started_at = case
        when subscription_status = 'active' and subscription_expires_at > now()
          then coalesce(subscription_started_at, now())
        else now()
      end,
      subscription_expires_at = case
        when subscription_status = 'active' and subscription_expires_at > now()
          then subscription_expires_at + v_period
        else now() + v_period
      end,
      daily_episode_limit = 3,
      monthly_episode_limit = 90,
      updated_at = now()
  where owner_id = v_payment.owner_id;

  return true;
end;
$$;

revoke all on function public.complete_mpesa_subscription(text, integer, text, text, jsonb) from public, anon, authenticated;
grant execute on function public.complete_mpesa_subscription(text, integer, text, text, jsonb) to service_role;

create or replace function public.complete_flutterwave_subscription(
  p_tx_ref text,
  p_transaction_id text,
  p_amount integer,
  p_currency text,
  p_callback_payload jsonb
)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_payment public.billing_payments%rowtype;
  v_workspace public.workspaces%rowtype;
  v_period interval;
begin
  if coalesce(btrim(p_tx_ref), '') = ''
     or coalesce(btrim(p_transaction_id), '') = '' then
    raise exception 'The Flutterwave payment reference is incomplete.';
  end if;

  select * into v_payment
  from public.billing_payments
  where tx_ref = p_tx_ref
    and payment_provider = 'flutterwave'
  for update;

  if not found then
    raise exception 'No Podcasti Flutterwave payment matches this reference.';
  end if;

  if v_payment.status = 'paid' then
    if v_payment.flutterwave_transaction_id = p_transaction_id then
      return true;
    end if;
    raise exception 'This payment reference was already completed by a different transaction.';
  end if;

  if v_payment.status <> 'pending' then
    raise exception 'This Flutterwave payment is no longer pending.';
  end if;

  if upper(coalesce(p_currency, '')) <> 'KES'
     or p_amount <> v_payment.amount_ksh then
    raise exception 'The Flutterwave amount or currency does not match the Podcasti payment.';
  end if;

  if (v_payment.plan_interval = 'monthly' and p_amount <> 3000)
     or (v_payment.plan_interval = 'yearly' and p_amount <> 15000) then
    raise exception 'The Flutterwave amount does not match the selected Podcasti plan.';
  end if;

  select * into v_workspace
  from public.workspaces
  where owner_id = v_payment.owner_id
  for update;

  if not found or v_workspace.plan in ('admin', 'lifetime') then
    raise exception 'This account cannot be upgraded through customer billing.';
  end if;

  v_period := case
    when v_payment.plan_interval = 'yearly' then interval '1 year'
    else interval '1 month'
  end;

  update public.billing_payments
  set status = 'paid',
      flutterwave_transaction_id = p_transaction_id,
      result_code = 0,
      result_description = 'Payment verified by Flutterwave.',
      callback_payload = coalesce(p_callback_payload, '{}'::jsonb),
      paid_at = now(),
      updated_at = now()
  where id = v_payment.id;

  update public.workspaces
  set plan = 'pro',
      subscription_interval = v_payment.plan_interval,
      subscription_status = 'active',
      subscription_started_at = case
        when subscription_status = 'active' and subscription_expires_at > now()
          then coalesce(subscription_started_at, now())
        else now()
      end,
      subscription_expires_at = case
        when subscription_status = 'active' and subscription_expires_at > now()
          then subscription_expires_at + v_period
        else now() + v_period
      end,
      daily_episode_limit = 3,
      monthly_episode_limit = 90,
      updated_at = now()
  where owner_id = v_payment.owner_id;

  return true;
end;
$$;

revoke all on function public.complete_flutterwave_subscription(text, text, integer, text, jsonb)
  from public, anon, authenticated;
grant execute on function public.complete_flutterwave_subscription(text, text, integer, text, jsonb)
  to service_role;

-- Lock workspace row during hosted/M-Pesa payment creation. This serializes
-- customer checkout with promo redemption and rejects payment after lifetime grant.
create or replace function public.reject_customer_billing_for_full_access()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_plan text;
begin
  select w.plan into v_plan
  from public.workspaces as w
  where w.owner_id = new.owner_id
  for update;

  if not found then
    raise exception 'The podcast workspace for this payment could not be found.';
  end if;
  if v_plan in ('admin', 'lifetime') then
    raise exception 'This full-access workspace does not need customer billing.';
  end if;
  return new;
end;
$$;

revoke all on function public.reject_customer_billing_for_full_access() from public, anon, authenticated, service_role;
drop trigger if exists reject_customer_billing_for_full_access on public.billing_payments;
create trigger reject_customer_billing_for_full_access
  before insert on public.billing_payments
  for each row execute function public.reject_customer_billing_for_full_access();

-- The redemption function is service-role-only; the API route supplies the
-- authenticated owner's UUID, not an owner ID from the browser request.
create or replace function public.redeem_promo_code(p_owner_id uuid, p_code text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_code text;
  v_workspace public.workspaces%rowtype;
  v_is_active_paid boolean;
  v_expiry timestamptz;
  v_interval text;
begin
  v_code := upper(btrim(coalesce(p_code, '')));
  if p_owner_id is null or v_code not in ('FREE4LIFE', '1MONTH') then
    return jsonb_build_object('success', false, 'code', 'invalid', 'message', 'That promo code is not valid.');
  end if;

  select * into v_workspace from public.workspaces
  where owner_id = p_owner_id for update;
  if not found then
    return jsonb_build_object('success', false, 'code', 'workspace_not_found', 'message', 'Your Podcasti workspace could not be found.');
  end if;

  if exists (select 1 from public.billing_payments where owner_id = p_owner_id and status = 'pending') then
    return jsonb_build_object('success', false, 'code', 'pending_payment', 'message', 'You have a payment awaiting confirmation. Complete or resolve that checkout before redeeming a promo code.');
  end if;

  if exists (select 1 from public.promo_code_redemptions where owner_id = p_owner_id and promo_code = v_code) then
    return jsonb_build_object('success', false, 'code', 'already_redeemed', 'message', 'This promo code has already been used on your account.');
  end if;

  if v_workspace.plan in ('admin', 'lifetime') then
    return jsonb_build_object('success', false, 'code', 'already_full_access', 'message', 'Your workspace already has permanent full access.');
  end if;

  if v_code = 'FREE4LIFE' then
    insert into public.promo_code_redemptions(owner_id, promo_code, access_expires_at)
    values (p_owner_id, v_code, null);

    update public.workspaces
    set plan = 'lifetime',
        subscription_interval = null,
        subscription_status = 'active',
        subscription_started_at = now(),
        subscription_expires_at = null,
        daily_episode_limit = 6,
        monthly_episode_limit = 180,
        updated_at = now()
    where owner_id = p_owner_id;

    return jsonb_build_object(
      'success', true, 'code', v_code, 'benefit', 'lifetime',
      'expires_at', null,
      'message', 'FREE4LIFE applied. Your workspace now has permanent, unrestricted Podcasti product access.'
    );
  end if;

  v_is_active_paid := v_workspace.plan in ('pro', 'business')
    and v_workspace.subscription_status = 'active'
    and v_workspace.subscription_expires_at > now();

  v_expiry := case when v_is_active_paid
    then v_workspace.subscription_expires_at + interval '1 month'
    else now() + interval '1 month' end;
  v_interval := case when v_is_active_paid
    then coalesce(v_workspace.subscription_interval, 'monthly')
    else 'monthly' end;

  insert into public.promo_code_redemptions(owner_id, promo_code, access_expires_at)
  values (p_owner_id, v_code, v_expiry);

  update public.workspaces
  set plan = 'pro',
      subscription_interval = v_interval,
      subscription_status = 'active',
      subscription_started_at = case when v_is_active_paid then coalesce(subscription_started_at, now()) else now() end,
      subscription_expires_at = v_expiry,
      daily_episode_limit = 6,
      monthly_episode_limit = 180,
      updated_at = now()
  where owner_id = p_owner_id;

  return jsonb_build_object(
    'success', true, 'code', v_code, 'benefit', 'one_month',
    'expires_at', v_expiry,
    'message', '1MONTH applied. Your paid Podcasti access is active for one month and will expire automatically.'
  );
end;
$$;

revoke all on function public.redeem_promo_code(uuid, text) from public, anon, authenticated;
grant execute on function public.redeem_promo_code(uuid, text) to service_role;
comment on function public.redeem_promo_code(uuid, text) is
  'Server-only atomic redemption. Each account can redeem FREE4LIFE and 1MONTH at most once.';

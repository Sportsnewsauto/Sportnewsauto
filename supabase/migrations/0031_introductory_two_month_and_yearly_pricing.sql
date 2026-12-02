-- Introduce the two-month new-customer offer and update yearly pricing.
-- Historic pending payments keep a NULL duration and retain their original
-- amount/term verification so existing callbacks can still complete safely.

alter table public.billing_payments
  add column if not exists duration_months smallint;

alter table public.billing_payments
  drop constraint if exists billing_payments_amount_ksh_check;

alter table public.billing_payments
  add constraint billing_payments_amount_ksh_check
  check (
    (
      plan_interval = 'monthly'
      and (
        (duration_months is null and amount_ksh = 3000)
        or (duration_months = 1 and amount_ksh = 3000)
        or (duration_months = 2 and amount_ksh = 4500)
      )
    )
    or
    (
      plan_interval = 'yearly'
      and (
        (duration_months is null and amount_ksh = 15000)
        or (duration_months = 12 and amount_ksh = 25000)
      )
    )
  );

comment on column public.billing_payments.duration_months is
  'Number of months purchased. NULL is reserved for historic payments created before explicit payment durations were recorded.';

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

  -- Historic payments keep their original 3,000/month and 15,000/year terms.
  -- New payments must match both the stored amount and the stored duration.
  if v_payment.duration_months is null then
    if (v_payment.plan_interval = 'monthly' and p_amount <> 3000)
       or (v_payment.plan_interval = 'yearly' and p_amount <> 15000) then
      raise exception 'The M-Pesa amount does not match the historic Podcasti payment.';
    end if;
    v_period := case
      when v_payment.plan_interval = 'yearly' then interval '1 year'
      else interval '1 month'
    end;
  else
    if not (
      (v_payment.plan_interval = 'monthly' and v_payment.duration_months = 1 and p_amount = 3000)
      or (v_payment.plan_interval = 'monthly' and v_payment.duration_months = 2 and p_amount = 4500)
      or (v_payment.plan_interval = 'yearly' and v_payment.duration_months = 12 and p_amount = 25000)
    ) then
      raise exception 'The M-Pesa amount and duration do not match the selected Podcasti plan.';
    end if;
    v_period := make_interval(months => v_payment.duration_months::integer);
  end if;

  select * into v_workspace
  from public.workspaces
  where owner_id = v_payment.owner_id
  for update;

  if not found or v_workspace.plan in ('admin', 'lifetime') then
    raise exception 'This account cannot be upgraded through customer billing.';
  end if;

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
      daily_episode_limit = 6,
      monthly_episode_limit = 180,
      updated_at = now()
  where owner_id = v_payment.owner_id;

  return true;
end;
$$;

revoke all on function public.complete_mpesa_subscription(text, integer, text, text, jsonb)
  from public, anon, authenticated;
grant execute on function public.complete_mpesa_subscription(text, integer, text, text, jsonb)
  to service_role;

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

  -- Historic payments keep their original 3,000/month and 15,000/year terms.
  -- New payments must match both the stored amount and the stored duration.
  if v_payment.duration_months is null then
    if (v_payment.plan_interval = 'monthly' and p_amount <> 3000)
       or (v_payment.plan_interval = 'yearly' and p_amount <> 15000) then
      raise exception 'The Flutterwave amount does not match the historic Podcasti payment.';
    end if;
    v_period := case
      when v_payment.plan_interval = 'yearly' then interval '1 year'
      else interval '1 month'
    end;
  else
    if not (
      (v_payment.plan_interval = 'monthly' and v_payment.duration_months = 1 and p_amount = 3000)
      or (v_payment.plan_interval = 'monthly' and v_payment.duration_months = 2 and p_amount = 4500)
      or (v_payment.plan_interval = 'yearly' and v_payment.duration_months = 12 and p_amount = 25000)
    ) then
      raise exception 'The Flutterwave amount and duration do not match the selected Podcasti plan.';
    end if;
    v_period := make_interval(months => v_payment.duration_months::integer);
  end if;

  select * into v_workspace
  from public.workspaces
  where owner_id = v_payment.owner_id
  for update;

  if not found or v_workspace.plan in ('admin', 'lifetime') then
    raise exception 'This account cannot be upgraded through customer billing.';
  end if;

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
      daily_episode_limit = 6,
      monthly_episode_limit = 180,
      updated_at = now()
  where owner_id = v_payment.owner_id;

  return true;
end;
$$;

revoke all on function public.complete_flutterwave_subscription(text, text, integer, text, jsonb)
  from public, anon, authenticated;
grant execute on function public.complete_flutterwave_subscription(text, text, integer, text, jsonb)
  to service_role;

comment on function public.complete_mpesa_subscription(text, integer, text, text, jsonb) is
  'Activates paid access only after a verified M-Pesa callback. Supports historic 1-month/1-year payments and new monthly, two-month introductory, and yearly terms.';

comment on function public.complete_flutterwave_subscription(text, text, integer, text, jsonb) is
  'Activates paid access only after server verification of the Flutterwave transaction. Supports historic 1-month/1-year payments and new monthly, two-month introductory, and yearly terms.';

"use client";

import { useCallback, useEffect, useState } from "react";
import Script from "next/script";

type FlutterwaveInlinePayment = {
  id?: string | number;
  transaction_id?: string | number;
  tx_ref?: string;
  status?: string;
};

type FlutterwaveInlineCheckout = {
  public_key: string;
  tx_ref: string;
  amount: number;
  currency: "KES";
  payload_hash: string;
  payment_options: "card, mpesa";
  customer: { email: string };
  customizations: { title: string; description: string };
};

type FlutterwaveInlineOptions = FlutterwaveInlineCheckout & {
  callback: (payment: FlutterwaveInlinePayment) => void | Promise<void>;
  onclose: (incomplete: boolean) => void;
};

declare global {
  interface Window {
    FlutterwaveCheckout?: (options: FlutterwaveInlineOptions) => { close: () => void };
  }
}

type BillingStatus = {
  plan: "free" | "pro" | "admin" | "lifetime";
  is_paid: boolean;
  new_customer_offer_available: boolean | null;
  subscription_interval: "monthly" | "yearly" | null;
  subscription_expires_at: string | null;
  days_remaining: number | null;
  mpesa_ready: boolean;
  flutterwave_ready: boolean;
  pending_payment: { id: string; plan_interval: string; amount_ksh: number; payment_provider: "mpesa" | "flutterwave"; created_at: string; result_description?: string | null } | null;
  usage: {
    feeds: number; feeds_limit: number | null;
    free_episodes_used: number; free_episodes_limit: number | null; free_episodes_remaining: number | null;
    episodes_last_30_days: number; episodes_30_day_limit: number | null;
    episodes_today: number; episodes_daily_limit: number | null;
  };
};

export default function SubscriptionManager() {
  const [status, setStatus] = useState<BillingStatus | null>(null);
  const [flutterwaveScriptReady, setFlutterwaveScriptReady] = useState(false);
  const [phone, setPhone] = useState("");
  const [promoCode, setPromoCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const refresh = useCallback(async (quiet = false) => {
    if (quiet) setRefreshing(true);
    try {
      const response = await fetch("/api/billing/status", { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not load your subscription.");
      setStatus(data);
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load your subscription.");
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    const result = new URLSearchParams(window.location.search).get("payment");
    if (result === "success") {
      setNotice("Flutterwave confirmed your payment. Your Podcasti subscription is active.");
    } else if (result === "pending") {
      setNotice("Flutterwave has returned you to Podcasti, but payment confirmation is still pending. Refresh this page shortly.");
    } else if (result === "cancelled") {
      setNotice("Checkout was cancelled or not completed. No subscription was activated.");
    }
  }, []);

  async function startFlutterwave(interval: "monthly" | "yearly") {
    setError(""); setNotice("");
    if (!flutterwaveScriptReady || typeof window.FlutterwaveCheckout !== "function") {
      setError("The secure payment window is still loading. Please try again.");
      return;
    }

    setBusy(true);
    try {
      const response = await fetch("/api/billing/flutterwave", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ interval }),
      });
      const data = await response.json() as {
        success?: boolean;
        error?: string;
        checkout?: FlutterwaveInlineCheckout;
      };
      if (!response.ok || data.success !== true || !data.checkout) {
        throw new Error(data.error || "Could not prepare the secure payment window.");
      }

      const checkout = data.checkout;
      let modal: { close: () => void } | null = null;
      let callbackHandled = false;

      modal = window.FlutterwaveCheckout!({
        ...checkout,
        callback: async (payment) => {
          callbackHandled = true;
          const transactionId = payment.transaction_id ?? payment.id;
          if (
            String(payment.status || "").toLowerCase() !== "successful" ||
            !transactionId ||
            (payment.tx_ref && payment.tx_ref !== checkout.tx_ref)
          ) {
            setError("Flutterwave has not confirmed a successful payment. You can retry inside the payment window.");
            return;
          }

          setNotice("Payment received. Podcasti is verifying it securely…");
          try {
            const confirmation = await fetch("/api/billing/flutterwave/confirm", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                tx_ref: checkout.tx_ref,
                transaction_id: String(transactionId),
              }),
            });
            const result = await confirmation.json() as {
              success?: boolean;
              error?: string;
              message?: string;
            };

            modal?.close();
            if (!confirmation.ok || result.success !== true) {
              setNotice(result.error || "Payment was submitted. Do not pay again; refresh your subscription status while Podcasti completes verification.");
              setBusy(false);
              await refresh(true);
              return;
            }

            setNotice(result.message || "Payment verified. Your Podcasti subscription is active.");
            setBusy(false);
            await refresh(true);
          } catch {
            modal?.close();
            setNotice("Payment was submitted to Flutterwave. Do not pay again; refresh your subscription status while Podcasti confirms it.");
            setBusy(false);
            await refresh(true);
          }
        },
        onclose: (incomplete) => {
          if (!callbackHandled) {
            setBusy(false);
            setNotice(incomplete
              ? "Payment window closed. No subscription was activated. You can reopen checkout whenever you're ready."
              : "Payment window closed. Refresh your subscription status to check for a payment confirmation.");
            void refresh(true);
          }
        },
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not open the secure payment window.");
      setBusy(false);
    }
  }

  async function applyPromoCode() {
    const code = promoCode.trim();
    if (!code) {
      setError("Enter a promo code.");
      return;
    }
    setBusy(true); setError(""); setNotice("");
    try {
      const response = await fetch("/api/billing/promo", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      const data = await response.json();
      if (!response.ok || data.success !== true) {
        throw new Error(data.error || "Could not apply this promo code.");
      }
      setPromoCode("");
      setNotice(data.message || "Promo code applied successfully.");
      await refresh(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not apply this promo code.");
    } finally {
      setBusy(false);
    }
  }

  async function startPayment(interval: "monthly" | "yearly") {
    setBusy(true); setError(""); setNotice("");
    try {
      const response = await fetch("/api/billing/mpesa", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ interval, phone }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not start M-Pesa checkout.");
      setNotice(data.message || "M-Pesa payment prompt requested. Check your phone.");
      await refresh(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start M-Pesa checkout.");
    } finally {
      setBusy(false);
    }
  }

  if (!status && !error) {
    return <section className="dash-main"><p>Loading subscription…</p></section>;
  }

  const hasUnlimitedAccess = status?.plan === "admin" || status?.plan === "lifetime";
  const planTitle = status?.plan === "admin"
    ? "Admin"
    : status?.plan === "lifetime"
      ? "Lifetime"
      : status?.is_paid
        ? status.subscription_interval === "yearly" ? "Yearly" : "Monthly"
        : "Free";
  const expiry = status?.subscription_expires_at
    ? new Intl.DateTimeFormat("en-KE", { dateStyle: "medium", timeZone: "Africa/Nairobi" }).format(new Date(status.subscription_expires_at))
    : null;

  return (
    <>
    <Script
      src="https://checkout.flutterwave.com/v3.js"
      strategy="afterInteractive"
      onReady={() => setFlutterwaveScriptReady(true)}
    />
    <section className="dash-main">
      <div className="dash-top">
        <div><p className="section-kicker">ACCOUNT</p><h1>Subscription</h1><p>Manage your Podcasti plan, usage and renewal.</p></div>
        <span className="status">Current plan</span>
      </div>

      {error && <p className="auth-error" role="alert">{error}</p>}
      {notice && <p className="auth-notice" role="status">{notice}</p>}

      {status && <>
        <div className="panel subscription-panel">
          <div className="panel-heading-row">
            <div><p className="section-kicker">YOUR PLAN</p><h2>{planTitle} plan</h2></div>
            {status.plan === "admin" ? <span className="status">Platform Admin</span> : status.plan === "lifetime" ? <span className="status">Lifetime access</span> : status.is_paid ? <span className="status">Active</span> : <span className="pill">Free plan</span>}
          </div>
          {status.plan === "lifetime" ? (
            <p>Your workspace has permanent, unrestricted Podcasti product access. It does not grant platform-owner or account-management permissions.</p>
          ) : status.is_paid && status.plan !== "admin" ? (
            <p>Renews by customer payment. Your current subscription expires on <strong>{expiry}</strong>{status.days_remaining !== null ? ` ( ${status.days_remaining} days remaining )` : ""}.</p>
          ) : status.plan === "admin" ? (
            <p>The platform Admin workspace is not billed through customer subscriptions.</p>
          ) : (
            <p>Free access includes one successful episode for the lifetime of the account. Upgrade to generate more episodes and enable automatic schedules.</p>
          )}
          <div className="billing-usage-grid">
            <div><span>Free lifetime episode</span><strong>{hasUnlimitedAccess ? "Full access" : status.usage.free_episodes_limit === null ? "Paid access" : `${status.usage.free_episodes_used} / 1 used`}</strong></div>
            <div><span>RSS feeds</span><strong>{status.usage.feeds}{status.usage.feeds_limit === null ? " / Unlimited" : ` / ${status.usage.feeds_limit}`}</strong></div>
            <div><span>Episodes today</span><strong>{status.usage.episodes_today}{hasUnlimitedAccess ? " / Unlimited" : status.is_paid ? ` / ${status.usage.episodes_daily_limit}` : ""}</strong></div>
            <div><span>Episodes in 30 days</span><strong>{status.usage.episodes_last_30_days}{hasUnlimitedAccess ? " / Unlimited" : status.is_paid ? ` / ${status.usage.episodes_30_day_limit}` : ""}</strong></div>
          </div>
        </div>

        {status.plan !== "admin" && status.plan !== "lifetime" && <>
          <div className="panel">
            <p className="section-kicker">NEW CUSTOMER INTRODUCTORY OFFER</p>
            <h2>Choose your Podcasti subscription</h2>
            <div className="section-form" style={{ marginTop: 20 }}>
              <label>Promo code
                <input
                  type="text"
                  autoComplete="off"
                  maxLength={32}
                  value={promoCode}
                  onChange={event => setPromoCode(event.target.value)}
                  placeholder="Enter promo code"
                  aria-label="Promo code"
                />
              </label>
              <div className="integration-actions">
                <button className="btn btn-outline" type="button" disabled={busy || !promoCode.trim()} onClick={() => void applyPromoCode()}>
                  {busy ? "Applying…" : "Apply promo code"}
                </button>
              </div>
              <p className="microcopy">Each promo code can be redeemed once per account. Enter a valid code to activate access without payment.</p>
            </div>
            <div className="pricing-grid subscription-pricing">
              <article className="plan">
                <h3>Monthly</h3>
                <p>Full podcast automation with manual monthly renewals.</p>
                {status.new_customer_offer_available === true ? (
                  <>
                    <div className="price">KSh 4,500 <small>/ first 2 months</small></div>
                    <p><del>KSh 6,000</del> · Save KSh 1,500 (25%)</p>
                    <p className="microcopy">New customers only. After the introductory period, renew manually at KSh 3,000 per month.</p>
                  </>
                ) : status.new_customer_offer_available === false ? (
                  <>
                    <div className="price">KSh 3,000 <small>/ month</small></div>
                    <p>Standard monthly renewal. Pay manually when your access expires.</p>
                  </>
                ) : (
                  <p className="microcopy">New-customer pricing will be confirmed securely before checkout.</p>
                )}
                <ul><li>Up to 6 episodes per day</li><li>180 episodes per rolling 30 days</li><li>20 RSS feeds</li><li>Set a minimum narration target up to 9,000 characters; complete scripts may be longer</li><li>All customer voices (Heart and Michael are Admin-only)</li><li>Automatic scheduling and manual runs</li></ul>
                <div className="integration-actions">
                  {status.flutterwave_ready && <button className="btn btn-primary" disabled={busy || !flutterwaveScriptReady} onClick={() => void startFlutterwave("monthly")}>{busy ? "Preparing secure checkout…" : "Pay by Card or M-Pesa"}</button>}
                  {status.mpesa_ready && <button className="btn btn-outline" disabled={busy || !phone.trim()} onClick={() => void startPayment("monthly")}>Pay directly with M-Pesa</button>}
                </div>
              </article>
              <article className="plan featured">
                <span className="eyebrow">BEST VALUE</span>
                <h3 style={{ marginTop: 14 }}>Yearly</h3>
                <p>One payment for 12 months of Podcasti access.</p>
                <div className="price">KSh 25,000 <small>/ year</small></div>
                <ul><li>Everything in Monthly</li><li>12 months of access</li><li>Equivalent to about KSh 2,083 per month</li><li>Renew manually by card or M-Pesa when your year ends</li></ul>
                <div className="integration-actions">
                  {status.flutterwave_ready && <button className="btn btn-primary" disabled={busy || !flutterwaveScriptReady} onClick={() => void startFlutterwave("yearly")}>{busy ? "Preparing secure checkout…" : "Pay by Card or M-Pesa"}</button>}
                  {status.mpesa_ready && <button className="btn btn-outline" disabled={busy || !phone.trim()} onClick={() => void startPayment("yearly")}>Pay directly with M-Pesa</button>}
                </div>
              </article>
            </div>
            <div className="section-form" style={{ marginTop: 20 }}>
              <label>M-Pesa phone number (only needed for direct Safaricom M-Pesa)
                <input inputMode="tel" autoComplete="tel" value={phone} onChange={event => setPhone(event.target.value)} placeholder="0712345678" />
              </label>
              {!status.flutterwave_ready && !status.mpesa_ready && <p className="auth-notice">Online payments are not configured yet. The administrator must configure a Flutterwave V3 Secret Key or Safaricom Daraja credentials in Cloudflare.</p>}
              
              {status.flutterwave_ready && <p className="microcopy">Choose Visa, Mastercard or M-Pesa in a secure payment window without leaving Podcasti. Subscription access is activated only after server-side payment verification.</p>}
              {status.mpesa_ready && <p className="microcopy">Direct Safaricom M-Pesa STK checkout is also available when configured.</p>}
            </div>
            {status.pending_payment && <div className="auth-notice" style={{ marginTop: 16 }}>
              {status.pending_payment.payment_provider === "flutterwave" ? "Flutterwave card or M-Pesa" : "Safaricom M-Pesa"} payment pending for the {status.pending_payment.plan_interval} plan (KSh {status.pending_payment.amount_ksh.toLocaleString()}). Complete the payment with Flutterwave or M-Pesa, then refresh this page to check the result.
              {status.pending_payment.payment_provider === "flutterwave" && status.pending_payment.result_description && <p className="microcopy">{status.pending_payment.result_description}</p>}
            </div>}
            <div className="integration-actions" style={{ marginTop: 14 }}>
              <button className="btn btn-outline" onClick={() => void refresh(true)} disabled={refreshing}>{refreshing ? "Refreshing…" : "Refresh payment status"}</button>
            </div>
          </div>
          {!status.is_paid && <div className="panel">
            <h2>Free plan limits</h2>
            <p>One successful lifetime episode, up to 5,000 script characters per episode, two RSS feeds, one voice (Bella), and no recurring schedule. Free access does not renew automatically.</p>
          </div>}
        </>}
        {status.plan !== "admin" && status.plan !== "lifetime" && <p className="microcopy">Payments can be completed by Visa, Mastercard or M-Pesa through Flutterwave V3 hosted checkout, or directly through Safaricom M-Pesa where configured. Monthly and yearly subscriptions are renewed by starting another payment; automatic recurring deductions are not enabled.</p>}
      </>}
    </section>
    </>
  );
}

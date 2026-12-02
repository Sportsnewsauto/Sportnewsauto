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
  pending_payment: { id: string; plan_interval: string; amount_ksh: number; payment_provider: "mpesa"; created_at: string } | null;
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
  const [selectedPlan, setSelectedPlan] = useState<"monthly" | "yearly" | null>(null);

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
            modal?.close();
            setBusy(false);
            setError("This payment was not completed, so no subscription was activated. You can start a new payment whenever you are ready.");
            void refresh(true);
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

  const selectedInterval = selectedPlan ?? status?.subscription_interval ?? "monthly";
  const selectedPrice = selectedInterval === "yearly"
    ? "KSh 25,000"
    : status?.new_customer_offer_available === true
      ? "KSh 4,500 for 2 months"
      : "KSh 3,000 per month";

  return (
    <>
      <Script
        src="https://checkout.flutterwave.com/v3.js"
        strategy="afterInteractive"
        onReady={() => setFlutterwaveScriptReady(true)}
      />
      <section className="dash-main subscription-page">
        <div className="dash-top subscription-page-header">
          <div>
            <p className="section-kicker">ACCOUNT BILLING</p>
            <h1>Subscription</h1>
            <p>Manage your plan and choose how to pay.</p>
          </div>
          <button className="btn btn-outline subscription-refresh" type="button" onClick={() => void refresh(true)} disabled={refreshing}>
            {refreshing ? "Refreshing…" : "Refresh status"}
          </button>
        </div>

        {error && <p className="auth-error" role="alert">{error}</p>}
        {notice && <p className="auth-notice" role="status">{notice}</p>}

        {!status && error && (
          <div className="panel subscription-load-error">
            <p>Your subscription details could not be loaded.</p>
            <button className="btn btn-primary" type="button" onClick={() => void refresh(true)} disabled={refreshing}>
              {refreshing ? "Retrying…" : "Try again"}
            </button>
          </div>
        )}

        {status && (
          <>
            <section className="panel subscription-current-plan">
              <div className="subscription-current-heading">
                <div>
                  <p className="section-kicker">CURRENT PLAN</p>
                  <div className="subscription-plan-title">
                    <h2>{planTitle}</h2>
                    <span className={status.is_paid || hasUnlimitedAccess ? "subscription-state subscription-state-active" : "subscription-state"}>
                      {status.plan === "admin" ? "Platform admin" : status.plan === "lifetime" ? "Lifetime access" : status.is_paid ? "Active" : "Free"}
                    </span>
                  </div>
                  <p className="subscription-current-copy">
                    {status.plan === "admin"
                      ? "Your admin workspace has unrestricted access and is not billed."
                      : status.plan === "lifetime"
                        ? "Your workspace has permanent Podcasti access."
                        : status.is_paid
                          ? "Your plan is paid and active. Renew manually when you are ready."
                          : "Your free plan is active. Upgrade whenever you need more capacity."}
                    {status.is_paid && expiry ? " Expires " + expiry + "." : ""}
                  </p>
                </div>
                {!hasUnlimitedAccess && (
                  <div className="subscription-free-summary">
                    {status.is_paid
                      ? "Manual renewal · No automatic deductions"
                      : "1 lifetime episode · 2 RSS feeds · 5,000 characters · Bella voice"}
                  </div>
                )}
              </div>

              <div className="billing-usage-grid subscription-usage-grid">
                <div>
                  <span>Free episode usage</span>
                  <strong>{hasUnlimitedAccess ? "Unlimited" : status.usage.free_episodes_limit === null ? "Paid access" : String(status.usage.free_episodes_used) + " / 1"}</strong>
                </div>
                <div>
                  <span>RSS feeds</span>
                  <strong>{String(status.usage.feeds) + (status.usage.feeds_limit === null ? " / Unlimited" : " / " + status.usage.feeds_limit)}</strong>
                </div>
                <div>
                  <span>Episodes today</span>
                  <strong>{String(status.usage.episodes_today) + (hasUnlimitedAccess ? " / Unlimited" : status.is_paid ? " / " + status.usage.episodes_daily_limit : "")}</strong>
                </div>
                <div>
                  <span>Episodes in 30 days</span>
                  <strong>{String(status.usage.episodes_last_30_days) + (hasUnlimitedAccess ? " / Unlimited" : status.is_paid ? " / " + status.usage.episodes_30_day_limit : "")}</strong>
                </div>
              </div>
            </section>

            {status.plan !== "admin" && status.plan !== "lifetime" && (
              <>
                <section className="subscription-section">
                  <div className="subscription-section-heading">
                    <div>
                      <p className="section-kicker">PLANS</p>
                      <h2>{status.is_paid ? "Renew or change your plan" : "Choose a plan"}</h2>
                    </div>
                    <span>Manual payment · No recurring charges</span>
                  </div>

                  <div className="pricing-grid subscription-pricing subscription-plan-grid">
                    <article className={"plan subscription-plan-card" + (selectedInterval === "monthly" ? " selected" : "")}>
                      <div className="subscription-plan-card-head">
                        <div>
                          <h3>Monthly</h3>
                          <p>Flexible access with manual monthly renewal.</p>
                        </div>
                        {selectedInterval === "monthly" && <span className="subscription-selected-label">Selected</span>}
                      </div>

                      {status.new_customer_offer_available === true ? (
                        <div className="subscription-price-block">
                          <div className="price">KSh 4,500 <small>/ first 2 months</small></div>
                          <p>Then KSh 3,000 per month. Save KSh 1,500 on the introductory period.</p>
                        </div>
                      ) : status.new_customer_offer_available === false ? (
                        <div className="subscription-price-block">
                          <div className="price">KSh 3,000 <small>/ month</small></div>
                          <p>Renew manually each month.</p>
                        </div>
                      ) : (
                        <div className="subscription-price-block">
                          <div className="price">KSh 3,000 <small>/ month standard</small></div>
                          <p>Any first-purchase offer is checked and applied securely at checkout.</p>
                        </div>
                      )}

                      <ul className="subscription-benefits">
                        <li>Up to 6 episodes per day</li>
                        <li>180 episodes per rolling 30 days</li>
                        <li>Up to 20 RSS feeds</li>
                        <li>Up to 9,000-character narration target</li>
                        <li>Scheduled automation and manual runs</li>
                      </ul>
                      <button
                        className={"btn " + (selectedInterval === "monthly" ? "btn-primary" : "btn-outline") + " subscription-select-plan"}
                        type="button"
                        aria-pressed={selectedInterval === "monthly"}
                        onClick={() => setSelectedPlan("monthly")}
                      >
                        {selectedInterval === "monthly" ? "Monthly selected" : "Choose monthly"}
                      </button>
                    </article>

                    <article className={"plan subscription-plan-card" + (selectedInterval === "yearly" ? " selected" : "")}>
                      <div className="subscription-plan-card-head">
                        <div>
                          <h3>Yearly</h3>
                          <p>One payment for a full year of access.</p>
                        </div>
                        <span className="subscription-selected-label subscription-best-value">Best value</span>
                      </div>
                      <div className="subscription-price-block">
                        <div className="price">KSh 25,000 <small>/ 12 months</small></div>
                        <p>About KSh 2,083 per month, paid once for the year.</p>
                      </div>
                      <ul className="subscription-benefits">
                        <li>Everything included in Monthly</li>
                        <li>12 months of access</li>
                        <li>Up to 6 episodes per day</li>
                        <li>180 episodes per rolling 30 days</li>
                        <li>Renew manually when your year ends</li>
                      </ul>
                      <button
                        className={"btn " + (selectedInterval === "yearly" ? "btn-primary" : "btn-outline") + " subscription-select-plan"}
                        type="button"
                        aria-pressed={selectedInterval === "yearly"}
                        onClick={() => setSelectedPlan("yearly")}
                      >
                        {selectedInterval === "yearly" ? "Yearly selected" : "Choose yearly"}
                      </button>
                    </article>
                  </div>
                </section>

                <section className="panel subscription-checkout-panel">
                  <div className="subscription-checkout-heading">
                    <div>
                      <p className="section-kicker">PAYMENT</p>
                      <h2>Complete your payment</h2>
                      <p>Selected plan: <strong>{selectedInterval === "yearly" ? "Yearly" : "Monthly"}</strong> · {selectedPrice}</p>
                    </div>
                    <span className="subscription-secure-note">Secure checkout</span>
                  </div>

                  <div className="subscription-payment-actions">
                    <button
                      className="btn btn-primary"
                      type="button"
                      disabled={busy || !status.flutterwave_ready || !flutterwaveScriptReady}
                      onClick={() => void startFlutterwave(selectedInterval)}
                    >
                      {busy
                        ? "Preparing checkout…"
                        : !status.flutterwave_ready
                          ? "Card / Flutterwave M-Pesa unavailable"
                          : !flutterwaveScriptReady
                            ? "Loading secure checkout…"
                            : "Pay by card or M-Pesa"}
                    </button>
                    <div className="subscription-direct-mpesa">
                      <label htmlFor="subscription-mpesa-phone">Safaricom M-Pesa phone number</label>
                      <input
                        id="subscription-mpesa-phone"
                        inputMode="tel"
                        autoComplete="tel"
                        value={phone}
                        onChange={event => setPhone(event.target.value)}
                        placeholder="0712 345 678"
                        aria-describedby="subscription-mpesa-help"
                      />
                      <button
                        className="btn btn-outline"
                        type="button"
                        disabled={busy || !status.mpesa_ready || !phone.trim()}
                        onClick={() => void startPayment(selectedInterval)}
                      >
                        {!status.mpesa_ready
                          ? "Direct M-Pesa unavailable"
                          : !phone.trim()
                            ? "Enter phone number to pay"
                            : "Pay directly with M-Pesa"}
                      </button>
                    </div>
                  </div>

                  {!status.flutterwave_ready && !status.mpesa_ready && (
                    <p className="subscription-payment-help" id="subscription-mpesa-help">
                      Payment options are temporarily unavailable. Your plan will not change until a payment is verified. Please contact Podcasti support if you need help.
                    </p>
                  )}
                  {status.flutterwave_ready && status.mpesa_ready && (
                    <p className="subscription-payment-help" id="subscription-mpesa-help">
                      Card, Flutterwave M-Pesa and direct Safaricom STK are available. Podcasti activates your plan only after the provider confirms payment.
                    </p>
                  )}
                  {(!status.flutterwave_ready || !status.mpesa_ready) && (status.flutterwave_ready || status.mpesa_ready) && (
                    <p className="subscription-payment-help" id="subscription-mpesa-help">
                      Only the payment methods marked available can be used right now. Your plan changes after payment verification.
                    </p>
                  )}

                  {status.pending_payment && (
                    <div className="subscription-mpesa-pending" role="status">
                      <strong>M-Pesa prompt awaiting confirmation</strong>
                      <span>
                        Check your phone to approve the {status.pending_payment.plan_interval} payment of KSh {status.pending_payment.amount_ksh.toLocaleString()}, or wait for Safaricom's result before requesting another direct M-Pesa prompt.
                      </span>
                    </div>
                  )}

                  <details className="subscription-promo">
                    <summary>Have a promo code?</summary>
                    <div className="subscription-promo-form">
                      <input
                        type="text"
                        autoComplete="off"
                        maxLength={32}
                        value={promoCode}
                        onChange={event => setPromoCode(event.target.value)}
                        placeholder="Enter promo code"
                        aria-label="Promo code"
                      />
                      <button className="btn btn-outline" type="button" disabled={busy || !promoCode.trim()} onClick={() => void applyPromoCode()}>
                        {busy ? "Applying…" : "Apply code"}
                      </button>
                    </div>
                    <p>Each promo code can be redeemed once per account.</p>
                  </details>
                </section>

                {!status.is_paid && (
                  <p className="subscription-free-note">
                    Free plan: one successful episode for the lifetime of the account, two RSS feeds, a 5,000-character narration target, Bella voice, and no automatic schedule.
                  </p>
                )}
              </>
            )}

            {hasUnlimitedAccess && (
              <section className="panel subscription-admin-note">
                <p>Your workspace already has full access. Customer checkout is not required.</p>
              </section>
            )}
          </>
        )}
      </section>
    </>
  );
}

import { createHash, randomUUID } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { createAdminClient } from "@/lib/server/supabase-admin";
import { isFlutterwaveConfigured } from "@/lib/server/flutterwave";
import { canUseMonthlyIntroOffer, getSubscriptionCheckoutTerms } from "@/lib/server/subscription-pricing";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (origin && origin !== new URL(request.url).origin) {
    return NextResponse.json({ error: "Cross-site requests are not allowed." }, { status: 403 });
  }

  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user || !user.email) {
    return NextResponse.json({ error: "Please sign in again before starting payment." }, { status: 401 });
  }

  const publicKey = process.env.FLUTTERWAVE_PUBLIC_KEY?.trim() || "";
  const secretKey = process.env.FLUTTERWAVE_SECRET_KEY?.trim() || "";
  if (!isFlutterwaveConfigured() || !publicKey || !secretKey) {
    return NextResponse.json({
      error: "Flutterwave Inline is not fully configured. Add the V3 Public Key, Secret Key and webhook hash to the Cloudflare Worker settings.",
    }, { status: 503 });
  }
  if (!(process.env.SUPABASE_SECRET_KEY || process.env.SUPABASE_SERVICE_ROLE_KEY)) {
    return NextResponse.json({ error: "Secure payment records are not configured. Contact the Podcasti administrator." }, { status: 503 });
  }

  let input: { interval?: unknown };
  try {
    input = await request.json();
  } catch {
    return NextResponse.json({ error: "Choose a subscription plan." }, { status: 400 });
  }

  const interval = input.interval === "yearly" ? "yearly" : input.interval === "monthly" ? "monthly" : null;
  if (!interval) {
    return NextResponse.json({ error: "Choose Monthly or Yearly." }, { status: 400 });
  }

  const { data: workspace, error: workspaceError } = await supabase
    .from("workspaces")
    .select("plan,subscription_started_at")
    .eq("owner_id", user.id)
    .maybeSingle();

  if (workspaceError || !workspace) {
    return NextResponse.json({ error: "Your Podcasti workspace could not be loaded." }, { status: 503 });
  }
  if (workspace.plan === "admin" || workspace.plan === "lifetime") {
    return NextResponse.json({ error: "This full-access workspace does not need customer billing." }, { status: 400 });
  }

  const admin = createAdminClient();
  let useMonthlyIntroOffer = false;
  if (interval === "monthly") {
    try {
      useMonthlyIntroOffer = await canUseMonthlyIntroOffer(admin, user.id, {
        plan: workspace.plan,
        subscription_started_at: workspace.subscription_started_at,
      });
    } catch {
      return NextResponse.json({ error: "Could not verify new-customer pricing. Please refresh and try again." }, { status: 503 });
    }
  }
  const terms = getSubscriptionCheckoutTerms(interval, useMonthlyIntroOffer);
  const { amountKsh: amount, durationMonths } = terms;
  const { data: pending } = await admin.from("billing_payments")
    .select("id,created_at")
    .eq("owner_id", user.id)
    .eq("status", "pending")
    .gte("created_at", new Date(Date.now() - 10 * 60 * 1000).toISOString())
    .limit(1)
    .maybeSingle();

  if (pending) {
    return NextResponse.json({
      error: "You already have a payment waiting for confirmation. Complete it or refresh your Subscription page before starting another payment.",
    }, { status: 409 });
  }

  const reference = "fw" + randomUUID().replace(/-/g, "");
  const { data: payment, error: insertError } = await admin.from("billing_payments")
    .insert({
      owner_id: user.id,
      plan_interval: interval,
      amount_ksh: amount,
      duration_months: durationMonths,
      phone_number: null,
      payment_provider: "flutterwave",
      tx_ref: reference,
      status: "pending",
      result_description: "Flutterwave Inline checkout awaiting card or M-Pesa payment.",
    })
    .select("tx_ref,amount_ksh")
    .single();

  if (insertError || !payment) {
    return NextResponse.json({ error: "Could not create the secure payment record. Please try again." }, { status: 503 });
  }

  // Bind the amount, currency, customer email and reference to the server-side
  // secret. Flutterwave validates this hash before accepting the payment.
  const hashedSecretKey = createHash("sha256").update(secretKey, "utf8").digest("hex");
  const hashInput = `${payment.amount_ksh}KES${user.email}${payment.tx_ref}${hashedSecretKey}`;
  const payloadHash = createHash("sha256").update(hashInput, "utf8").digest("hex");

  return NextResponse.json({
    success: true,
    checkout: {
      public_key: publicKey,
      tx_ref: payment.tx_ref,
      amount: payment.amount_ksh,
      currency: "KES",
      payload_hash: payloadHash,
      payment_options: "card, mpesa",
      customer: { email: user.email },
      customizations: {
        title: "Podcasti",
        description: terms.description,
      },
    },
    message: "Opening secure card and M-Pesa checkout over Podcasti.",
  }, { headers: { "Cache-Control": "no-store" } });
}

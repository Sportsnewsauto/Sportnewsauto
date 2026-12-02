import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { createAdminClient } from "@/lib/server/supabase-admin";
import { completeVerifiedFlutterwavePayment } from "@/lib/server/flutterwave";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (origin && origin !== new URL(request.url).origin) {
    return NextResponse.json({ error: "Cross-site requests are not allowed." }, { status: 403 });
  }

  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) {
    return NextResponse.json({ error: "Please sign in again before confirming payment." }, { status: 401 });
  }

  let input: { tx_ref?: unknown; transaction_id?: unknown };
  try {
    input = await request.json();
  } catch {
    return NextResponse.json({ error: "The Flutterwave payment confirmation is incomplete." }, { status: 400 });
  }

  const reference = typeof input.tx_ref === "string" ? input.tx_ref.trim() : "";
  const transactionId = typeof input.transaction_id === "string" || typeof input.transaction_id === "number"
    ? String(input.transaction_id).trim()
    : "";

  if (!/^fw[a-f0-9]{32}$/.test(reference) || !/^\d+$/.test(transactionId)) {
    return NextResponse.json({ error: "The Flutterwave payment reference is invalid." }, { status: 400 });
  }

  const admin = createAdminClient();
  const { data: payment, error: paymentError } = await admin
    .from("billing_payments")
    .select("owner_id,payment_provider,status")
    .eq("tx_ref", reference)
    .maybeSingle();

  if (paymentError || !payment || payment.owner_id !== user.id || payment.payment_provider !== "flutterwave") {
    return NextResponse.json({ error: "This payment does not belong to your signed-in Podcasti account." }, { status: 404 });
  }

  try {
    const completed = await completeVerifiedFlutterwavePayment(reference, transactionId);
    if (!completed) {
      return NextResponse.json({
        success: false,
        pending: true,
        error: "Flutterwave has returned the payment, but server verification is not complete yet. Do not pay again; refresh your subscription status shortly.",
      }, { status: 202, headers: { "Cache-Control": "no-store" } });
    }

    return NextResponse.json({
      success: true,
      message: "Payment verified. Your Podcasti subscription is active.",
    }, { headers: { "Cache-Control": "no-store" } });
  } catch {
    return NextResponse.json({
      success: false,
      pending: true,
      error: "Payment was received by Flutterwave. Podcasti is still verifying it; do not pay again. Refresh your subscription status shortly.",
    }, { status: 202, headers: { "Cache-Control": "no-store" } });
  }
}

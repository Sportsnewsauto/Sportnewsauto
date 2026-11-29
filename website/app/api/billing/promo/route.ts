import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { createAdminClient } from "@/lib/server/supabase-admin";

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
    return NextResponse.json({ error: "Please sign in before redeeming a promo code." }, { status: 401 });
  }

  let input: { code?: unknown };
  try {
    input = await request.json();
  } catch {
    return NextResponse.json({ error: "Enter a promo code." }, { status: 400 });
  }

  const code = typeof input.code === "string" ? input.code.trim().toUpperCase() : "";
  if (!code || code.length > 32 || /[\\r\\n]/.test(code)) {
    return NextResponse.json({ error: "Enter a valid promo code." }, { status: 400 });
  }

  if (!(process.env.SUPABASE_SECRET_KEY || process.env.SUPABASE_SERVICE_ROLE_KEY)) {
    return NextResponse.json({ error: "Promo-code redemption is not configured. Contact Podcasti support." }, { status: 503 });
  }

  const admin = createAdminClient();
  const { data, error } = await admin.rpc("redeem_promo_code", {
    p_owner_id: user.id,
    p_code: code,
  });

  if (error || !data || typeof data !== "object") {
    return NextResponse.json({ error: "Could not securely redeem this promo code. Please try again." }, { status: 503 });
  }

  const result = data as {
    success?: boolean;
    code?: string;
    message?: string;
    expires_at?: string | null;
  };

  if (result.success !== true) {
    const status = result.code === "invalid" ? 400 : result.code === "workspace_not_found" ? 503 : 409;
    return NextResponse.json({
      error: result.message || "This promo code could not be applied.",
    }, { status, headers: { "Cache-Control": "no-store" } });
  }

  return NextResponse.json({
    success: true,
    message: result.message || "Promo code applied successfully.",
    expires_at: result.expires_at ?? null,
  }, { headers: { "Cache-Control": "no-store" } });
}

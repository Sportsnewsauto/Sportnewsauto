import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const AGENT_KEYS = [
  "topic_researcher",
  "evidence_checker",
  "originality_reviewer",
  "script_editor",
  "metadata_editor",
  "thumbnail_reviewer",
  "final_quality_gate",
] as const;

const FREQUENCIES = ["manual", "per_episode"] as const;

type AgentKey = (typeof AGENT_KEYS)[number];
type Frequency = (typeof FREQUENCIES)[number];

function isAgentKey(value: unknown): value is AgentKey {
  return typeof value === "string" && (AGENT_KEYS as readonly string[]).includes(value);
}

function isFrequency(value: unknown): value is Frequency {
  return typeof value === "string" && (FREQUENCIES as readonly string[]).includes(value);
}

async function getEligibleUser() {
  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) {
    return { response: NextResponse.json({ error: "Please sign in again." }, { status: 401 }) };
  }

  const { data: workspace, error } = await supabase
    .from("workspaces")
    .select("plan")
    .eq("owner_id", user.id)
    .maybeSingle();

  if (error || !workspace) {
    return { response: NextResponse.json({ error: "Your Podcasti workspace could not be found." }, { status: 503 }) };
  }

  // Admin and permanent Lifetime (FREE4LIFE) are the admin-access tiers.
  // Monthly/yearly Pro and the temporary 1MONTH promo are intentionally excluded.
  if (workspace.plan !== "admin" && workspace.plan !== "lifetime") {
    return { response: NextResponse.json({ error: "Podcast Agents require an Admin or permanent Lifetime access plan." }, { status: 403 }) };
  }

  return { supabase, user, plan: workspace.plan };
}

export async function GET() {
  const access = await getEligibleUser();
  if ("response" in access) return access.response;

  const { data, error } = await access.supabase
    .from("workspace_agents")
    .select("agent_key,enabled,run_frequency,updated_at")
    .eq("owner_id", access.user.id);

  if (error) {
    return NextResponse.json({
      error: "Agent settings are unavailable. Apply Supabase migration 0022_admin_account_agent_settings.sql, then refresh.",
    }, { status: 503 });
  }

  const saved = new Map((data ?? []).map((row) => [row.agent_key, row]));
  const agents = AGENT_KEYS.map((agentKey) => {
    const row = saved.get(agentKey);
    return {
      agent_key: agentKey,
      enabled: row ? row.enabled === true : agentKey === "thumbnail_reviewer",
      run_frequency: isFrequency(row?.run_frequency) ? row.run_frequency : "per_episode",
      updated_at: row?.updated_at ?? null,
    };
  });

  return NextResponse.json({
    plan: access.plan,
    agents,
    execution_ready: false,
    scope: "podcasti_creation_assets_only",
  }, { headers: { "Cache-Control": "no-store" } });
}

export async function PUT(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (origin && origin !== new URL(request.url).origin) {
    return NextResponse.json({ error: "Cross-site requests are not allowed." }, { status: 403 });
  }

  const access = await getEligibleUser();
  if ("response" in access) return access.response;

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Send valid agent settings." }, { status: 400 });
  }

  if (!body || typeof body !== "object" || !Array.isArray((body as { agents?: unknown }).agents)) {
    return NextResponse.json({ error: "The agent settings list is invalid." }, { status: 400 });
  }

  const submitted = (body as { agents: unknown[] }).agents;
  if (submitted.length !== AGENT_KEYS.length) {
    return NextResponse.json({ error: "Submit settings for all available agents." }, { status: 400 });
  }

  const seen = new Set<string>();
  const rows = [];
  for (const item of submitted) {
    if (!item || typeof item !== "object") {
      return NextResponse.json({ error: "An agent setting is invalid." }, { status: 400 });
    }
    const value = item as Record<string, unknown>;
    if (!isAgentKey(value.agent_key) || !isFrequency(value.run_frequency) || typeof value.enabled !== "boolean") {
      return NextResponse.json({ error: "An agent key, enabled state or execution preference is invalid." }, { status: 400 });
    }
    if (seen.has(value.agent_key)) {
      return NextResponse.json({ error: "Duplicate agent settings were submitted." }, { status: 400 });
    }
    seen.add(value.agent_key);
    rows.push({
      owner_id: access.user.id,
      agent_key: value.agent_key,
      enabled: value.enabled,
      run_frequency: value.run_frequency,
      updated_at: new Date().toISOString(),
    });
  }

  const { error } = await access.supabase
    .from("workspace_agents")
    .upsert(rows, { onConflict: "owner_id,agent_key" });

  if (error) {
    return NextResponse.json({ error: "Could not save your account's agent settings. Check that migration 0022 has been applied." }, { status: 503 });
  }

  return NextResponse.json({
    success: true,
    message: "Editorial agent preferences saved for this account.",
  }, { headers: { "Cache-Control": "no-store" } });
}

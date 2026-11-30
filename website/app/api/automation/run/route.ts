import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { dispatchMultiTenantWorker } from "@/lib/server/github-actions";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET() {
  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) {
    return NextResponse.json({ error: "Please sign in again." }, { status: 401 });
  }

  const [activeJobResult, jobResult, freeEpisodeCountResult, workspaceResult] = await Promise.all([
    supabase
      .from("publishing_jobs")
      .select("id,status,created_at,updated_at,payload")
      .eq("owner_id", user.id)
      .eq("job_type", "generate_episode")
      .in("status", ["queued", "processing"])
      .order("created_at", { ascending: false })
      .limit(1)
      .maybeSingle(),
    supabase
      .from("publishing_jobs")
      .select("id,status,created_at,updated_at,payload")
      .eq("owner_id", user.id)
      .eq("job_type", "generate_episode")
      .filter("payload->>source", "eq", "manual")
      .order("created_at", { ascending: false })
      .limit(1)
      .maybeSingle(),
    supabase
      .from("episodes")
      .select("id", { count: "exact", head: true })
      .eq("owner_id", user.id)
      .in("status", ["draft", "queued", "processing", "ready", "published"]),
    supabase
      .from("workspaces")
      .select("plan,subscription_status,subscription_expires_at")
      .eq("owner_id", user.id)
      .maybeSingle(),
  ]);

  if (activeJobResult.error || jobResult.error || freeEpisodeCountResult.error || workspaceResult.error || !workspaceResult.data) {
    return NextResponse.json({ error: "Could not load your automation status. Refresh the dashboard." }, { status: 503 });
  }

  const workspace = workspaceResult.data;
  const expiry = workspace.subscription_expires_at ? Date.parse(workspace.subscription_expires_at) : 0;
  const isAdmin = workspace.plan === "admin";
  const isLifetime = workspace.plan === "lifetime";
  const isPaid = isAdmin || isLifetime || (
    ["pro", "business"].includes(workspace.plan) &&
    workspace.subscription_status === "active" &&
    expiry > Date.now()
  );
  const used = freeEpisodeCountResult.count ?? 0;
  // Surface scheduled jobs as well as manual jobs. The database prevents
  // two generation jobs for one workspace, so the UI must show the same
  // active job that request_manual_automation_run() will enforce.
  const currentJob = activeJobResult.data ?? jobResult.data;
  const payload = currentJob?.payload && typeof currentJob.payload === "object"
    ? currentJob.payload as Record<string, unknown>
    : {};
  const rawActivity = payload.generation_activity;
  const activityRecord = rawActivity && typeof rawActivity === "object"
    ? rawActivity as Record<string, unknown>
    : null;
  const generationActivity = activityRecord && typeof activityRecord.message === "string"
    ? {
        phase: typeof activityRecord.phase === "string" ? activityRecord.phase : null,
        section_number: typeof activityRecord.section_number === "number" ? activityRecord.section_number : null,
        attempt: typeof activityRecord.attempt === "number" ? activityRecord.attempt : null,
        provider: typeof activityRecord.provider === "string" ? activityRecord.provider : null,
        message: activityRecord.message.slice(0, 500),
        updated_at: typeof activityRecord.updated_at === "string" ? activityRecord.updated_at : null,
      }
    : null;

  return NextResponse.json({
    is_paid: isPaid,
    is_unlimited: isAdmin || isLifetime,
    free_episodes_used: used,
    free_episodes_limit: isPaid ? null : 1,
    free_episodes_remaining: isPaid ? null : Math.max(0, 1 - used),
    trial_available: !isPaid && used < 1,
    job: currentJob ? {
      id: currentJob.id,
      status: currentJob.status,
      created_at: currentJob.created_at,
      updated_at: currentJob.updated_at,
      source: typeof payload.source === "string" ? payload.source : "manual",
      free_trial: payload.free_trial === true,
      activity: generationActivity,
    } : null,
  }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (origin && origin !== new URL(request.url).origin) {
    return NextResponse.json({ error: "Cross-site requests are not allowed." }, { status: 403 });
  }

  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) {
    return NextResponse.json({ error: "Please sign in again." }, { status: 401 });
  }

  const { data, error } = await supabase.rpc("request_manual_automation_run");
  if (error) {
    const message = error.message || "Could not queue a manual automation run.";
    const status = error.code === "42501" ? 403 : 400;
    return NextResponse.json({ error: message }, { status });
  }

  const result = Array.isArray(data) ? data[0] : data;
  if (!result?.job_id) {
    return NextResponse.json({ error: "The automation request did not return a job. Refresh and try again." }, { status: 503 });
  }

  // Queue creation is the source of truth. A dispatch problem must not discard
  // the accepted job; the five-minute scheduled worker remains the fallback.
  const workerDispatch = await dispatchMultiTenantWorker();
  const baseMessage = result.already_queued
    ? "An automation run is already queued."
    : result.free_trial
      ? "Your free trial episode has been queued."
      : "Your automation run has been queued.";

  const message = workerDispatch.dispatched
    ? `${baseMessage} The worker has been triggered to check it now.`
    : workerDispatch.reason === "not_configured"
      ? `${baseMessage} The worker will pick it up on its regular scheduled check. Immediate start is not configured yet.`
      : `${baseMessage} An immediate worker start could not be triggered; the regular scheduled check remains as a backup.`;

  return NextResponse.json({
    job: {
      id: result.job_id,
      status: "queued",
      free_trial: result.free_trial === true,
    },
    already_queued: result.already_queued === true,
    worker_triggered: workerDispatch.dispatched,
    message,
  }, { status: 202, headers: { "Cache-Control": "no-store" } });
}

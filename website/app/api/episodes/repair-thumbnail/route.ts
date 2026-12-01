import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { dispatchMultiTenantWorker } from "@/lib/server/github-actions";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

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

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Send a valid episode ID." }, { status: 400 });
  }
  const episodeId = body && typeof body === "object"
    ? (body as Record<string, unknown>).episode_id
    : null;
  if (typeof episodeId !== "string" || !UUID_PATTERN.test(episodeId)) {
    return NextResponse.json({ error: "The episode ID is invalid." }, { status: 400 });
  }

  // The security-definer RPC binds the request to auth.uid(), enforces the
  // Admin/Lifetime entitlement, verifies the Spreaker episode, and deduplicates
  // concurrent requests for the same episode.
  const { data, error } = await supabase.rpc("request_episode_thumbnail_repair", {
    p_episode_id: episodeId,
  });
  if (error) {
    const message = error.message || "Could not queue the thumbnail repair.";
    const status = /Admin and permanent Lifetime|Spreaker episode ID|does not belong|not found/i.test(message)
      ? 403
      : 400;
    return NextResponse.json({ error: message }, { status });
  }

  const result = Array.isArray(data) ? data[0] : data;
  if (!result?.job_id) {
    return NextResponse.json({ error: "The thumbnail repair request did not return a job." }, { status: 503 });
  }

  const workerDispatch = await dispatchMultiTenantWorker();
  const message = result.already_queued
    ? workerDispatch.dispatched
      ? "A thumbnail repair is already queued. The worker has been triggered to check it now."
      : "A thumbnail repair is already queued. The scheduled worker will pick it up."
    : workerDispatch.dispatched
      ? "Thumbnail repair queued. The worker has been triggered; only the image on the existing Spreaker episode will be replaced."
      : "Thumbnail repair queued. The scheduled worker will pick it up; only the image on the existing Spreaker episode will be replaced.";

  return NextResponse.json({
    job_id: result.job_id,
    already_queued: result.already_queued === true,
    worker_triggered: workerDispatch.dispatched,
    message,
  }, { status: 202, headers: { "Cache-Control": "no-store" } });
}

"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";

type GenerationActivity = {
  phase?: string | null;
  section_number?: number | null;
  attempt?: number | null;
  provider?: string | null;
  message: string;
  updated_at?: string | null;
};

type ManualJob = {
  id: string;
  status: "queued" | "processing" | "completed" | "failed" | "cancelled";
  created_at?: string;
  updated_at?: string;
  free_trial?: boolean;
  source?: string;
  activity?: GenerationActivity | null;
};

function statusText(job: ManualJob | null): string {
  if (!job) return "";
  const scheduled = job.source === "workspace_schedule";
  if (job.status === "queued") {
    if (job.activity?.message) return job.activity.message;
    return scheduled
      ? "A scheduled episode is already queued for this workspace. Manual runs are paused until it finishes."
      : "Queued — the worker will pick it up shortly.";
  }
  if (job.status === "processing") {
    if (job.activity?.message) return job.activity.message;
    return scheduled
      ? "Your scheduled episode is currently being generated. Podcasti will not start a second episode for this workspace."
      : "Your episode is being generated and prepared for Spreaker.";
  }
  if (job.status === "queued" && job.activity?.message) return job.activity.message;
  if (job.status === "completed") return "Your episode has been generated. Open Episodes to review or listen.";
  if (job.status === "cancelled") return "This run was cancelled because an allowance was reached.";
  return "The run failed. Check your RSS feed and verified API Connections, then try again.";
}

export default function ManualAutomationRun() {
  const [job, setJob] = useState<ManualJob | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [wakingWorker, setWakingWorker] = useState(false);
  const [isPaid, setIsPaid] = useState(false);
  const [isUnlimited, setIsUnlimited] = useState(false);
  const [freeEpisodesUsed, setFreeEpisodesUsed] = useState(0);
  const [freeEpisodesRemaining, setFreeEpisodesRemaining] = useState<number | null>(1);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const refresh = useCallback(async () => {
    try {
      const response = await fetch("/api/automation/run", { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not load automation status.");
      setJob(data.job ?? null);
      setIsPaid(data.is_paid === true);
      setIsUnlimited(data.is_unlimited === true);
      setFreeEpisodesUsed(Number(data.free_episodes_used) || 0);
      setFreeEpisodesRemaining(typeof data.free_episodes_remaining === "number" ? data.free_episodes_remaining : null);
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load automation status.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    if (!job || !["queued", "processing"].includes(job.status)) return;
    const timer = window.setInterval(() => { void refresh(); }, 10000);
    return () => window.clearInterval(timer);
  }, [job, refresh]);

  async function runNow() {
    setSubmitting(true); setError(""); setNotice("");
    try {
      const response = await fetch("/api/automation/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await response.json();
      if (!response.ok) {
        const message = data.error || "Could not start the automation.";
        if (message.includes("already queued or being generated")) {
          await refresh();
          setNotice("An episode is already queued or being generated for this workspace. The active run is shown above; a second run cannot start until it finishes.");
          return;
        }
        throw new Error(message);
      }
      setJob(data.job);
      setNotice(data.message || "Your automation run has been queued.");
      await refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not start the automation.");
    } finally {
      setSubmitting(false);
    }
  }

  async function wakeWorkerNow() {
    setWakingWorker(true); setError(""); setNotice("");
    try {
      const response = await fetch("/api/automation/dispatch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not trigger the worker.");
      setNotice(data.message || "Worker triggered to check your existing job.");
      void refresh();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not trigger the worker.");
    } finally {
      setWakingWorker(false);
    }
  }

  const active = job?.status === "queued" || job?.status === "processing";
  const freeEpisodeExhausted = !isPaid && freeEpisodesRemaining === 0;

  return (
    <section className="panel manual-run-panel">
      <div className="panel-heading-row">
        <div><p className="section-kicker">ON-DEMAND PRODUCTION</p><h2>Run automation now</h2><p>Generate an episode immediately without enabling a recurring schedule.</p></div>
        <span className={active ? "pill" : "status"}>{active
          ? job?.source === "workspace_schedule"
            ? job.status === "queued" ? "Scheduled · queued" : "Scheduled · generating"
            : job.status === "queued" ? "Queued" : "Generating"
          : "Manual run"}</span>
      </div>
      <p className="microcopy">
        {isUnlimited
          ? "Your full-access plan has no daily or rolling 30-day episode cap."
          : isPaid
            ? "Manual runs count towards the paid plan's daily and rolling 30-day episode allowances."
            : `Free plan: ${freeEpisodesRemaining ?? 0} of 1 lifetime episode remaining. This allowance does not reset.`}
      </p>
      <p className="microcopy">{isUnlimited ? "You have unlimited episode-generation access." : isPaid ? "Paid episodes are governed by your daily and rolling 30-day limits." : `${freeEpisodesUsed} of 1 free lifetime episode used.`}</p>
      {job && <p className="auth-notice" role="status">{statusText(job)}</p>}
      {notice && <p className="auth-notice" role="status">{notice}</p>}
      {error && <p className="auth-error" role="alert">{error}</p>}
      {freeEpisodeExhausted ? (
        <div><p className="auth-error">You have used your one free lifetime episode. Upgrade to continue generating episodes.</p><Link className="btn btn-primary" href="/dashboard/subscription">Upgrade your plan</Link></div>
      ) : (
        <button className="btn btn-primary" onClick={() => void runNow()} disabled={loading || submitting || active}>
          {submitting ? "Starting…" : active
            ? job?.source === "workspace_schedule" ? "Scheduled episode in progress…" : "Run in progress…"
            : isPaid ? "Run automation now" : "Generate your free episode"}
        </button>
      )}
      {job?.status === "queued" && <button type="button" className="btn" onClick={() => void wakeWorkerNow()} disabled={loading || submitting || wakingWorker}>
        {wakingWorker ? "Waking worker…" : "Wake worker now"}
      </button>}
      <p className="microcopy">Requires at least one enabled HTTPS RSS feed, verified Spreaker, and a verified Groq or Gemini connection. Scheduled automation is available on paid subscriptions and lifetime full-access plans.</p>
    </section>
  );
}

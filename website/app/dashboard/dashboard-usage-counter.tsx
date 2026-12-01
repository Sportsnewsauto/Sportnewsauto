"use client";

import { useEffect, useMemo, useState } from "react";
import { createClient } from "@/lib/supabase/client";
import { getLocalDayBounds } from "@/lib/timezone";

type DashboardUsageCounterProps = {
  metric: "generated" | "published";
  initialCount: number | null;
  initialCheckedAt: string;
  initialError?: boolean;
  timezone: string;
  isUnlimitedAccess: boolean;
};

export default function DashboardUsageCounter({
  metric,
  initialCount,
  initialCheckedAt,
  initialError = false,
  timezone,
  isUnlimitedAccess,
}: DashboardUsageCounterProps) {
  const supabase = useMemo(() => createClient(), []);
  const [count, setCount] = useState<number | null>(initialCount);
  const [lastUpdated, setLastUpdated] = useState<string | null>(initialCheckedAt);
  const [refreshError, setRefreshError] = useState(initialError);

  useEffect(() => {
    let active = true;

    async function refreshCount() {
      if (document.visibilityState === "hidden") return;

      const {
        data: { user },
        error: authError,
      } = await supabase.auth.getUser();

      if (authError || !user) {
        if (active) setRefreshError(true);
        return;
      }

      const bounds = getLocalDayBounds(timezone);
      const baseQuery = supabase
        .from("episodes")
        .select("id", { count: "exact", head: true })
        .eq("owner_id", user.id);
      const { count: episodeCount, error } = metric === "generated"
        ? await baseQuery
            .not("generated_at", "is", null)
            .gte("generated_at", bounds.start.toISOString())
            .lt("generated_at", bounds.end.toISOString())
        : await baseQuery
            .eq("status", "published")
            .not("published_at", "is", null)
            .gte("published_at", bounds.start.toISOString())
            .lt("published_at", bounds.end.toISOString());

      if (!active) return;
      if (error || episodeCount === null) {
        setRefreshError(true);
        return;
      }

      setCount(episodeCount);
      setLastUpdated(new Date().toISOString());
      setRefreshError(false);
    }

    void refreshCount();
    const interval = window.setInterval(() => void refreshCount(), 15_000);
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") void refreshCount();
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("focus", onVisibilityChange);

    return () => {
      active = false;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("focus", onVisibilityChange);
    };
  }, [supabase, timezone, metric]);

  const updatedLabel = lastUpdated
    ? new Intl.DateTimeFormat("en-KE", {
        timeZone: timezone,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      }).format(new Date(lastUpdated))
    : null;

  return (
    <>
      <strong>{count === null ? "—" : count.toLocaleString()}</strong>
      <small aria-live="polite">
        {refreshError
          ? "Live update unavailable — showing the last verified count."
          : updatedLabel
            ? `Live · updated at ${updatedLabel} · ${timezone}`
            : `Checking the latest ${metric === "generated" ? "generated" : "published"} count…`}
        {isUnlimitedAccess ? " · Unlimited access" : ""}
      </small>
    </>
  );
}

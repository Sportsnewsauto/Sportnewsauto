"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import SubscriptionManager from "./subscription-manager";
import { createClient } from "@/lib/supabase/client";

type Section = "ai-configuration" | "audio-settings" | "publishing-schedule" | "episodes" | "subscription" | "settings";

type WorkspaceSettings = {
  podcast_name: string;
  podcast_description: string;
  category: string;
  language: string;
  country: string;
  spreaker_show_id: string;
  timezone: string;
  minimum_narration_characters: number;
  editorial_instructions: string;
  tts_provider: "kokoro";
  tts_voice: string;
  publishing_mode: "automatic" | "review";
  automation_enabled: boolean;
  publishing_interval_hours: number;
};

const defaultSettings: WorkspaceSettings = {
  podcast_name: "",
  podcast_description: "",
  category: "General",
  language: "en",
  country: "KE",
  spreaker_show_id: "",
  timezone: "Africa/Nairobi",
  minimum_narration_characters: 5000,
  editorial_instructions: "",
  tts_provider: "kokoro",
  tts_voice: "af_bella",
  publishing_mode: "automatic",
  automation_enabled: false,
  publishing_interval_hours: 8,
};

const PODCASTI_VOICES = [
  { id: "af_alloy", label: "Alloy — American English (female)" },
  { id: "af_aoede", label: "Aoede — American English (female)" },
  { id: "af_bella", label: "Bella — American English (female)" },
  { id: "af_heart", label: "Heart — American English (female)" },
  { id: "af_jessica", label: "Jessica — American English (female)" },
  { id: "af_kore", label: "Kore — American English (female)" },
  { id: "af_nicole", label: "Nicole — American English (female)" },
  { id: "af_nova", label: "Nova — American English (female)" },
  { id: "af_river", label: "River — American English (female)" },
  { id: "af_sarah", label: "Sarah — American English (female)" },
  { id: "af_sky", label: "Sky — American English (female)" },
  { id: "am_adam", label: "Adam — American English (male)" },
  { id: "am_echo", label: "Echo — American English (male)" },
  { id: "am_eric", label: "Eric — American English (male)" },
  { id: "am_fenrir", label: "Fenrir — American English (male)" },
  { id: "am_liam", label: "Liam — American English (male)" },
  { id: "am_michael", label: "Michael — American English (male)" },
  { id: "am_onyx", label: "Onyx — American English (male)" },
  { id: "am_puck", label: "Puck — American English (male)" },
  { id: "am_santa", label: "Santa — American English (male)" },
  { id: "bf_alice", label: "Alice — British English (female)" },
  { id: "bf_emma", label: "Emma — British English (female)" },
  { id: "bf_isabella", label: "Isabella — British English (female)" },
  { id: "bf_lily", label: "Lily — British English (female)" },
  { id: "bm_daniel", label: "Daniel — British English (male)" },
  { id: "bm_fable", label: "Fable — British English (male)" },
  { id: "bm_george", label: "George — British English (male)" },
  { id: "bm_lewis", label: "Lewis — British English (male)" },
] as const;
const ADMIN_ONLY_PODCASTI_VOICES = new Set(["af_heart", "am_michael"]);
const PUBLISHING_INTERVALS = [2, 4, 6, 8] as const;

const POLITICS_FIRST_EDITORIAL_PRESET = `EDITORIAL FOCUS
Focus primarily on United States politics and government, while also covering important general U.S. news.

PRIORITY TOPICS
Prioritize the White House, President and administration, Congress, Senate, House of Representatives, elections, voting, political parties, legislation, public policy, Supreme Court, federal courts, immigration policy, federal budgets, taxes, federal agencies, U.S. foreign policy and major state government decisions.

GENERAL U.S. NEWS
Also cover significant U.S. developments in the economy, business, public safety, crime and justice, health, education, science, technology, infrastructure, environment, severe weather, disasters and issues affecting American communities.

STRICT EXCLUSIONS
Do not select, write, summarize, narrate or publish sports news of any kind. Exclude sports scores, fixtures, teams, athletes, leagues, competitions, tournaments, football, soccer, basketball, baseball, hockey, tennis, golf, cricket, rugby, motorsports, betting and sports commentary.

Do not select, write, summarize, narrate or publish entertainment news. Exclude celebrity and influencer news, actors, singers, musicians, movies, television, streaming shows, music releases, award ceremonies, celebrity gossip, red carpets and pop culture.

Apply these exclusions even when a prohibited story appears inside a general-news RSS feed.

STORY SELECTION
Prefer important political and government developments when suitable, current and supported by evidence. Use significant general U.S. news when no suitable political story is available. Do not invent, pad or force stories to meet a schedule. If no suitable story exists, skip publication.

EDITORIAL STANDARDS
Remain politically neutral. Do not endorse or attack candidates, officials or parties. Attribute claims, distinguish confirmed facts from allegations and opinion, and do not invent quotations, statistics, sources or context. `;

const sectionInfo: Record<Section, { title: string; intro: string }> = {
  "ai-configuration": { title: "AI Configuration", intro: "Set the minimum number of characters for each episode script." },
  "audio-settings": { title: "Audio Settings", intro: "Choose a Podcasti narration voice for your podcast." },
  "publishing-schedule": { title: "Publishing Schedule", intro: "Choose how often your podcast episodes should be generated." },
  episodes: { title: "Episodes", intro: "View episode records belonging to your workspace." },
  subscription: { title: "Subscription", intro: "Review your current plan and its usage allowance." },
  settings: { title: "Workspace Settings", intro: "Manage your workspace name and timezone." },
};

function Notice({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return <p className={error ? "auth-error" : "auth-notice"} role="status">{children}</p>;
}

export default function SectionWorkspace({ section }: { section: Section }) {
  if (section === "ai-configuration" || section === "audio-settings" || section === "publishing-schedule") {
    return <ConfigurationForm section={section} />;
  }
  if (section === "episodes") return <EpisodesList />;
  if (section === "subscription") return <SubscriptionManager />;
  return <WorkspaceProfile />;
}

function ConfigurationForm({ section }: { section: "ai-configuration" | "audio-settings" | "publishing-schedule" }) {
  const supabase = useMemo(() => createClient(), []);
  const [form, setForm] = useState<WorkspaceSettings>(defaultSettings);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [isAdmin, setIsAdmin] = useState(false);
  const [isPaid, setIsPaid] = useState(false);
  const [scriptLimit, setScriptLimit] = useState<number | null>(5000);

  useEffect(() => {
    let active = true;
    async function load() {
      const [{ data, error }, { data: workspace }] = await Promise.all([
        supabase.from("workspace_settings").select("*").maybeSingle(),
        supabase.from("workspaces").select("plan,subscription_status,subscription_expires_at").maybeSingle(),
      ]);
      if (!active) return;
      const fullAccessWorkspace = workspace?.plan === "admin" || workspace?.plan === "lifetime";
      const expiry = workspace?.subscription_expires_at ? Date.parse(workspace.subscription_expires_at) : 0;
      const paidWorkspace = fullAccessWorkspace || (
        ["pro", "business"].includes(workspace?.plan ?? "") &&
        workspace?.subscription_status === "active" &&
        expiry > Date.now()
      );
      const planLimit = fullAccessWorkspace ? null : paidWorkspace ? 9000 : 5000;
      const planDefault = 5000;
      setIsAdmin(fullAccessWorkspace);
      setIsPaid(paidWorkspace && !fullAccessWorkspace);
      setScriptLimit(planLimit);
      if (error) {
        setError("Workspace settings are not available. Apply the latest Supabase migrations, including 0032, then refresh this page.");
      } else if (data) {
        const savedVoice = typeof data.tts_voice === "string" ? data.tts_voice : defaultSettings.tts_voice;
        const voiceExists = PODCASTI_VOICES.some(voice => voice.id === savedVoice);
        const parsedTarget = Number(data.minimum_narration_characters ?? planDefault);
        const savedTarget = Number.isFinite(parsedTarget) ? Math.max(0, Math.trunc(parsedTarget)) : planDefault;
        const savedInterval = Number(data.publishing_interval_hours);
        setForm({
          ...defaultSettings,
          ...data,
          minimum_narration_characters: planLimit === null ? savedTarget : Math.min(savedTarget, planLimit),
          editorial_instructions: typeof data.editorial_instructions === "string" ? data.editorial_instructions.slice(0, 4000) : "",
          tts_voice: voiceExists && (fullAccessWorkspace || paidWorkspace || savedVoice === "af_bella") ? savedVoice : defaultSettings.tts_voice,
          publishing_interval_hours: PUBLISHING_INTERVALS.includes(savedInterval as (typeof PUBLISHING_INTERVALS)[number])
            ? savedInterval
            : defaultSettings.publishing_interval_hours,
        });
      } else {
        setForm({ ...defaultSettings, minimum_narration_characters: planDefault, tts_voice: "af_bella" });
      }
      setLoading(false);
    }
    void load();
    return () => { active = false; };
  }, [supabase]);

  function update<K extends keyof WorkspaceSettings>(key: K, value: WorkspaceSettings[K]) {
    setForm(current => ({ ...current, [key]: value }));
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setNotice("");
    setError("");
    const { data: { user }, error: authError } = await supabase.auth.getUser();
    if (authError || !user) {
      setError("Your session has expired. Sign in again.");
      setSaving(false);
      return;
    }
    if (
      section === "ai-configuration" &&
      (!Number.isInteger(form.minimum_narration_characters) ||
        form.minimum_narration_characters < 0 ||
        (scriptLimit !== null && form.minimum_narration_characters > scriptLimit))
    ) {
      setError(scriptLimit === null
        ? "Choose a non-negative whole-number minimum script target."
        : `Your current plan allows a minimum script target from 0 to ${scriptLimit.toLocaleString()} characters.`);
      setSaving(false);
      return;
    }
    if (
      section === "audio-settings" &&
      (!PODCASTI_VOICES.some(voice => voice.id === form.tts_voice) ||
        (!isAdmin && !isPaid && form.tts_voice !== "af_bella"))
    ) {
      setError("Choose a Podcasti voice available to your workspace.");
      setSaving(false);
      return;
    }
    if (
      section === "publishing-schedule" &&
      !PUBLISHING_INTERVALS.includes(form.publishing_interval_hours as (typeof PUBLISHING_INTERVALS)[number])
    ) {
      setError("Choose a publishing interval of 2, 4, 6 or 8 hours.");
      setSaving(false);
      return;
    }
    let saveError: { message: string } | null = null;
    if (section === "ai-configuration") {
      const result = await supabase.from("workspace_settings").upsert(
        {
          owner_id: user.id,
          minimum_narration_characters: form.minimum_narration_characters,
          editorial_instructions: form.editorial_instructions.trim().slice(0, 4000),
          updated_at: new Date().toISOString(),
        },
        { onConflict: "owner_id" },
      );
      saveError = result.error;
    } else if (section === "audio-settings") {
      const result = await supabase.from("workspace_settings").upsert(
        {
          owner_id: user.id,
          tts_provider: "kokoro",
          tts_voice: form.tts_voice,
          updated_at: new Date().toISOString(),
        },
        { onConflict: "owner_id" },
      );
      saveError = result.error;
    } else {
      const result = await supabase.from("workspace_settings").upsert(
        {
          owner_id: user.id,
          automation_enabled: form.automation_enabled,
          publishing_mode: form.publishing_mode,
          timezone: form.timezone,
          publishing_interval_hours: form.publishing_interval_hours,
          updated_at: new Date().toISOString(),
        },
        { onConflict: "owner_id" },
      );
      saveError = result.error;
    }
    if (saveError) setError(saveError.message);
    else setNotice("Your settings have been saved.");
    setSaving(false);
  }

  const info = sectionInfo[section];
  if (loading) return <section className="dash-main"><p>Loading settings…</p></section>;

  return (
    <section className="dash-main">
      <div className="dash-top"><div><p className="section-kicker">WORKSPACE</p><h1>{info.title}</h1><p>{info.intro}</p></div><span className="pill">Configuration</span></div>
      <form className="panel section-form" onSubmit={save}>
        {section === "ai-configuration" && <>
          <label>Minimum script length (characters)
            <input
              type="number"
              inputMode="numeric"
              min={0}
              max={scriptLimit ?? undefined}
              step={1}
              required
              value={form.minimum_narration_characters}
              onChange={e => update("minimum_narration_characters", Number(e.target.value))}
            />
          </label>
          <p className="microcopy">{scriptLimit === 5000 ? "Free accounts can choose any minimum from 0 to 5,000 characters." : scriptLimit === 9000 ? "Pro and Business accounts can choose any minimum from 0 to 9,000 characters." : "Admin and Lifetime accounts can choose any non-negative minimum; there is no plan-imposed upper limit."} The number you select is the minimum length for the complete episode, not a maximum. The final script may be longer when needed for a complete episode. Each workspace saves its own target. Your editorial instructions below apply only to this workspace; platform-wide factuality and safety requirements still apply. Connect your own AI keys in API Connections.</p>
          <div className="editorial-instructions-panel">
            <label htmlFor="editorial-instructions">Personal editorial instructions (this workspace only)</label>
            <textarea id="editorial-instructions" rows={11} maxLength={4000}
              value={form.editorial_instructions}
              onChange={e => update("editorial_instructions", e.target.value)}
              placeholder="Describe the subjects your podcast should prioritize and any subjects it must avoid."
            />
            <div className="editorial-instructions-footer">
              <p className="microcopy">Up to 4,000 characters. Saved with your workspace; not applied to other accounts.</p>
              <span className="microcopy">{form.editorial_instructions.length.toLocaleString()} / 4,000</span>
            </div>
            <button type="button" className="btn btn-outline btn-small" onClick={() => update("editorial_instructions", POLITICS_FIRST_EDITORIAL_PRESET)}>
              Use politics-first U.S. news preset
            </button>
          </div>
        </>}
        {section === "audio-settings" && <>
          <label>Text-to-speech provider<input value="Podcasti (provided by platform)" readOnly /></label>
          <label>Podcasti voice
            <select required disabled={!isAdmin && !isPaid} value={form.tts_voice} onChange={e => update("tts_voice", e.target.value)}>
              {PODCASTI_VOICES.filter(voice => (isAdmin || !ADMIN_ONLY_PODCASTI_VOICES.has(voice.id)) && (isAdmin || isPaid || voice.id === "af_bella")).map(voice => (
                <option key={voice.id} value={voice.id}>{voice.label}</option>
              ))}
            </select>
          </label>
          <p className="microcopy">Free includes Bella only. Paid plans unlock the customer voice library. Heart and Michael are also included with lifetime full access.</p>
        </>}
        {section === "publishing-schedule" && <>
          <label className="automation-toggle"><span><strong>Enable scheduled episode generation</strong><small>{isPaid || isAdmin ? "Leave this off until your Spreaker, AI and RSS feed connections are ready." : "Automatic schedules are available on Monthly and Yearly paid plans."}</small></span><input type="checkbox" checked={isPaid || isAdmin ? form.automation_enabled : false} disabled={!isPaid && !isAdmin} onChange={e => update("automation_enabled", e.target.checked)} /></label>
          {!isPaid && !isAdmin && <Link className="btn btn-outline" href="/dashboard/subscription">Upgrade to enable scheduled automation</Link> }
          <label>Publishing mode<select value={form.publishing_mode} onChange={e => update("publishing_mode", e.target.value as "automatic" | "review")}><option value="automatic">Automatic publishing</option><option value="review">Review before publishing</option></select></label>
          <label>Timezone<input required value={form.timezone} onChange={e => update("timezone", e.target.value)} /></label>
          <label>Episode generation interval
            <select value={form.publishing_interval_hours} onChange={e => update("publishing_interval_hours", Number(e.target.value))}>
              <option value={2}>Every 2 hours</option>
              <option value={4}>Every 4 hours</option>
              <option value={6}>Every 6 hours</option>
              <option value={8}>Every 8 hours</option>
            </select>
          </label>
          <p className="microcopy">The worker checks every five minutes. Paid accounts allow 6 episodes per day and 180 per rolling 30 days; lifetime full-access accounts are unlimited. Free accounts receive one successful lifetime episode.</p>
        </>}
        {error && <Notice error>{error}</Notice>}
        {notice && <Notice>{notice}</Notice>}
        <button className="btn btn-primary" disabled={saving || loading}>{saving ? "Saving…" : "Save settings"}</button>
      </form>
    </section>
  );
}

function EpisodesList() {
  const supabase = useMemo(() => createClient(), []);
  const [episodes, setEpisodes] = useState<Array<{
    id: string;
    title: string;
    status: string;
    created_at: string;
    published_at: string | null;
    spreaker_episode_id: string | null;
  }>>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const [repairingId, setRepairingId] = useState<string | null>(null);
  const [repairQueuedIds, setRepairQueuedIds] = useState<Set<string>>(new Set());
  const [dailyLimit, setDailyLimit] = useState(1);
  const [plan, setPlan] = useState("free");
  const [isPaid, setIsPaid] = useState(false);
  const [canRepairThumbnails, setCanRepairThumbnails] = useState(false);

  useEffect(() => {
    let active = true;
    void supabase.from("workspaces").select("plan,daily_episode_limit,subscription_status,subscription_expires_at").maybeSingle().then(({ data }) => {
      if (active && data) {
        setPlan(data.plan);
        setDailyLimit(data.daily_episode_limit);
        setCanRepairThumbnails(data.plan === "admin" || data.plan === "lifetime");
        const expiry = data.subscription_expires_at ? Date.parse(data.subscription_expires_at) : 0;
        setIsPaid(
          data.plan === "admin" ||
          data.plan === "lifetime" ||
          (["pro", "business"].includes(data.plan) && data.subscription_status === "active" && expiry > Date.now())
        );
      }
    });
    void supabase.from("episodes").select("id,title,status,created_at,published_at,spreaker_episode_id").order("created_at", { ascending: false }).limit(50)
      .then(({ data, error }) => {
        if (!active) return;
        if (error) setError("Episode records are not ready. Apply migration 0002 in Supabase and refresh.");
        else setEpisodes(data ?? []);
        setLoading(false);
      });
    return () => { active = false; };
  }, [supabase]);

  async function publishNow(episodeId: string) {
    setPublishingId(episodeId);
    setError("");
    setNotice("");
    const { data: { user }, error: authError } = await supabase.auth.getUser();
    if (authError || !user) {
      setError("Please sign in again.");
      setPublishingId(null);
      return;
    }
    const { error: queueError } = await supabase.from("publishing_jobs").insert({
      owner_id: user.id,
      job_type: "publish_episode",
      status: "queued",
      scheduled_at: new Date().toISOString(),
      payload: { episode_id: episodeId },
    });
    if (queueError) {
      setError("Could not queue this episode for publishing. Make sure Supabase migration 0003 is applied.");
      setPublishingId(null);
      return;
    }
    await supabase.from("episodes").update({ status: "queued", updated_at: new Date().toISOString() }).eq("id", episodeId);
    setEpisodes(current => current.map(item => item.id === episodeId ? { ...item, status: "queued" } : item));
    setNotice("Episode queued. The podcast worker will publish it to Spreaker.");
    setPublishingId(null);
  }

  async function repairThumbnail(episodeId: string) {
    setRepairingId(episodeId);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/episodes/repair-thumbnail", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ episode_id: episodeId }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        setError(typeof result.error === "string" ? result.error : "Could not queue this thumbnail repair.");
        return;
      }
      setRepairQueuedIds(current => new Set(current).add(episodeId));
      setNotice(typeof result.message === "string"
        ? result.message
        : "Thumbnail repair queued. Only the image on the existing Spreaker episode will be replaced.");
    } catch {
      setError("Could not contact Podcasti to queue the thumbnail repair. Refresh and try again.");
    } finally {
      setRepairingId(null);
    }
  }

  const planLabel = plan === "lifetime"
    ? "Lifetime full access: unlimited episodes"
    : plan === "admin"
      ? "Platform Admin: unlimited episodes"
      : isPaid
        ? `Paid plan: ${dailyLimit} per day`
        : `Free plan: ${dailyLimit} per day`;

  return <section className="dash-main">
    <div className="dash-top"><div><p className="section-kicker">WORKSPACE</p><h1>Episodes</h1><p>Generated and published episodes for this account.</p></div><span className="pill">{planLabel}</span></div>
    <div className="panel">
      {error && <Notice error>{error}</Notice>}
      {notice && <Notice>{notice}</Notice>}
      {canRepairThumbnails && <p className="microcopy">Quick repair replaces a bad thumbnail on an existing Spreaker episode. It does not regenerate the script or audio, create another episode, or change its publication status.</p>}
      {loading ? <p>Loading episodes…</p> : episodes.length === 0 ? <><h2>No episodes yet</h2><p>Episode generation is not connected to the website worker yet. When the worker is connected, your drafts and published episodes will appear here.</p></> :
        <div className="table-scroll"><table className="data-table"><thead><tr><th>Episode</th><th>Status</th><th>Created</th><th>Published</th><th>Actions</th></tr></thead><tbody>{episodes.map(e => {
          const actions = (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              {e.status === "draft" && <button className="btn btn-primary btn-small" disabled={publishingId !== null} onClick={() => void publishNow(e.id)}>{publishingId === e.id ? "Queuing…" : "Publish now"}</button>}
              {e.status === "queued" && "Waiting for worker"}
              {canRepairThumbnails && e.spreaker_episode_id && <button className="btn btn-outline btn-small" disabled={repairingId !== null || repairQueuedIds.has(e.id)} onClick={() => void repairThumbnail(e.id)}>{repairingId === e.id ? "Repairing…" : repairQueuedIds.has(e.id) ? "Repair queued" : "Quick repair thumbnail"}</button>}
              {!e.spreaker_episode_id && !(e.status === "draft" || e.status === "queued") && "—"}
            </div>
          );
          return <tr key={e.id}><td>{e.title}</td><td><span className="pill">{e.status}</span></td><td>{new Date(e.created_at).toLocaleString()}</td><td>{e.published_at ? new Date(e.published_at).toLocaleString() : "—"}</td><td>{actions}</td></tr>;
        })}</tbody></table></div>}
    </div>
  </section>;
}

function SubscriptionPanel() {
  const supabase = useMemo(() => createClient(), []);
  const [plan, setPlan] = useState("free");
  const [limit, setLimit] = useState(1);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let active = true;
    void supabase.from("workspaces").select("plan,daily_episode_limit").maybeSingle().then(({ data }) => {
      if (!active) return;
      if (data) { setPlan(data.plan); setLimit(data.daily_episode_limit); }
      setLoading(false);
    });
    return () => { active = false; };
  }, [supabase]);
  return <section className="dash-main">
    <div className="dash-top"><div><p className="section-kicker">ACCOUNT</p><h1>Subscription</h1><p>Your current account plan and usage allowance.</p></div><span className="status">Current plan</span></div>
    <div className="panel subscription-panel"><h2>{plan.charAt(0).toUpperCase() + plan.slice(1)} plan</h2><p><strong>{loading ? "…" : limit}</strong> episode{limit === 1 ? "" : "s"} per day</p><p>Monthly subscriptions and payment processing have not yet been connected. No charges will be made from this page.</p><span className="pill">Billing not enabled</span></div>
  </section>;
}

function WorkspaceProfile() {
  const supabase = useMemo(() => createClient(), []);
  const [name, setName] = useState("My Podcast Workspace");
  const [timezone, setTimezone] = useState("Africa/Nairobi");
  const [podcastName, setPodcastName] = useState("");
  const [podcastDescription, setPodcastDescription] = useState("");
  const [category, setCategory] = useState("General");
  const [coverageRegion, setCoverageRegion] = useState("global");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    async function load() {
      const [{ data: workspace, error: workspaceError }, { data: podcastSettings, error: settingsError }] = await Promise.all([
        supabase.from("workspaces").select("name,timezone").maybeSingle(),
        supabase.from("workspace_settings").select("podcast_name,podcast_description,category,news_coverage_region").maybeSingle(),
      ]);
      if (!active) return;
      if (workspaceError) setError(workspaceError.message);
      if (settingsError) setError(settingsError.message);
      if (workspace) {
        setName(workspace.name || "My Podcast Workspace");
        setTimezone(workspace.timezone || "Africa/Nairobi");
      }
      if (podcastSettings) {
        setPodcastName(typeof podcastSettings.podcast_name === "string" && podcastSettings.podcast_name.trim()
          ? podcastSettings.podcast_name : "");
        setPodcastDescription(typeof podcastSettings.podcast_description === "string"
          ? podcastSettings.podcast_description : "");
        setCategory(typeof podcastSettings.category === "string" && podcastSettings.category.trim()
          ? podcastSettings.category : "General");
        setCoverageRegion(typeof podcastSettings.news_coverage_region === "string" && podcastSettings.news_coverage_region.trim()
          ? podcastSettings.news_coverage_region : "global");
      }
      setLoading(false);
    }
    void load();
    return () => { active = false; };
  }, [supabase]);

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setNotice("");
    const { data: { user }, error: authError } = await supabase.auth.getUser();
    if (authError || !user) {
      setError("Please sign in again.");
      setSaving(false);
      return;
    }

    const [{ error: workspaceError }, { error: settingsError }] = await Promise.all([
      supabase.from("workspaces")
        .update({ name: name.trim(), timezone: timezone.trim(), updated_at: new Date().toISOString() })
        .eq("owner_id", user.id),
      supabase.from("workspace_settings").upsert(
        {
          owner_id: user.id,
          podcast_name: podcastName.trim(),
          podcast_description: podcastDescription.trim(),
          category: category.trim() || "General",
          news_coverage_region: coverageRegion,
          updated_at: new Date().toISOString(),
        },
        { onConflict: "owner_id" },
      ),
    ]);

    const errors = [
      workspaceError ? `Workspace details: ${workspaceError.message}` : "",
      settingsError ? `Podcast identity: ${settingsError.message}` : "",
    ].filter(Boolean);
    if (errors.length) setError(errors.join(" "));
    else setNotice("Workspace and podcast identity saved.");
    setSaving(false);
  }

  return <section className="dash-main">
    <div className="dash-top"><div><p className="section-kicker">ACCOUNT</p><h1>Workspace Settings</h1><p>Set your workspace details, podcast identity and the geographic region covered by your episodes.</p></div></div>
    <form className="panel section-form" onSubmit={save}>
      <label>Workspace name<input required maxLength={120} value={name} onChange={e => setName(e.target.value)} /></label>
      <label>Podcast name<input required maxLength={120} placeholder="Filled from your verified Spreaker show when selected" value={podcastName} onChange={e => setPodcastName(e.target.value)} /></label>
      <label>Podcast category<input required maxLength={80} placeholder="General, Sports, History, Finance…" value={category} onChange={e => setCategory(e.target.value)} /></label>
      <label>News coverage region
        <select value={coverageRegion} onChange={e => setCoverageRegion(e.target.value)}>
          <option value="global">Global — no geographic restriction</option>
          <option value="US">United States</option>
          <option value="KE">Kenya</option>
          <option value="GB">United Kingdom</option>
          <option value="CA">Canada</option>
          <option value="AU">Australia</option>
          <option value="IN">India</option>
          <option value="ZA">South Africa</option>
          <option value="NG">Nigeria</option>
          <option value="GH">Ghana</option>
          <option value="NZ">New Zealand</option>
          <option value="IE">Ireland</option>
        </select>
      </label>
      <p className="microcopy">Podcast country and timezone are separate from editorial coverage. The worker checks story headlines and summaries against this region before selecting a story; ambiguous or clearly out-of-region stories are skipped.</p>
      <label>Podcast description<textarea maxLength={1000} rows={4} value={podcastDescription} onChange={e => setPodcastDescription(e.target.value)} /></label>
      <p className="microcopy">When you verify and save a Spreaker show in API Connections, its exact show title is saved here and used at the start of episode descriptions. You can still enter a different display name here. Category defaults to General.</p>
      <label>Timezone<input required value={timezone} onChange={e => setTimezone(e.target.value)} /></label>
      {error && <Notice error>{error}</Notice>}{notice && <Notice>{notice}</Notice>}
      <button className="btn btn-primary" disabled={loading || saving}>{saving ? "Saving…" : "Save workspace"}</button>
    </form>
  </section>;
}

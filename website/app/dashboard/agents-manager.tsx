"use client";

import { useEffect, useState } from "react";

type Frequency = "manual" | "daily" | "weekly";
type SpreakerAccessMode = "read_only" | "approval_required";
type SpreakerAgentConfig = {
  access_mode: SpreakerAccessMode;
  allow_show_metadata_edits: boolean;
  allow_episode_metadata_edits: boolean;
  allow_draft_creation: boolean;
};
type AgentKey =
  | "growth_analyst"
  | "trend_scout"
  | "fact_checker"
  | "social_promoter"
  | "directory_manager"
  | "operations_monitor"
  | "spreaker_account_manager";

type AgentSetting = {
  agent_key: AgentKey;
  enabled: boolean;
  run_frequency: Frequency;
  config?: SpreakerAgentConfig | Record<string, never>;
  updated_at?: string | null;
};

const DEFAULT_SPREAKER_CONFIG: SpreakerAgentConfig = {
  access_mode: "approval_required",
  allow_show_metadata_edits: true,
  allow_episode_metadata_edits: true,
  allow_draft_creation: false,
};

const CATALOG: Array<{
  agent_key: AgentKey;
  icon: string;
  name: string;
  description: string;
  inputs: string;
  outcome: string;
}> = [
  {
    agent_key: "growth_analyst",
    icon: "↗",
    name: "Audience Growth Analyst",
    description: "Studies episode performance and identifies what is attracting listeners.",
    inputs: "Spreaker statistics through deterministic, non-AI reporting only until written AI-use permission is recorded",
    outcome: "Weekly metrics report; AI insights remain blocked pending Spreaker permission",
  },
  {
    agent_key: "trend_scout",
    icon: "⌕",
    name: "Daily Trend Scout",
    description: "Finds promising subjects based on the account's podcast category and configured feeds.",
    inputs: "This account's RSS feeds and podcast category",
    outcome: "Ranked topic opportunities for upcoming episodes",
  },
  {
    agent_key: "fact_checker",
    icon: "✓",
    name: "Research and Fact Checker",
    description: "Checks factual claims, highlights conflicting evidence and flags unsupported statements.",
    inputs: "Research and script content for this account",
    outcome: "Fact-check notes and items requiring editorial review",
  },
  {
    agent_key: "social_promoter",
    icon: "◎",
    name: "Social Media Promoter",
    description: "Prepares platform-specific posts, captions and short-form clip ideas from completed episodes.",
    inputs: "This account's approved episode content",
    outcome: "Draft social posts and promotional copy",
  },
  {
    agent_key: "directory_manager",
    icon: "▤",
    name: "Podcast Directory Manager",
    description: "Checks RSS readiness and tracks show submissions and listing links across podcast directories.",
    inputs: "This account's RSS feed and show metadata",
    outcome: "Directory checklist, listing status and submission links",
  },
  {
    agent_key: "operations_monitor",
    icon: "◷",
    name: "Podcast Operations Monitor",
    description: "Looks for stalled generation jobs, failed uploads, missing artwork and feed problems.",
    inputs: "This account's Podcasti jobs, episodes and RSS configuration",
    outcome: "Operational alerts and recommended recovery steps",
  },
  {
    agent_key: "spreaker_account_manager",
    icon: "◉",
    name: "Spreaker Account Manager",
    description: "Prepares safe, account-scoped Spreaker checks and owner-approved actions through the documented API; AI processing of Spreaker data stays blocked pending written permission.",
    inputs: "This account's encrypted Spreaker OAuth connection and verified Show ID",
    outcome: "Account health checks, metadata proposals and approved draft creation",
  },
];

function defaultSettings(): AgentSetting[] {
  return CATALOG.map((agent) => ({
    agent_key: agent.agent_key,
    enabled: false,
    run_frequency: agent.agent_key === "trend_scout" ? "daily" : "weekly",
    ...(agent.agent_key === "spreaker_account_manager"
      ? { config: { ...DEFAULT_SPREAKER_CONFIG } }
      : {}),
  }));
}

export default function AgentsManager() {
  const [agents, setAgents] = useState<AgentSetting[]>(defaultSettings);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [executionReady, setExecutionReady] = useState(false);
  const [hasChanges, setHasChanges] = useState(false);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const response = await fetch("/api/agents", { cache: "no-store" });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Could not load agent preferences.");
        if (!active) return;
        setAgents(data.agents as AgentSetting[]);
        setExecutionReady(data.execution_ready === true);
      } catch (cause) {
        if (active) setError(cause instanceof Error ? cause.message : "Could not load agent preferences.");
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, []);

  function updateAgent(agentKey: AgentKey, patch: Partial<AgentSetting>) {
    setAgents((current) => current.map((agent) =>
      agent.agent_key === agentKey ? { ...agent, ...patch } : agent
    ));
    setHasChanges(true);
    setNotice("");
  }

  function updateSpreakerConfig(patch: Partial<SpreakerAgentConfig>) {
    const current = agents.find((agent) => agent.agent_key === "spreaker_account_manager");
    const config = current?.config && "access_mode" in current.config
      ? current.config as SpreakerAgentConfig
      : DEFAULT_SPREAKER_CONFIG;
    const next = { ...config, ...patch };
    if (next.access_mode === "read_only") {
      next.allow_show_metadata_edits = false;
      next.allow_episode_metadata_edits = false;
      next.allow_draft_creation = false;
    }
    updateAgent("spreaker_account_manager", { config: next });
  }

  async function save() {
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const response = await fetch("/api/agents", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ agents }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not save agent preferences.");
      setHasChanges(false);
      setNotice(data.message || "Your agent preferences have been saved.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save agent preferences.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="dash-main">
      <div className="dash-top">
        <div>
          <p className="section-kicker">ADMIN ACCESS · ACCOUNT AGENTS</p>
          <h1>Podcast Agents</h1>
          <p>Configure a dedicated set of growth and operations agents for this Podcasti account.</p>
        </div>
        <span className="pill">Admin access</span>
      </div>

      <div className="agent-scope-panel">
        <div className="agent-scope-icon">◈</div>
        <div>
          <strong>Private to this account</strong>
          <p>Agents are configured against this signed-in workspace. Their future runs will use only this account's RSS feeds, episodes, Spreaker connection and connected services. No other customer's settings or analytics are shared.</p>
        </div>
      </div>

      <div className="agent-rollout-note">
        <strong>{executionReady ? "Agent runtime connected" : "Agent configuration stage"}</strong>
        <p>{executionReady
          ? "Agent preferences are saved. Scheduled and manual agent execution is available."
          : "This release saves account-specific agent preferences and access controls. The background agent runner is not connected yet, so enabling an agent here does not start research, manage Spreaker, submit directories or publish social posts. Those actions will be wired to a separate workflow before agents are run."}</p>
      </div>

      <div className="agent-spreaker-ai-warning" role="note">
        <strong>Spreaker AI-data permission is not confirmed</strong>
        <p>Spreaker&apos;s published Terms include restrictions on using Spreaker data in connection with AI technologies. Until Spreaker gives written permission for the specific use, no agent may send Spreaker statistics, show or episode metadata, listener information or audio to Gemini, Groq, or another AI provider. Growth reports using Spreaker data must remain deterministic and non-AI. Do not enable AI-assisted Spreaker analysis or content changes yet.</p>
      </div>

      <div className="agent-catalog">
        {CATALOG.map((definition) => {
          const setting = agents.find((agent) => agent.agent_key === definition.agent_key) ?? {
            agent_key: definition.agent_key,
            enabled: false,
            run_frequency: "weekly" as Frequency,
            ...(definition.agent_key === "spreaker_account_manager"
              ? { config: { ...DEFAULT_SPREAKER_CONFIG } }
              : {}),
          };
          const spreakerConfig = setting.agent_key === "spreaker_account_manager" &&
            setting.config && "access_mode" in setting.config
            ? setting.config as SpreakerAgentConfig
            : DEFAULT_SPREAKER_CONFIG;
          return (
            <article className="agent-card" key={definition.agent_key}>
              <div className="agent-card-head">
                <span className="agent-icon" aria-hidden="true">{definition.icon}</span>
                <label className="agent-toggle">
                  <input
                    type="checkbox"
                    checked={setting.enabled}
                    disabled={loading || saving}
                    onChange={(event) => updateAgent(definition.agent_key, { enabled: event.target.checked })}
                  />
                  <span>{setting.enabled ? "Enabled" : "Off"}</span>
                </label>
              </div>
              <h2>{definition.name}</h2>
              <p>{definition.description}</p>
              <div className="agent-detail">
                <small>DATA USED</small>
                <span>{definition.inputs}</span>
              </div>
              <div className="agent-detail">
                <small>OUTPUT</small>
                <span>{definition.outcome}</span>
              </div>
              {definition.agent_key === "spreaker_account_manager" && (
                <div className="agent-spreaker-policy">
                  <strong>Spreaker permissions</strong>
                  <label className="agent-frequency">
                    Access mode
                    <select
                      value={spreakerConfig.access_mode}
                      disabled={loading || saving}
                      onChange={(event) => updateSpreakerConfig({ access_mode: event.target.value as SpreakerAccessMode })}
                    >
                      <option value="read_only">Read-only checks</option>
                      <option value="approval_required">Prepare changes for my approval</option>
                    </select>
                  </label>
                  <label className="agent-permission-toggle">
                    <input
                      type="checkbox"
                      checked={spreakerConfig.allow_show_metadata_edits}
                      disabled={loading || saving || spreakerConfig.access_mode === "read_only"}
                      onChange={(event) => updateSpreakerConfig({ allow_show_metadata_edits: event.target.checked })}
                    />
                    <span>Propose show metadata changes (title, description, category and artwork)</span>
                  </label>
                  <label className="agent-permission-toggle">
                    <input
                      type="checkbox"
                      checked={spreakerConfig.allow_episode_metadata_edits}
                      disabled={loading || saving || spreakerConfig.access_mode === "read_only"}
                      onChange={(event) => updateSpreakerConfig({ allow_episode_metadata_edits: event.target.checked })}
                    />
                    <span>Propose episode metadata changes (title, description, tags and visibility)</span>
                  </label>
                  <label className="agent-permission-toggle">
                    <input
                      type="checkbox"
                      checked={spreakerConfig.allow_draft_creation}
                      disabled={loading || saving || spreakerConfig.access_mode === "read_only"}
                      onChange={(event) => updateSpreakerConfig({ allow_draft_creation: event.target.checked })}
                    />
                    <span>Allow creation of Spreaker drafts after my approval</span>
                  </label>
                  <p className="agent-policy-footnote">
                    Every write requires your approval. Agents cannot delete shows or episodes, change account ownership, generate artificial plays or downloads, or automate Spreaker's website. Directory distribution is prepared for you where Spreaker requires action in its own portal.
                  </p>
                  <p className="agent-policy-footnote">
                    For Spreaker Ad Exchange shows, the agent must block ad insertion that exceeds Spreaker's stated 25% ad-duration limit and must never use paid-to-download or artificial traffic.
                  </p>
                </div>
              )}

              <label className="agent-frequency">
                Run preference
                <select
                  value={setting.run_frequency}
                  disabled={loading || saving || !setting.enabled}
                  onChange={(event) => updateAgent(definition.agent_key, { run_frequency: event.target.value as Frequency })}
                >
                  <option value="manual">Manual only</option>
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                </select>
              </label>
            </article>
          );
        })}
      </div>

      {error && <p className="auth-error" role="alert">{error}</p>}
      {notice && <p className="auth-notice" role="status">{notice}</p>}
      <div className="agent-save-bar">
        <p className="microcopy">{loading ? "Loading account preferences…" : hasChanges ? "You have unsaved changes." : "Changes are saved separately for this account."}</p>
        <button className="btn btn-primary" onClick={() => void save()} disabled={loading || saving || !hasChanges}>
          {saving ? "Saving…" : "Save agent settings"}
        </button>
      </div>
    </section>
  );
}

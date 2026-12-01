"use client";

import { useEffect, useState } from "react";

type Frequency = "manual" | "per_episode";
type AgentKey =
  | "topic_researcher"
  | "evidence_checker"
  | "originality_reviewer"
  | "script_editor"
  | "metadata_editor"
  | "thumbnail_reviewer"
  | "final_quality_gate";

type AgentSetting = {
  agent_key: AgentKey;
  enabled: boolean;
  run_frequency: Frequency;
  updated_at?: string | null;
};

const CATALOG: Array<{
  agent_key: AgentKey;
  icon: string;
  name: string;
  stage: string;
  description: string;
  inputs: string;
  outcome: string;
}> = [
  {
    agent_key: "topic_researcher",
    icon: "⌕",
    name: "Topic Researcher",
    stage: "Before script generation",
    description: "Builds a source-grounded brief from the selected item in this account's configured feeds. Separates supported details from unknowns and records questions the script must not present as facts.",
    inputs: "Selected feed item, date, summary and podcast category",
    outcome: "Evidence brief, supported points, unknowns and research questions",
  },
  {
    agent_key: "evidence_checker",
    icon: "✓",
    name: "Evidence and Accuracy Checker",
    stage: "Research and script review",
    description: "Checks factual claims, figures, names, dates and attributions. Flags unsupported claims, contradictions, missing context and misleading conclusions.",
    inputs: "Research brief, source links and episode script draft",
    outcome: "Claim-by-claim evidence notes and specific corrections",
  },
  {
    agent_key: "originality_reviewer",
    icon: "◇",
    name: "Originality and Copyright-Risk Reviewer",
    stage: "Before narration",
    description: "Flags copied or unusually similar wording, overlong quotations, close imitation, unclear image/audio rights and other potential infringement risks.",
    inputs: "Research materials, draft script and proposed creative assets",
    outcome: "Originality report, risk flags and safer alternatives",
  },
  {
    agent_key: "script_editor",
    icon: "✎",
    name: "Script Editor",
    stage: "Before text-to-speech",
    description: "Edits structure, clarity, pacing, transitions, repetition and spoken flow. Preserves approved material and repairs only the passages that need correction.",
    inputs: "Validated research brief and working script",
    outcome: "Polished, narration-ready script with change notes",
  },
  {
    agent_key: "metadata_editor",
    icon: "T",
    name: "Title and Metadata Editor",
    stage: "Episode packaging",
    description: "Reviews titles, descriptions, keywords and category for accuracy, discoverability and consistency with the actual episode. Rejects clickbait and unsupported promises.",
    inputs: "Approved script, podcast identity and episode facts",
    outcome: "Accurate title, description and metadata package",
  },
  {
    agent_key: "thumbnail_reviewer",
    icon: "▧",
    name: "Thumbnail and Artwork Reviewer",
    stage: "Episode packaging",
    description: "Proofreads the title before rendering, scans generated artwork for misspellings or stray lettering, checks that the full title is preserved, and repairs rejected images.",
    inputs: "Episode narration, episode metadata title and generated thumbnail artwork",
    outcome: "Proofread title, OCR-reviewed artwork and a repaired text-free cover if generated images keep failing review",
  },
  {
    agent_key: "final_quality_gate",
    icon: "◉",
    name: "Final Episode Quality Gate",
    stage: "Before audio and publishing",
    description: "Checks the complete script, title, description and thumbnail together. Blocks unresolved factual, originality, misleading-content, narration or packaging issues.",
    inputs: "Final script, research evidence, metadata and thumbnail",
    outcome: "Pass/fail decision, issue list and exact repair instructions",
  },
];

function defaultSettings(): AgentSetting[] {
  return CATALOG.map((agent) => ({
    agent_key: agent.agent_key,
    enabled: agent.agent_key === "thumbnail_reviewer",
    run_frequency: "per_episode",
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
      setNotice(data.message || "Your editorial agent preferences have been saved.");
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
          <p className="section-kicker">ADMIN ACCESS · EDITORIAL AGENTS</p>
          <h1>Podcast Editorial Team</h1>
          <p>Research, edit and quality-check every episode before it reaches narration and publishing.</p>
        </div>
        <span className="pill">Admin access</span>
      </div>

      <div className="agent-scope-panel">
        <div className="agent-scope-icon">✎</div>
        <div>
          <strong>Works only on Podcasti creation assets</strong>
          <p>These agents use this account&apos;s configured research feeds, research notes, in-progress scripts, episode titles, descriptions and generated artwork. They do not access hosting-platform credentials, account records, episode listings, audience analytics or publishing controls. They cannot upload, schedule or publish episodes.</p>
        </div>
      </div>

      <div className="agent-rollout-note">
        <strong>{executionReady ? "Editorial runner connected" : "Configuration stage"}</strong>
        <p>{executionReady
          ? "Enabled agents run at their configured pipeline stages. Reviewer rejections trigger targeted repairs and another review; unresolved provider outages return the job to the worker queue."
          : "The Thumbnail Reviewer is integrated into cover generation: it proofreads title text, scans generated backgrounds for visible writing, and regenerates rejected images before using a safe text-free fallback. The remaining editorial roles still need their own pipeline integrations; the publishing worker remains separate."}</p>
      </div>

      <div className="agent-pipeline-note">
        <strong>Planned creation sequence</strong>
        <p>Topic research → evidence checks → originality review → script editing → title and metadata → thumbnail review → final quality gate → existing audio and publishing pipeline.</p>
      </div>

      <div className="agent-catalog">
        {CATALOG.map((definition) => {
          const setting = agents.find((agent) => agent.agent_key === definition.agent_key) ?? {
            agent_key: definition.agent_key,
            enabled: definition.agent_key === "thumbnail_reviewer",
            run_frequency: "per_episode" as Frequency,
          };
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
              <p className="agent-stage">{definition.stage}</p>
              <p>{definition.description}</p>
              <div className="agent-detail">
                <small>INPUTS</small>
                <span>{definition.inputs}</span>
              </div>
              <div className="agent-detail">
                <small>OUTPUT</small>
                <span>{definition.outcome}</span>
              </div>
              <label className="agent-frequency">
                Run preference
                <select
                  value={setting.run_frequency}
                  disabled={loading || saving || !setting.enabled}
                  onChange={(event) => updateAgent(definition.agent_key, { run_frequency: event.target.value as Frequency })}
                >
                  <option value="per_episode">Every episode</option>
                  <option value="manual">Manual review only</option>
                </select>
              </label>
            </article>
          );
        })}
      </div>

      {error && <p className="auth-error" role="alert">{error}</p>}
      {notice && <p className="auth-notice" role="status">{notice}</p>}
      <div className="agent-save-bar">
        <p className="microcopy">{loading ? "Loading account preferences…" : hasChanges ? "You have unsaved changes." : "Preferences are saved separately for this account."}</p>
        <button className="btn btn-primary" onClick={() => void save()} disabled={loading || saving || !hasChanges}>
          {saving ? "Saving…" : "Save editorial settings"}
        </button>
      </div>
    </section>
  );
}

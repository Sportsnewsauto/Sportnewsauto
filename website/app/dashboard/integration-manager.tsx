"use client";

import { useEffect, useMemo, useState } from "react";
import { createClient } from "@/lib/supabase/client";

type Provider = "spreaker" | "groq" | "gemini" | "openrouter" | "cloudflare_ai" | "zai" | "nvidia_nim";
type Connection = { provider: Provider; status: string; masked_suffix: string; updated_at: string; has_backup_key?: boolean };
type SpreakerShow = { show_id: string; title: string; site_url: string };

const providerInfo: Record<Provider, { title: string; description: string; placeholder: string; keyUrl?: string; keyLinkLabel?: string }> = {
  spreaker: { title: "Spreaker", description: "Connect your Spreaker account using secure OAuth, then choose the show for this workspace.", placeholder: "Optional legacy access-token fallback" },
  groq: { title: "Groq", description: "API key used for episode script and metadata generation.", placeholder: "Paste your Groq API key", keyUrl: "https://console.groq.com/keys", keyLinkLabel: "Get Groq API key ↗" },
  gemini: { title: "Google Gemini", description: "Primary and optional backup API keys for script and metadata generation. Podcasti rotates to the backup when the primary key reaches quota or is rejected.", placeholder: "Paste your primary Gemini API key", keyUrl: "https://aistudio.google.com/api-keys", keyLinkLabel: "Get Gemini API key ↗" },
  openrouter: { title: "OpenRouter · Free model router", description: "Fallback for scripts, targeted repairs and metadata. Uses OpenRouter’s openrouter/free router to select from currently available zero-cost models that support text chat. Free-provider quotas and availability vary; some endpoints may log prompts for safety and service improvement, so do not send confidential or personal information.", placeholder: "Paste your OpenRouter API key (sk-or-…)", keyUrl: "https://openrouter.ai/settings/keys", keyLinkLabel: "Get OpenRouter API key ↗" },
  cloudflare_ai: { title: "Cloudflare Workers AI · Gemma 4 backup", description: "Fourth fallback using Cloudflare-hosted Gemma 4 26B A4B. Workers Free includes 10,000 Neurons per day, shared across this Cloudflare account. On Workers Free, requests stop when the daily allocation is exhausted; on Workers Paid, usage above the included allocation is metered. Use an account-scoped API token with Workers AI Read and Edit permissions.", placeholder: "Paste your Cloudflare API token", keyUrl: "https://developers.cloudflare.com/workers-ai/get-started/rest-api/", keyLinkLabel: "Get Cloudflare API token & Account ID ↗" },
  zai: { title: "Z.AI · Free GLM-4.7-Flash backup", description: "Fallback for scripts, repairs and metadata. Use a standard Z.AI Model API key from the API key page; GLM Coding Plan keys are managed separately and will not authenticate against this API. Free availability and rate limits depend on your account.", placeholder: "Paste your Z.AI Model API key", keyUrl: "https://z.ai/manage-apikey/apikey-list", keyLinkLabel: "Get Z.AI Model API key ↗" },
  nvidia_nim: { title: "NVIDIA NIM · Free Nemotron endpoint", description: "Optional hosted fallback for script generation, targeted repairs and metadata. NVIDIA currently lists the Nemotron 3.5 Super VL endpoint as a free prototype; availability and trial limits can change. Requires your own NVIDIA API key.", placeholder: "Paste your NVIDIA API key", keyUrl: "https://build.nvidia.com/nvidia/nemotron-3.5-super-vl-120b-a12b/deploy", keyLinkLabel: "Get NVIDIA API key ↗" },
};

export default function IntegrationManager() {
  const supabase = useMemo(() => createClient(), []);
  const [connections, setConnections] = useState<Connection[]>([]);
  const [shows, setShows] = useState<SpreakerShow[]>([]);
  const [selectedShow, setSelectedShow] = useState("");
  const [showBusy, setShowBusy] = useState(false);
  const [secrets, setSecrets] = useState<Record<Provider, string>>({ spreaker: "", groq: "", gemini: "", openrouter: "", cloudflare_ai: "", zai: "", nvidia_nim: "" });
  const [geminiBackupSecret, setGeminiBackupSecret] = useState("");
  const [cloudflareAccountId, setCloudflareAccountId] = useState("");
  const [spreakerClientId, setSpreakerClientId] = useState("");
  const [spreakerClientSecret, setSpreakerClientSecret] = useState("");
  const [spreakerAccessToken, setSpreakerAccessToken] = useState("");
  const [busy, setBusy] = useState<Provider | "loading" | null>("loading");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  async function load() {
    setBusy("loading"); setError("");
    try {
      const response = await fetch("/api/integrations", { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not load integrations.");
      const loadedConnections = data.connections ?? [];
      setConnections(loadedConnections);
      const spreaker = loadedConnections.find((item: Connection) => item.provider === "spreaker");
      if (spreaker?.status === "connected") {
        const showResponse = await fetch("/api/integrations?resource=spreaker-shows", { cache: "no-store" });
        const showData = await showResponse.json();
        if (!showResponse.ok) throw new Error(showData.error || "Could not retrieve your editable Spreaker shows.");
        setShows(showData.shows ?? []);
        const { data: settings } = await supabase.from("workspace_settings").select("spreaker_show_id").maybeSingle();
        setSelectedShow(settings?.spreaker_show_id ?? "");
      } else {
        setShows([]);
        setSelectedShow("");
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load integrations.");
    } finally { setBusy(null); }
  }
  useEffect(() => {
    void load();
    const result = new URLSearchParams(window.location.search).get("spreaker");
    const messages: Record<string, string> = {
      connected: "Spreaker account connected successfully. Choose your show below.",
      "app-not-configured": "Enter your own Spreaker Client ID and Client Secret below, then save them before connecting.",
      "app-credentials-missing": "Save your own Spreaker Client ID and Client Secret before connecting.",
      "please-sign-in": "Please sign in again before connecting Spreaker.",
      "state-check-failed": "Spreaker authorization could not be verified. Please try connecting again.",
      "authorization-cancelled": "Spreaker authorization was cancelled.",
      "missing-oauth-configuration": "Spreaker OAuth application settings are missing.",
      "token-exchange-failed": "Spreaker did not accept the OAuth code. Check the app credentials and callback URL.",
      "account-verification-failed": "The new Spreaker token could not be verified.",
      "credential-save-failed": "Spreaker connected, but the encrypted credentials could not be saved.",
      "connection-status-save-failed": "Spreaker connected, but its status could not be saved.",
      "connection-failed": "Could not complete the Spreaker connection. Please try again.",
    };
    if (result && messages[result]) {
      if (result === "connected") setNotice(messages[result]);
      else setError(messages[result]);
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, []);

  async function save(provider: Provider) {
    setBusy(provider); setError(""); setNotice("");
    try {
      const response = await fetch("/api/integrations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider,
          secret: secrets[provider],
          ...(provider === "cloudflare_ai" ? { accountId: cloudflareAccountId } : {}),
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not save credential.");
      setSecrets(current => ({ ...current, [provider]: "" }));
      if (provider === "cloudflare_ai") setCloudflareAccountId("");
      setNotice(data.message || "Credential saved.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save credential.");
    } finally { setBusy(null); }
  }

  async function saveGeminiBackup() {
    setBusy("gemini"); setError(""); setNotice("");
    try {
      const response = await fetch("/api/integrations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: "gemini",
          action: "add-backup",
          backupSecret: geminiBackupSecret,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not save the Gemini backup key.");
      setGeminiBackupSecret("");
      setNotice(data.message || "Gemini backup key verified and saved.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save the Gemini backup key.");
    } finally { setBusy(null); }
  }

  async function saveSpreakerApp() {
    setBusy("spreaker"); setError(""); setNotice("");
    try {
      const response = await fetch("/api/integrations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "spreaker", action: "save-app", clientId: spreakerClientId, clientSecret: spreakerClientSecret, accessToken: spreakerAccessToken }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not save your Spreaker application credentials.");
      setSpreakerClientId(""); setSpreakerClientSecret(""); setSpreakerAccessToken("");
      setNotice(data.message || "Your Spreaker application credentials were saved securely.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save your Spreaker application credentials.");
    } finally { setBusy(null); }
  }

  async function verify(provider: Provider) {
    setBusy(provider); setError(""); setNotice("");
    try {
      const response = await fetch("/api/integrations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider, action: "verify" }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Provider verification failed.");
      setNotice(data.message || "Provider connection verified.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Provider verification failed.");
      await load();
    } finally { setBusy(null); }
  }

  async function remove(provider: Provider) {
    if (!window.confirm(`Remove the saved ${providerInfo[provider].title} credential?`)) return;
    setBusy(provider); setError(""); setNotice("");
    try {
      const response = await fetch(`/api/integrations?provider=${provider}`, { method: "DELETE" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not remove credential.");
      setNotice(`${providerInfo[provider].title} credential removed.`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not remove credential.");
    } finally { setBusy(null); }
  }

  function connectionFor(provider: Provider) { return connections.find(item => item.provider === provider); }

  async function saveShowSelection() {
    setShowBusy(true); setError(""); setNotice("");
    try {
      const response = await fetch("/api/integrations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "spreaker", action: "save-show", showId: selectedShow.trim() }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Could not verify or save this Spreaker Show ID.");
      setNotice(data.message || "Your Spreaker Show ID has been verified and saved.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not verify or save this Spreaker Show ID.");
    } finally { setShowBusy(false); }
  }


  return <section className="panel integration-list">
    <div className="integration-security"><strong>Encrypted credential storage</strong><p>Credentials are encrypted on the server with AES-256-GCM. The secret value is never returned to the browser. Saved credentials can be tested against each provider; the secret itself is never returned to the browser.</p></div>
    <div className="spreaker-setup-card">
      <div className="integration-heading spreaker-setup-heading">
        <div>
          <p className="section-kicker">PODCAST PUBLISHING</p>
          <h2>Your Spreaker Developer App</h2>
          <p>Connect your own Spreaker account so Podcasti can publish episodes to your show.</p>
        </div>
        <span className={connectionFor("spreaker")?.status === "connected" ? "status" : connectionFor("spreaker") ? "pill" : "status-muted"}>
          {connectionFor("spreaker")?.status === "connected"
            ? "Account connected"
            : connectionFor("spreaker")
              ? "App details saved"
              : "Not connected"}
        </span>
      </div>

      <div className="spreaker-setup-guide">
        <div className="spreaker-setup-step">
          <span className="spreaker-step-number">01</span>
          <div>
            <strong>Enable Spreaker Developer Tools</strong>
            <p>Sign in to Spreaker, then enable the Developers section on your account.</p>
            <a href="https://www.spreaker.com/account/developer/enable" target="_blank" rel="noopener noreferrer">
              Enable Developer Tools on Spreaker ↗
            </a>
          </div>
        </div>
      </div>

      <div className="spreaker-credentials-grid">
        <label>Spreaker Client ID
          <input type="text" autoComplete="off" value={spreakerClientId} onChange={e => setSpreakerClientId(e.target.value)} placeholder="Enter your Spreaker Client ID" />
        </label>
        <label>Spreaker Client Secret
          <input type="password" autoComplete="new-password" value={spreakerClientSecret} onChange={e => setSpreakerClientSecret(e.target.value)} placeholder="Enter your Spreaker Client Secret" />
        </label>
        <label className="spreaker-token-field">Spreaker Access Token
          <input type="password" autoComplete="off" value={spreakerAccessToken} onChange={e => setSpreakerAccessToken(e.target.value)} placeholder="Paste your Spreaker Access Token" />
        </label>
      </div>
      <p className="microcopy">These credentials are encrypted and stored for your signed-in Podcasti account only. The secret values are never shown again after saving.</p>
      <div className="integration-actions">
        <button className="btn btn-primary" disabled={busy !== null || !spreakerClientId.trim() || !spreakerClientSecret.trim() || !spreakerAccessToken.trim()} onClick={() => void saveSpreakerApp()}>{busy === "spreaker" ? "Verifying…" : "Verify and save Spreaker credentials"}</button>
        {connectionFor("spreaker") && <button className="btn btn-outline" disabled={busy !== null} onClick={() => void remove("spreaker")}>Remove Spreaker connection</button>}
      </div>
      {connectionFor("spreaker") && <p className="integration-saved">Spreaker setup: <strong>{connectionFor("spreaker")?.status === "connected" ? "Account connected" : "App credentials saved"}</strong>{connectionFor("spreaker")?.status === "connected" && <> · Access token stored securely (•••• {connectionFor("spreaker")?.masked_suffix})</>}</p>}
    </div>
    <div className="integration-card">
      <div className="integration-heading"><div><h2>Local open-weight models · no API key</h2><p>Podcasti can run Qwen three four billion, Qwen three eight billion and Gemma four E4B directly on the worker CPU. It downloads only the model needed, keeps one model in memory at a time, and uses available RAM to choose which models are safe to run. This is a local fallback, not a hosted API connection.</p></div><span className="status">Automatic when runner supports it</span></div>
      <p className="microcopy">The Qwen models use Apache two point zero; this Gemma GGUF conversion is also published under Apache two point zero. Model downloads require internet access, but inference runs locally without sending the prompt to an AI provider.</p>
    </div>
    {(["groq", "gemini", "openrouter", "cloudflare_ai", "zai", "nvidia_nim"] as const).map(provider => {
      const info = providerInfo[provider];
      const saved = connectionFor(provider);
      return <div className="integration-card" key={provider}>
        <div className="integration-heading"><div><h2>{info.title}</h2><p>{info.description}</p><a className="provider-key-link" href={info.keyUrl} target="_blank" rel="noopener noreferrer">{info.keyLinkLabel}</a></div><span className={saved?.status === "connected" ? "status" : saved?.status === "invalid" ? "auth-error" : saved ? "pill" : "status-muted"}>{saved?.status === "connected" ? "Verified" : saved?.status === "invalid" ? "Needs attention" : saved ? "Saved · unverified" : "Not connected"}</span></div>
        {saved && <p className="integration-saved">Saved credential ending in <strong>•••• {saved.masked_suffix}</strong></p>}
        {provider === "cloudflare_ai" && <label>Cloudflare Account ID
          <input type="text" autoComplete="off" value={cloudflareAccountId} onChange={e => setCloudflareAccountId(e.target.value)} placeholder="32-character Cloudflare Account ID" />
        </label>}
        <label>{saved ? "Replace credential" : "Credential"}
          <input type="password" autoComplete="off" value={secrets[provider]} onChange={e => setSecrets(current => ({ ...current, [provider]: e.target.value }))} placeholder={info.placeholder} />
        </label>
        {provider === "gemini" && <>
          <label>{saved?.has_backup_key ? "Replace second Gemini API key" : "Add a second Gemini API key"}
            <input
              type="password"
              autoComplete="new-password"
              value={geminiBackupSecret}
              onChange={e => setGeminiBackupSecret(e.target.value)}
              placeholder="Paste your second Gemini API key"
            />
          </label>
          <div className="integration-actions">
            <button
              className="btn btn-outline"
              disabled={busy !== null || !saved || !geminiBackupSecret.trim()}
              onClick={() => void saveGeminiBackup()}
            >
              {busy === "gemini" ? "Verifying and saving…" : saved?.has_backup_key ? "Replace backup key" : "Add backup key"}
            </button>
            {saved?.has_backup_key && <span className="integration-saved">Second Gemini key is saved securely</span>}
          </div>
          <p className="microcopy">For extra quota capacity, use a backup key from a different Google Cloud project. Multiple keys in the same project share its Gemini quota.</p>
          {!saved && <p className="microcopy">Save and verify the primary Gemini key first.</p>}
        </>}
        <div className="integration-actions">
          <button className="btn btn-primary" disabled={busy !== null || !secrets[provider].trim() || (provider === "cloudflare_ai" && !/^[a-f0-9]{32}$/i.test(cloudflareAccountId.trim()))} onClick={() => void save(provider)}>{busy === provider ? "Saving…" : saved ? "Replace securely" : "Save securely"}</button>
          {saved && <button className="btn btn-outline" disabled={busy !== null} onClick={() => void verify(provider)}>{busy === provider ? "Checking…" : "Verify connection"}</button>}
          {saved && <button className="btn btn-outline" disabled={busy !== null} onClick={() => void remove(provider)}>Remove</button>}
        </div>
      </div>;
    })}
    {connectionFor("spreaker")?.status === "connected" && <div className="integration-card spreaker-show-picker">
      <div><h2>Set your Spreaker show</h2><p>Select a show from the list or enter its Show ID manually. The website checks that your connected Spreaker account can edit that show before saving it.</p></div>
      {shows.length > 0 && <label>Choose from your editable Spreaker shows<select value={shows.some(show => show.show_id === selectedShow) ? selectedShow : ""} onChange={e => setSelectedShow(e.target.value)}>
        <option value="">Choose a show…</option>
        {shows.map(show => <option key={show.show_id} value={show.show_id}>{show.title} (ID {show.show_id})</option>)}
      </select></label>}
      {shows.length === 0 && <p className="microcopy">No editable shows were returned in the list. You can still enter your Show ID below; it will be checked with Spreaker before saving.</p>}
      <label>Or enter your Spreaker Show ID manually
        <input
          type="text"
          inputMode="numeric"
          autoComplete="off"
          value={selectedShow}
          onChange={e => setSelectedShow(e.target.value.replace(/[^0-9]/g, ""))}
          placeholder="Example: 6806102"
        />
      </label>
      <p className="microcopy">Find the Show ID in your Spreaker show page URL or dashboard. We verify that the connected account can edit it before saving.</p>
      <p className="integration-saved">Spreaker Show ID: <strong>{selectedShow || "Not selected"}</strong></p>
      <button className="btn btn-primary" disabled={showBusy || !/^\d{1,20}$/.test(selectedShow.trim())} onClick={() => void saveShowSelection()}>{showBusy ? "Verifying…" : "Verify and save Show ID"}</button>
    </div>}
    {error && <p className="auth-error" role="alert">{error}</p>}
    {notice && <p className="auth-notice" role="status">{notice}</p>}
  </section>;
}

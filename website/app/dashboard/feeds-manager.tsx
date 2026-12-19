"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { createClient } from "@/lib/supabase/client";

type Feed = { id: string; feed_url: string };
type ImportCandidate = { url: string; duplicate: boolean; selected: boolean };

function bytesToBinary(bytes: Uint8Array): string {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  }
  return binary;
}

function decodePdfBytes(binary: string): string {
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index) & 0xff;
  if (bytes.length >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
    return new TextDecoder("utf-16be").decode(bytes.subarray(2));
  }
  return new TextDecoder("windows-1252").decode(bytes);
}

function decodePdfLiteral(raw: string): string {
  let binary = "";
  for (let index = 0; index < raw.length; index += 1) {
    const character = raw[index];
    if (character !== "\\") {
      binary += character;
      continue;
    }
    index += 1;
    if (index >= raw.length) break;
    const escaped = raw[index];
    if (escaped === "n") binary += "\n";
    else if (escaped === "r") binary += "\r";
    else if (escaped === "t") binary += "\t";
    else if (escaped === "b") binary += "\b";
    else if (escaped === "f") binary += "\f";
    else if (escaped === "\n") continue;
    else if (escaped === "\r") {
      if (raw[index + 1] === "\n") index += 1;
    } else if (/[0-7]/.test(escaped)) {
      let octal = escaped;
      for (let count = 0; count < 2 && /[0-7]/.test(raw[index + 1] ?? ""); count += 1) {
        index += 1;
        octal += raw[index];
      }
      binary += String.fromCharCode(parseInt(octal, 8));
    } else binary += escaped;
  }
  return decodePdfBytes(binary);
}

function decodePdfHex(raw: string): string {
  const hex = raw.replace(/\s+/g, "");
  const padded = hex.length % 2 === 0 ? hex : hex + "0";
  let binary = "";
  for (let index = 0; index < padded.length; index += 2) {
    binary += String.fromCharCode(parseInt(padded.slice(index, index + 2), 16));
  }
  return decodePdfBytes(binary);
}

function extractPdfTextStrings(textObject: string): string {
  const strings: string[] = [];
  for (let index = 0; index < textObject.length; index += 1) {
    if (textObject[index] === "(") {
      let depth = 1;
      let raw = "";
      index += 1;
      while (index < textObject.length && depth > 0) {
        const character = textObject[index];
        if (character === "\\") {
          raw += character;
          if (index + 1 < textObject.length) {
            index += 1;
            raw += textObject[index];
          }
        } else if (character === "(") {
          depth += 1;
          raw += character;
        } else if (character === ")") {
          depth -= 1;
          if (depth > 0) raw += character;
        } else raw += character;
        index += 1;
      }
      strings.push(decodePdfLiteral(raw));
    } else if (textObject[index] === "<" && textObject[index + 1] !== "<") {
      const end = textObject.indexOf(">", index + 1);
      if (end >= 0) {
        strings.push(decodePdfHex(textObject.slice(index + 1, end)));
        index = end;
      }
    }
  }
  return strings.join(" ");
}

async function extractPdfText(file: File): Promise<string> {
  const source = bytesToBinary(new Uint8Array(await file.arrayBuffer()));
  if (!source.startsWith("%PDF-")) throw new Error("This file does not appear to be a valid PDF.");
  const streamPattern = /(<<[\s\S]*?>>)\s*stream(?:\r\n|\n|\r)([\s\S]*?)(?:\r\n|\n|\r)endstream/g;
  const extracted: string[] = [];
  let streamMatch: RegExpExecArray | null;
  while ((streamMatch = streamPattern.exec(source)) !== null) {
    const dictionary = streamMatch[1];
    if (/\/Filter\b/.test(dictionary) && !/\/FlateDecode\b/.test(dictionary)) continue;
    let streamBytes = new Uint8Array(streamMatch[2].length);
    for (let index = 0; index < streamMatch[2].length; index += 1) {
      streamBytes[index] = streamMatch[2].charCodeAt(index) & 0xff;
    }
    if (/\/FlateDecode\b/.test(dictionary)) {
      if (typeof DecompressionStream === "undefined") {
        throw new Error("This browser cannot read compressed PDF text. Save the content as a Notepad .txt file and import that instead.");
      }
      try {
        const compressedBlob = new Blob([streamBytes]);
        const decompressed = compressedBlob.stream().pipeThrough(new DecompressionStream("deflate"));
        streamBytes = new Uint8Array(await new Response(decompressed).arrayBuffer());
      } catch {
        continue;
      }
    }
    const streamText = bytesToBinary(streamBytes);
    const textBlocks = streamText.match(/BT[\s\S]*?ET/g) ?? [];
    for (const block of textBlocks) {
      extracted.push(extractPdfTextStrings(block.slice(2, -2)));
    }
  }
  const result = extracted.join(" ").replace(/\s+/g, " ").trim();
  if (!result) {
    throw new Error("No readable text was found in this PDF. It may be scanned or image-only; use a text-based PDF or a Notepad .txt file.");
  }
  return result;
}

function extractHttpsFeedUrls(text: string): { urls: string[]; detected: number } {
  const matches = text.match(/https?:\/\/[^\s<>"']+/gi) ?? [];
  const urls = new Set<string>();
  for (const match of matches) {
    const cleaned = match.replace(/[\])}>,.;:!?]+$/g, "");
    try {
      const parsed = new URL(cleaned);
      if (parsed.protocol !== "https:" || !parsed.hostname || parsed.username || parsed.password) continue;
      urls.add(parsed.toString());
    } catch {
      // Ignore text that only resembles a URL.
    }
  }
  return { urls: Array.from(urls), detected: matches.length };
}

export default function FeedsManager() {
  const supabase = useMemo(() => createClient(), []);
  const [feeds, setFeeds] = useState<Feed[]>([]);
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [limit, setLimit] = useState<number | null>(2);
  const [isPaid, setIsPaid] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [importCandidates, setImportCandidates] = useState<ImportCandidate[]>([]);
  const [importBusy, setImportBusy] = useState(false);
  const [importSaving, setImportSaving] = useState(false);
  const [importMessage, setImportMessage] = useState("");
  const [importError, setImportError] = useState("");
  const [importFileName, setImportFileName] = useState("");

  async function load() {
    const { data: { user }, error: authError } = await supabase.auth.getUser();
    if (authError || !user) {
      setError("Please sign in again.");
      setFeeds([]);
      setLoading(false);
      return;
    }
    const [{ data, error }, { data: workspace }] = await Promise.all([
      supabase.from("news_feeds").select("id,feed_url").eq("owner_id", user.id).order("created_at", { ascending: false }),
      supabase.from("workspaces").select("plan,subscription_status,subscription_expires_at").eq("owner_id", user.id).maybeSingle(),
    ]);
    if (error) setError("Your RSS feeds could not be loaded. Refresh and try again.");
    else setFeeds(data ?? []);
    const hasUnlimitedAccess = workspace?.plan === "admin" || workspace?.plan === "lifetime";
    const expiresAt = workspace?.subscription_expires_at ? Date.parse(workspace.subscription_expires_at) : 0;
    const paid = hasUnlimitedAccess || (
      ["pro", "business"].includes(workspace?.plan ?? "") &&
      workspace?.subscription_status === "active" &&
      expiresAt > Date.now()
    );
    setIsPaid(paid && !hasUnlimitedAccess);
    setLimit(hasUnlimitedAccess ? null : paid ? 20 : 2);
    setLoading(false);
  }

  useEffect(() => { void load(); }, [supabase]);

  async function addFeed(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true); setNotice(""); setError("");
    try {
      if (limit !== null && feeds.length >= limit) {
        throw new Error("Your current plan has reached its RSS feed limit. Upgrade to add more feeds.");
      }
      const parsed = new URL(url.trim());
      if (parsed.protocol !== "https:" || !parsed.hostname || parsed.username || parsed.password) {
        throw new Error("Enter a valid HTTPS RSS feed URL.");
      }
      const { data: { user }, error: authError } = await supabase.auth.getUser();
      if (authError || !user) throw new Error("Please sign in again.");
      const { error: insertError } = await supabase.from("news_feeds").insert({
        owner_id: user.id,
        name: parsed.hostname.replace(/^www\./i, ""),
        feed_url: parsed.toString(),
        sport: "General",
        league: "",
        enabled: true,
      });
      if (insertError?.code === "23505") throw new Error("This RSS feed is already in your workspace.");
      if (insertError) throw new Error(insertError.message.includes("RSS feeds") ? insertError.message : "Could not add this RSS feed.");
      setUrl("");
      setNotice("RSS feed added to your workspace.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not add this RSS feed.");
    } finally {
      setBusy(false);
    }
  }


  async function previewImport(event: React.ChangeEvent<HTMLInputElement>) {
    const input = event.currentTarget;
    const file = input.files?.[0];
    input.value = "";
    if (!file) return;
    setImportBusy(true);
    setImportCandidates([]);
    setImportFileName("");
    setImportMessage("");
    setImportError("");
    try {
      if (file.size > 10 * 1024 * 1024) {
        throw new Error("Choose a file smaller than 10 MB.");
      }
      const lowerName = file.name.toLowerCase();
      let sourceText: string;
      if (lowerName.endsWith(".txt") || lowerName.endsWith(".text") || file.type === "text/plain") {
        sourceText = await file.text();
      } else if (lowerName.endsWith(".pdf") || file.type === "application/pdf") {
        sourceText = await extractPdfText(file);
      } else {
        throw new Error("Choose a Notepad .txt file or a PDF.");
      }
      const extracted = extractHttpsFeedUrls(sourceText);
      if (extracted.urls.length === 0) {
        throw new Error("No valid HTTPS RSS or Atom URLs were found in this file.");
      }
      const existing = new Set(feeds.map(feed => {
        try { return new URL(feed.feed_url).toString(); } catch { return feed.feed_url; }
      }));
      const available = limit === null ? extracted.urls.length : Math.max(0, limit - feeds.length);
      let selectedCount = 0;
      const candidates = extracted.urls.map(url => {
        const duplicate = existing.has(url);
        const selected = !duplicate && selectedCount < available;
        if (selected) selectedCount += 1;
        return { url, duplicate, selected };
      });
      setImportCandidates(candidates);
      setImportFileName(file.name);
      const duplicates = candidates.filter(candidate => candidate.duplicate).length;
      const repeatedOrInvalid = Math.max(0, extracted.detected - extracted.urls.length);
      setImportMessage(
        "Found " + extracted.urls.length + " unique HTTPS URL(s). " +
        duplicates + " already saved; " + repeatedOrInvalid + " repeated or invalid link(s) ignored. Review the list before importing."
      );
      if (available === 0 && candidates.some(candidate => !candidate.duplicate)) {
        setImportError("Your plan has no remaining RSS feed slots. Remove a feed or upgrade before importing more.");
      }
    } catch (cause) {
      setImportError(cause instanceof Error ? cause.message : "Could not read this file.");
    } finally {
      setImportBusy(false);
    }
  }

  function toggleImportCandidate(url: string, checked: boolean) {
    if (checked && limit !== null) {
      const selectedCount = importCandidates.filter(candidate => candidate.selected).length;
      const remaining = Math.max(0, limit - feeds.length);
      if (selectedCount >= remaining) {
        setImportError("Your current plan only has room for " + remaining + " more RSS feed(s).");
        return;
      }
    }
    setImportError("");
    setImportCandidates(current => current.map(candidate =>
      candidate.url === url ? { ...candidate, selected: checked } : candidate
    ));
  }

  async function importSelectedFeeds() {
    const selected = importCandidates.filter(candidate => candidate.selected && !candidate.duplicate);
    if (selected.length === 0) {
      setImportError("Select at least one new RSS feed to import.");
      return;
    }
    if (limit !== null && feeds.length + selected.length > limit) {
      setImportError("Your current plan does not have enough remaining RSS feed slots for this selection.");
      return;
    }
    setImportSaving(true);
    setImportError("");
    setImportMessage("");
    try {
      const { data: { user }, error: authError } = await supabase.auth.getUser();
      if (authError || !user) throw new Error("Please sign in again.");
      const rows = selected.map(candidate => {
        const parsed = new URL(candidate.url);
        return {
          owner_id: user.id,
          name: parsed.hostname.replace(/^www\./i, ""),
          feed_url: parsed.toString(),
          sport: "General",
          league: "",
          enabled: true,
        };
      });
      const { error: insertError } = await supabase.from("news_feeds").insert(rows);
      if (insertError?.code === "23505") {
        throw new Error("One or more feeds have already been saved. Refresh the list and import again.");
      }
      if (insertError) throw new Error(insertError.message.includes("RSS feeds") ? insertError.message : "Could not import these RSS feeds.");
      const importedCount = selected.length;
      setImportCandidates([]);
      setImportFileName("");
      setImportMessage("Successfully imported " + importedCount + " RSS feed(s).");
      await load();
    } catch (cause) {
      setImportError(cause instanceof Error ? cause.message : "Could not import these RSS feeds.");
    } finally {
      setImportSaving(false);
    }
  }

  async function removeFeed(feed: Feed) {
    setBusy(true); setNotice(""); setError("");
    const { data: { user }, error: authError } = await supabase.auth.getUser();
    if (authError || !user) {
      setError("Please sign in again.");
      setBusy(false);
      return;
    }
    const { error: deleteError } = await supabase.from("news_feeds").delete().eq("id", feed.id).eq("owner_id", user.id);
    if (deleteError) setError(deleteError.message);
    else { setNotice("RSS feed removed."); await load(); }
    setBusy(false);
  }

  async function removeAllFeeds() {
    if (feeds.length === 0 || busy) return;
    const confirmed = window.confirm(
      `Remove all ${feeds.length} RSS feeds from this workspace? This cannot be undone.`
    );
    if (!confirmed) return;

    setBusy(true);
    setNotice("");
    setError("");
    try {
      const { data: { user }, error: authError } = await supabase.auth.getUser();
      if (authError || !user) throw new Error("Please sign in again.");
      const { error: deleteError } = await supabase
        .from("news_feeds")
        .delete()
        .eq("owner_id", user.id);
      if (deleteError) throw new Error(deleteError.message || "Could not remove all RSS feeds.");

      const removedCount = feeds.length;
      setImportCandidates([]);
      setImportFileName("");
      setImportMessage("");
      setImportError("");
      setNotice(`Removed all ${removedCount} RSS feeds.`);
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not remove all RSS feeds.");
    } finally {
      setBusy(false);
    }
  }

  const atLimit = limit !== null && feeds.length >= limit;

  return (
    <section className="dash-main">
      <div className="dash-top">
        <div><p className="section-kicker">CONTENT SOURCE</p><h1>RSS Feed</h1><p>Add the RSS feed URLs used to find stories for your podcast.</p></div>
        <span className="pill">{feeds.length} saved{limit === null ? "" : ` / ${limit}`}</span>
      </div>
      <form className="panel section-form" onSubmit={addFeed}>
        <label>RSS feed URL<input required type="url" inputMode="url" value={url} onChange={event => setUrl(event.target.value)} placeholder="https://example.com/rss.xml" /></label>
        <p className="microcopy">{limit === null ? "Full-access workspace: no feed cap." : isPaid ? "Paid plans allow up to 20 RSS feeds." : "Free accounts can save up to 2 RSS feeds. Upgrade to save more."} Enter an HTTPS RSS or Atom feed URL.</p>
        {error && <p className="auth-error" role="alert">{error}</p>}
        {notice && <p className="auth-notice" role="status">{notice}</p>}
        <button className="btn btn-primary" disabled={busy || loading || atLimit}>{busy ? "Saving…" : atLimit ? "RSS feed limit reached" : "Add RSS feed"}</button>
        {atLimit && !isPaid && <Link className="btn btn-outline" href="/dashboard/subscription">Upgrade your plan to add more feeds</Link>}
      </form>
      <div className="panel feed-import-panel">
        <h2>Import RSS feeds from a file</h2>
        <p className="microcopy">Upload a Notepad .txt file or a text-based PDF. Podcasti will find HTTPS links and show you a review list before saving anything. Scanned or image-only PDFs are not supported.</p>
        <label className="feed-import-upload">Choose a .txt or PDF file
          <input type="file" accept=".txt,.text,.pdf,text/plain,application/pdf" disabled={importBusy || importSaving} onChange={event => void previewImport(event)} />
        </label>
        {importFileName && <p className="microcopy">Selected file: {importFileName}</p>}
        {importError && <p className="auth-error" role="alert">{importError}</p>}
        {importMessage && <p className="auth-notice" role="status">{importMessage}</p>}
        {importCandidates.length > 0 && <>
          <p className="microcopy">{importCandidates.filter(candidate => candidate.selected).length} selected · {limit === null ? "No feed cap" : Math.max(0, limit - feeds.length) + " feed slot(s) remaining"}</p>
          <div className="feed-import-list">
            {importCandidates.map(candidate => <div className="feed-import-row" key={candidate.url}>
              <label className="feed-import-choice">
                <input type="checkbox" checked={candidate.selected} disabled={candidate.duplicate || importSaving} onChange={event => toggleImportCandidate(candidate.url, event.target.checked)} />
                <span className="feed-import-url">{candidate.url}</span>
              </label>
              <span className={candidate.duplicate ? "status-muted" : "pill"}>{candidate.duplicate ? "Already saved" : candidate.selected ? "Selected" : "Available"}</span>
            </div>)}
          </div>
          <button className="btn btn-primary" type="button" disabled={importSaving || importBusy || importCandidates.every(candidate => !candidate.selected)} onClick={() => void importSelectedFeeds()}>
            {importSaving ? "Importing…" : "Import selected feeds"}
          </button>
        </>}
      </div>
      <div className="panel">
        <div className="panel-heading-row">
          <div><h2>Your RSS feeds</h2><p>Manage the feeds used by this workspace.</p></div>
          {feeds.length > 0 && <button
            type="button"
            className="btn btn-outline btn-small"
            disabled={busy || loading}
            aria-label={`Remove all ${feeds.length} RSS feeds`}
            onClick={() => void removeAllFeeds()}
          >{busy ? "Removing…" : "Remove all"}</button>}
        </div>
        {loading ? <p>Loading feeds…</p> : feeds.length === 0 ? <p>No RSS feeds added yet.</p> : (
          <div className="feed-list">{feeds.map(feed => <div className="feed-row" key={feed.id}>
            <div className="feed-main"><a href={feed.feed_url} target="_blank" rel="noreferrer">{feed.feed_url}</a></div>
            <button className="btn btn-outline btn-small" disabled={busy} onClick={() => void removeFeed(feed)}>Remove</button>
          </div>)}</div>
        )}
      </div>
    </section>
  );
}

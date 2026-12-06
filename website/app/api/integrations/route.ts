import { NextResponse, type NextRequest } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { decryptCredential, encryptCredential } from "@/lib/server/credential-vault";
import { getUsableSpreakerAccessToken } from "@/lib/server/spreaker-token";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const providers = ["spreaker", "groq", "gemini", "openrouter", "cloudflare_ai", "zai", "nvidia_nim"] as const;
type Provider = typeof providers[number];

function isProvider(value: unknown): value is Provider {
  return typeof value === "string" && providers.includes(value as Provider);
}

function parseGeminiKeys(value: string): string[] {
  const candidate = value.trim();
  if (!candidate) return [];
  try {
    const parsed: unknown = JSON.parse(candidate);
    let values: unknown[] = [candidate];
    if (Array.isArray(parsed)) {
      values = parsed;
    } else if (parsed && typeof parsed === "object" && "api_keys" in parsed) {
      const savedKeys = (parsed as { api_keys?: unknown }).api_keys;
      if (Array.isArray(savedKeys)) values = savedKeys;
    }

    const keys: string[] = [];
    for (const item of values) {
      if (typeof item !== "string") continue;
      const key = item.trim();
      if (key && !keys.includes(key)) keys.push(key);
    }
    return keys;
  } catch {
    return [candidate];
  }
}

function providerInfoLabel(provider: Provider): string {
  if (provider === "spreaker") return "Spreaker";
  if (provider === "groq") return "Groq";
  if (provider === "gemini") return "Google Gemini";
  if (provider === "openrouter") return "OpenRouter";
  if (provider === "cloudflare_ai") return "Cloudflare Workers AI";
  if (provider === "zai") return "Z.AI";
  return "NVIDIA NIM";
}

async function safeProviderErrorDetail(response: Response, secrets: string[] = []): Promise<string> {
  let raw = "";
  try {
    raw = await response.text();
  } catch {
    return "";
  }
  if (!raw) return "";

  let detail = raw;
  try {
    const payload = JSON.parse(raw) as {
      error?: string | { message?: string; type?: string; code?: string };
      message?: string;
      detail?: string;
      error_description?: string;
    };
    if (typeof payload.error === "string") detail = payload.error;
    else if (payload.error && typeof payload.error.message === "string") detail = payload.error.message;
    else if (typeof payload.message === "string") detail = payload.message;
    else if (typeof payload.detail === "string") detail = payload.detail;
    else if (typeof payload.error_description === "string") detail = payload.error_description;
    else detail = JSON.stringify(payload);
  } catch {
    // Keep a short plain-text provider response when it is not JSON.
  }

  for (const secret of secrets) {
    if (secret.length >= 8) detail = detail.replaceAll(secret, "[redacted key]");
  }

  return detail
    .replace(/Bearer\s+[^\s"',}]+/gi, "Bearer [redacted]")
    .replace(/\b(?:nvapi|sk-or-v1)-[A-Za-z0-9_-]+\b/gi, "[redacted key]")
    .replace(/[\r\n\t]+/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim()
    .slice(0, 240);
}

export async function GET(request: NextRequest) {
  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) return NextResponse.json({ error: "Please sign in again." }, { status: 401 });

  if (request.nextUrl.searchParams.get("resource") === "spreaker-shows") {
    const { data: stored, error: readError } = await supabase.rpc("get_integration_credential", { p_provider: "spreaker" });
    if (readError) return NextResponse.json({ error: "Spreaker credential lookup is not available. Apply the latest Supabase migration 0002." }, { status: 503 });
    const row = Array.isArray(stored) ? stored[0] : stored;
    if (!row) return NextResponse.json({ error: "Save and verify your Spreaker credential first." }, { status: 404 });

    let token: string;
    try { token = await getUsableSpreakerAccessToken(supabase); }
    catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not decrypt the Spreaker credential.";
      return NextResponse.json({ error: message }, { status: 503 });
    }

    const headers = { Authorization: `Bearer ${token}` };
    try {
      const meResponse = await fetch("https://api.spreaker.com/v2/me", {
        headers, cache: "no-store", signal: AbortSignal.timeout(8000),
      });
      if (!meResponse.ok) return NextResponse.json({ error: "Spreaker rejected the saved token. Verify it again." }, { status: 422 });
      const mePayload = await meResponse.json();
      const userId = mePayload?.response?.user?.user_id;
      if (!userId || !/^\d+$/.test(String(userId))) {
        return NextResponse.json({ error: "Spreaker did not return a valid account ID." }, { status: 502 });
      }

      // Spreaker paginates show lists (up to 100 per page). Follow its
      // next_url so customers with many shows can still select the right one.
      const shows: { show_id: string; title: string; site_url: string }[] = [];
      const visited = new Set<string>();
      let nextUrl: string | null =
        `https://api.spreaker.com/v2/users/${encodeURIComponent(String(userId))}/shows?filter=editable&limit=100`;
      for (let page = 0; page < 20; page += 1) {
        const currentPageUrl: string | null = nextUrl;
        if (!currentPageUrl) break;
        if (!currentPageUrl.startsWith("https://api.spreaker.com/") || visited.has(currentPageUrl)) {
          return NextResponse.json({ error: "Spreaker returned an invalid show-list page link." }, { status: 502 });
        }
        visited.add(currentPageUrl);
        const showsResponse: Response = await fetch(currentPageUrl, {
          headers, cache: "no-store", signal: AbortSignal.timeout(8000),
        });
        if (!showsResponse.ok) {
          return NextResponse.json({ error: "Could not retrieve editable Spreaker shows for this account." }, { status: 502 });
        }
        const showsPayload = await showsResponse.json();
        const items = Array.isArray(showsPayload?.response?.items) ? showsPayload.response.items : [];
        shows.push(...items
          .filter((item: any) => item && /^\d+$/.test(String(item.show_id)) && typeof item.title === "string")
          .map((item: any) => ({
            show_id: String(item.show_id),
            title: item.title,
            site_url: typeof item.site_url === "string" ? item.site_url : "",
          })));
        const candidate = showsPayload?.response?.next_url;
        nextUrl = typeof candidate === "string" && candidate ? candidate : null;
      }
      return NextResponse.json({ shows }, { headers: { "Cache-Control": "no-store" } });
    } catch {
      return NextResponse.json({ error: "Could not reach Spreaker right now. Try again." }, { status: 502 });
    }
  }

  const { data, error } = await supabase
    .from("integration_connections")
    .select("provider,status,masked_suffix,updated_at")
    .eq("owner_id", user.id);
  if (error) return NextResponse.json({ error: "Integration storage is not ready. Apply Supabase migration 0002 first." }, { status: 503 });
  let hasGeminiBackup = false;
  const { data: geminiStored } = await supabase.rpc("get_integration_credential", {
    p_provider: "gemini",
  });
  const geminiRow = Array.isArray(geminiStored) ? geminiStored[0] : geminiStored;
  if (geminiRow) {
    try {
      hasGeminiBackup = parseGeminiKeys(decryptCredential(geminiRow)).length > 1;
    } catch {
      hasGeminiBackup = false;
    }
  }
  const connections = (data ?? []).map(connection =>
    connection.provider === "gemini"
      ? { ...connection, has_backup_key: hasGeminiBackup }
      : connection
  );
  return NextResponse.json({ connections }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (origin && origin !== new URL(request.url).origin) {
    return NextResponse.json({ error: "Cross-site requests are not allowed." }, { status: 403 });
  }

  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) return NextResponse.json({ error: "Please sign in again." }, { status: 401 });

  let body: unknown;
  try { body = await request.json(); } catch { return NextResponse.json({ error: "Invalid request body." }, { status: 400 }); }
  const input = body as {
    provider?: unknown;
    secret?: unknown;
    action?: unknown;
    backupSecret?: unknown;
    clientId?: unknown;
    clientSecret?: unknown;
    accessToken?: unknown;
    showId?: unknown;
    accountId?: unknown;
  };
  if (!isProvider(input?.provider)) {
    return NextResponse.json({ error: "Choose a valid provider." }, { status: 400 });
  }

  if (input.provider === "spreaker" && input.action === "save-show") {
    const showId = typeof input.showId === "string" ? input.showId.trim() : "";
    if (!/^\d{1,20}$/.test(showId)) {
      return NextResponse.json({ error: "Enter a valid numeric Spreaker Show ID." }, { status: 400 });
    }

    let token: string;
    try { token = await getUsableSpreakerAccessToken(supabase); }
    catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not read the connected Spreaker account.";
      return NextResponse.json({ error: message }, { status: 422 });
    }

    const headers = { Authorization: `Bearer ${token}` };
    try {
      const meResponse = await fetch("https://api.spreaker.com/v2/me", {
        headers, cache: "no-store", signal: AbortSignal.timeout(8000),
      });
      if (!meResponse.ok) {
        return NextResponse.json({ error: "Spreaker rejected the connected account. Reconnect Spreaker and try again." }, { status: 422 });
      }
      const mePayload = await meResponse.json();
      const userId = mePayload?.response?.user?.user_id;
      if (!userId || !/^\d+$/.test(String(userId))) {
        return NextResponse.json({ error: "Spreaker did not return a valid account ID." }, { status: 502 });
      }

      // Confirm the typed ID is one of this authenticated account's editable
      // shows before saving it as the destination for automatic publishing.
      const visited = new Set<string>();
      let nextUrl: string | null =
        `https://api.spreaker.com/v2/users/${encodeURIComponent(String(userId))}/shows?filter=editable&limit=100`;
      let matchedShow: { show_id: string; title: string } | null = null;
      for (let page = 0; page < 20; page += 1) {
        const currentPageUrl: string | null = nextUrl;
        if (!currentPageUrl) break;
        if (!currentPageUrl.startsWith("https://api.spreaker.com/") || visited.has(currentPageUrl)) {
          return NextResponse.json({ error: "Spreaker returned an invalid show-list page link." }, { status: 502 });
        }
        visited.add(currentPageUrl);
        const showsResponse: Response = await fetch(currentPageUrl, {
          headers, cache: "no-store", signal: AbortSignal.timeout(8000),
        });
        if (!showsResponse.ok) {
          return NextResponse.json({ error: "Could not verify the Show ID against your Spreaker account." }, { status: 502 });
        }
        const showsPayload = await showsResponse.json();
        const items = Array.isArray(showsPayload?.response?.items) ? showsPayload.response.items : [];
        const match = items.find((item: any) => String(item?.show_id ?? "") === showId);
        if (match) {
          matchedShow = { show_id: showId, title: typeof match.title === "string" ? match.title : "Your Spreaker show" };
          break;
        }
        const candidate = showsPayload?.response?.next_url;
        nextUrl = typeof candidate === "string" && candidate ? candidate : null;
      }

      if (!matchedShow) {
        return NextResponse.json({
          error: "That Show ID was not found in your Spreaker account's editable shows. Check the number or connect the Spreaker account that owns or can edit this show.",
        }, { status: 422 });
      }

      const { error: settingsError } = await supabase.from("workspace_settings").upsert({
        owner_id: user.id,
        spreaker_show_id: showId,
        podcast_name: matchedShow.title,
        updated_at: new Date().toISOString(),
      }, { onConflict: "owner_id" });
      if (settingsError) {
        return NextResponse.json({ error: "The Show ID was verified, but could not be saved to this workspace." }, { status: 503 });
      }
      return NextResponse.json({
        success: true,
        show_id: matchedShow.show_id,
        show_title: matchedShow.title,
        message: `Spreaker show “${matchedShow.title}” (ID ${showId}) verified and saved.`,
      }, { headers: { "Cache-Control": "no-store" } });
    } catch {
      return NextResponse.json({ error: "Could not reach Spreaker to verify this Show ID. Try again." }, { status: 502 });
    }
  }

  if (input.provider === "spreaker" && input.action === "save-app") {
    const clientId = typeof input.clientId === "string" ? input.clientId.trim() : "";
    const clientSecret = typeof input.clientSecret === "string" ? input.clientSecret.trim() : "";
    const accessToken = typeof input.accessToken === "string" ? input.accessToken.trim() : "";
    if (
      clientId.length < 3 || clientId.length > 512 ||
      clientSecret.length < 8 || clientSecret.length > 4096 ||
      accessToken.length < 4 || accessToken.length > 8192 ||
      /[\r\n]/.test(clientId + clientSecret + accessToken)
    ) {
      return NextResponse.json({ error: "Enter your Spreaker Client ID, Client Secret, and Access Token." }, { status: 400 });
    }

    // Check this customer's token with Spreaker before marking their connection active.
    let tokenCheck: Response;
    try {
      tokenCheck = await fetch("https://api.spreaker.com/v2/me", {
        headers: { Authorization: `Bearer ${accessToken}` },
        cache: "no-store",
        signal: AbortSignal.timeout(8000),
      });
    } catch {
      return NextResponse.json({ error: "Could not reach Spreaker to verify your Access Token. Try again." }, { status: 502 });
    }
    if (!tokenCheck.ok) {
      return NextResponse.json({ error: "Spreaker rejected this Access Token. Check that it belongs to the same Spreaker account you want to publish from." }, { status: 422 });
    }

    let encrypted;
    try {
      encrypted = encryptCredential(JSON.stringify({
        client_id: clientId,
        client_secret: clientSecret,
        access_token: accessToken,
      }));
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Credential vault is not configured.";
      return NextResponse.json({ error: message }, { status: 503 });
    }
    const { error: saveError } = await supabase.rpc("save_integration_credential", {
      p_provider: "spreaker",
      p_ciphertext: encrypted.ciphertext,
      p_iv: encrypted.iv,
      p_auth_tag: encrypted.auth_tag,
      p_key_version: encrypted.key_version,
    });
    if (saveError) return NextResponse.json({ error: "Could not securely save your Spreaker credentials." }, { status: 503 });

    const { error: statusError } = await supabase.from("integration_connections").upsert({
      owner_id: user.id, provider: "spreaker", status: "connected",
      masked_suffix: accessToken.slice(-4), updated_at: new Date().toISOString(),
    }, { onConflict: "owner_id,provider" });
    if (statusError) return NextResponse.json({ error: "Credentials saved, but the connection status could not be updated." }, { status: 503 });
    return NextResponse.json({
      success: true,
      message: "Your Spreaker Client ID, Client Secret, and Access Token were verified and encrypted for this account.",
    }, { status: 201, headers: { "Cache-Control": "no-store" } });
  }

  if (input.provider === "gemini" && input.action === "add-backup") {
    const backupSecret = typeof input.backupSecret === "string" ? input.backupSecret.trim() : "";
    if (backupSecret.length < 10 || backupSecret.length > 8192 || /[\r\n]/.test(backupSecret)) {
      return NextResponse.json({ error: "Enter a valid second Gemini API key." }, { status: 400 });
    }

    const { data: stored, error: readError } = await supabase.rpc("get_integration_credential", {
      p_provider: "gemini",
    });
    if (readError) {
      return NextResponse.json({ error: "Could not read the saved Gemini credential." }, { status: 503 });
    }
    const row = Array.isArray(stored) ? stored[0] : stored;
    if (!row) {
      return NextResponse.json({ error: "Save and verify your primary Gemini API key first." }, { status: 404 });
    }

    let keys: string[];
    try {
      keys = parseGeminiKeys(decryptCredential(row));
    } catch {
      return NextResponse.json({ error: "Could not decrypt the saved Gemini credential." }, { status: 503 });
    }
    if (!keys.length) {
      return NextResponse.json({ error: "Save a valid primary Gemini API key first." }, { status: 422 });
    }
    if (keys[0] === backupSecret) {
      return NextResponse.json({ error: "The backup key must be different from the primary key." }, { status: 400 });
    }

    let verification: Response;
    try {
      verification = await fetch("https://generativelanguage.googleapis.com/v1beta/models", {
        method: "GET",
        headers: { "x-goog-api-key": backupSecret },
        cache: "no-store",
        signal: AbortSignal.timeout(10000),
      });
    } catch {
      return NextResponse.json({ error: "Could not reach Google to verify the backup Gemini key. Try again." }, { status: 502 });
    }
    if (!verification.ok) {
      return NextResponse.json({
        error: `Google Gemini rejected the backup key (HTTP ${verification.status}). The existing primary and backup keys were left unchanged.`,
      }, { status: 422 });
    }

    let encrypted;
    try {
      encrypted = encryptCredential(JSON.stringify({ api_keys: [keys[0], backupSecret] }));
    } catch {
      return NextResponse.json({ error: "Could not encrypt the backup Gemini key." }, { status: 503 });
    }
    const { error: saveError } = await supabase.rpc("save_integration_credential", {
      p_provider: "gemini",
      p_ciphertext: encrypted.ciphertext,
      p_iv: encrypted.iv,
      p_auth_tag: encrypted.auth_tag,
      p_key_version: encrypted.key_version,
    });
    if (saveError) {
      return NextResponse.json({ error: "Could not securely save the Gemini backup key." }, { status: 503 });
    }

    const { error: statusError } = await supabase.from("integration_connections").upsert({
      owner_id: user.id,
      provider: "gemini",
      status: "connected",
      masked_suffix: keys[0].slice(-4),
      updated_at: new Date().toISOString(),
    }, { onConflict: "owner_id,provider" });
    if (statusError) {
      return NextResponse.json({ error: "The backup key was encrypted, but its connection status could not be updated." }, { status: 503 });
    }

    return NextResponse.json({
      success: true,
      message: "Your second Gemini key was verified and encrypted. Podcasti will try it when the primary Gemini key reaches quota or is rejected.",
    }, { status: 201, headers: { "Cache-Control": "no-store" } });
  }

  if (input.action === "verify") {
    const { data: stored, error: readError } = await supabase.rpc("get_integration_credential", {
      p_provider: input.provider,
    });
    if (readError) return NextResponse.json({ error: "Credential lookup is not available. Apply the latest Supabase migration 0002." }, { status: 503 });
    const row = Array.isArray(stored) ? stored[0] : stored;
    if (!row) return NextResponse.json({ error: "Save a credential for this provider first." }, { status: 404 });

    let secret: string;
    let geminiKeys: string[] = [];
    let cloudflareAccountId = "";
    try {
      const decrypted = input.provider === "spreaker"
        ? await getUsableSpreakerAccessToken(supabase)
        : decryptCredential(row);
      if (input.provider === "gemini") {
        geminiKeys = parseGeminiKeys(decrypted);
        if (!geminiKeys.length) {
          return NextResponse.json({ error: "No Gemini API key is saved. Save the key again." }, { status: 422 });
        }
        secret = geminiKeys[0];
      } else if (input.provider === "cloudflare_ai") {
        const bundle = JSON.parse(decrypted);
        if (
          !bundle || typeof bundle.api_token !== "string" ||
          typeof bundle.account_id !== "string" ||
          !/^[a-f0-9]{32}$/i.test(bundle.account_id)
        ) {
          return NextResponse.json({ error: "Saved Cloudflare Workers AI credentials are incomplete. Save them again." }, { status: 422 });
        }
        secret = bundle.api_token;
        cloudflareAccountId = bundle.account_id;
      } else {
        secret = decrypted;
      }
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not decrypt this credential.";
      return NextResponse.json({ error: message }, { status: 503 });
    }

    const endpoints: Record<Provider, { url: string; headers: Record<string, string> }> = {
      spreaker: { url: "https://api.spreaker.com/v2/me", headers: { Authorization: "Bearer " + secret } },
      groq: { url: "https://api.groq.com/openai/v1/models", headers: { Authorization: "Bearer " + secret } },
      gemini: { url: "https://generativelanguage.googleapis.com/v1beta/models", headers: { "x-goog-api-key": secret } },
      openrouter: { url: "https://openrouter.ai/api/v1/key", headers: { Authorization: "Bearer " + secret } },
      cloudflare_ai: {
        url: "https://api.cloudflare.com/client/v4/accounts/" + encodeURIComponent(cloudflareAccountId) + "/ai/models/search?search=%40cf%2Fgoogle%2Fgemma-4-26b-a4b-it",
        headers: { Authorization: "Bearer " + secret },
      },
      zai: { url: "https://api.z.ai/api/paas/v4/chat/completions", headers: { Authorization: "Bearer " + secret } },
      nvidia_nim: { url: "https://integrate.api.nvidia.com/v1/models", headers: { Authorization: "Bearer " + secret } },
    };

    let providerResponse: Response | null = null;
    let validGeminiKeys = 0;
    try {
      if (input.provider === "gemini") {
        for (const geminiKey of geminiKeys) {
          const candidate = await fetch(endpoints.gemini.url, {
            method: "GET",
            headers: { "x-goog-api-key": geminiKey },
            cache: "no-store",
            signal: AbortSignal.timeout(8000),
          });
          if (candidate.ok) validGeminiKeys += 1;
          if (!providerResponse || candidate.ok) providerResponse = candidate;
          if (candidate.ok) continue;
        }
      } else if (input.provider === "zai") {
        // Verify against the fixed free model with a one-token request.
        providerResponse = await fetch("https://api.z.ai/api/paas/v4/chat/completions", {
          method: "POST",
          headers: {
            Authorization: "Bearer " + secret,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            model: "glm-4.7-flash",
            messages: [{ role: "user", content: "Reply OK." }],
            temperature: 1,
            max_tokens: 8,
            stream: false,
          }),
          cache: "no-store",
          signal: AbortSignal.timeout(15000),
        });
      } else if (input.provider === "nvidia_nim") {
        // This connection is pinned to NVIDIA's free Nemotron prototype model;
        // never send a customer key to an arbitrary or paid model identifier.
        providerResponse = await fetch("https://integrate.api.nvidia.com/v1/chat/completions", {
          method: "POST",
          headers: {
            Authorization: "Bearer " + secret,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            model: "nvidia/nemotron-3.5-super-vl-120b-a12b",
            messages: [{ role: "user", content: "Reply OK." }],
            temperature: 1,
            top_p: 0.95,
            max_tokens: 16,
            reasoning_effort: "none",
            stream: false,
          }),
          cache: "no-store",
          signal: AbortSignal.timeout(15000),
        });
      } else {
        providerResponse = await fetch(endpoints[input.provider].url, {
          method: "GET",
          headers: endpoints[input.provider].headers,
          cache: "no-store",
          signal: AbortSignal.timeout(8000),
        });
      }
    } catch {
      return NextResponse.json({ error: "Could not reach the provider right now. Try verification again." }, { status: 502 });
    }

    if (!providerResponse) {
      return NextResponse.json({ error: "The provider did not return a verification response." }, { status: 502 });
    }
    const authRejected = providerResponse.status === 401 || providerResponse.status === 403;
    const verificationSucceeded = input.provider === "gemini" ? validGeminiKeys > 0 : providerResponse.ok;
    // Only authentication failures prove that the saved key was rejected.
    // Quotas, billing, model availability and request validation leave it saved
    // but unverified instead of falsely labelling a valid key as invalid.
    const nextStatus = verificationSucceeded ? "connected" : authRejected ? "invalid" : "saved_unverified";
    const { error: statusError } = await supabase.from("integration_connections").update({
      status: nextStatus,
      updated_at: new Date().toISOString(),
    }).eq("owner_id", user.id).eq("provider", input.provider);
    if (statusError) return NextResponse.json({ error: "Provider replied, but the connection status could not be updated." }, { status: 503 });

    if (input.provider === "gemini" && validGeminiKeys === 0) {
      const detail = await safeProviderErrorDetail(providerResponse, geminiKeys);
      const suffix = detail ? ` Provider detail: ${detail}` : "";
      return NextResponse.json({
        error: `${providerInfoLabel(input.provider)} could not verify any saved keys (HTTP ${providerResponse.status}). Check that you saved a standard Gemini API key.${suffix}`,
      }, { status: 422 });
    }
    if (input.provider !== "gemini" && !providerResponse.ok) {
      const detail = await safeProviderErrorDetail(providerResponse, [secret]);
      let guidance = "Check the provider response and try verification again.";
      if (authRejected) {
        guidance = "The provider rejected the API key. Check that it belongs to this provider and has not been revoked.";
        if (input.provider === "zai") guidance += " Use a standard Z.AI Model API key, not a GLM Coding Plan key.";
      } else if (providerResponse.status === 402 || providerResponse.status === 429) {
        guidance = "The key reached a billing, quota, or rate limit. The key has been kept saved; check the provider account and retry later.";
      } else if ([400, 404, 422].includes(providerResponse.status)) {
        guidance = "The provider rejected the verification request or model. This does not by itself prove the API key is invalid.";
      } else if (providerResponse.status >= 500) {
        guidance = "The provider is currently failing. The key has been kept saved; retry verification later.";
      }
      const suffix = detail ? ` Provider detail: ${detail}` : "";
      return NextResponse.json({
        error: `${providerInfoLabel(input.provider)} verification failed (HTTP ${providerResponse.status}). ${guidance}${suffix}`,
      }, { status: 422 });
    }
    const message = input.provider === "gemini"
      ? `Google Gemini connection verified: ${validGeminiKeys} of ${geminiKeys.length} saved keys are valid.`
      : `${providerInfoLabel(input.provider)} connection verified.`;
    return NextResponse.json({ success: true, message }, { headers: { "Cache-Control": "no-store" } });
  }

  if (typeof input.secret !== "string") {
    return NextResponse.json({ error: "Enter the API credential to save." }, { status: 400 });
  }
  const secret = input.secret.trim();
  if (secret.length < 10 || secret.length > 8192 || /[\r\n]/.test(secret)) {
    return NextResponse.json({ error: "The credential does not look valid. Check it and try again." }, { status: 400 });
  }

  let credentialToEncrypt = secret;
  if (input.provider === "gemini") {
    // Replacing the primary key should not silently discard an already saved
    // backup key. Keep it only when it differs from the new primary.
    const { data: currentGemini } = await supabase.rpc("get_integration_credential", {
      p_provider: "gemini",
    });
    const currentRow = Array.isArray(currentGemini) ? currentGemini[0] : currentGemini;
    if (currentRow) {
      try {
        const existingKeys = parseGeminiKeys(decryptCredential(currentRow));
        const existingBackup = existingKeys.find(key => key !== secret);
        if (existingBackup) {
          credentialToEncrypt = JSON.stringify({ api_keys: [secret, existingBackup] });
        }
      } catch {
        // Preserve normal primary-key replacement when the old record cannot be read.
      }
    }
  }
  if (input.provider === "cloudflare_ai") {
    const accountId = typeof input.accountId === "string" ? input.accountId.trim() : "";
    if (!/^[a-f0-9]{32}$/i.test(accountId)) {
      return NextResponse.json({ error: "Enter your 32-character Cloudflare Account ID." }, { status: 400 });
    }
    credentialToEncrypt = JSON.stringify({ api_token: secret, account_id: accountId });
  }

  let encrypted;
  try { encrypted = encryptCredential(credentialToEncrypt); }
  catch (error) {
    const message = error instanceof Error ? error.message : "Credential vault is not configured.";
    return NextResponse.json({ error: message }, { status: 503 });
  }

  // The database function validates auth.uid() and atomically writes ciphertext.
  // The browser-facing role has no SELECT grant on the encrypted credential table.
  const { error: saveError } = await supabase.rpc("save_integration_credential", {
    p_provider: input.provider,
    p_ciphertext: encrypted.ciphertext,
    p_iv: encrypted.iv,
    p_auth_tag: encrypted.auth_tag,
    p_key_version: encrypted.key_version,
  });
  if (saveError) return NextResponse.json({ error: "Could not store this credential. Apply the latest Supabase migration 0002 and try again." }, { status: 503 });

  const { error: statusError } = await supabase.from("integration_connections").upsert({
    owner_id: user.id,
    provider: input.provider,
    status: "saved_unverified",
    masked_suffix: secret.slice(-4),
    updated_at: new Date().toISOString(),
  }, { onConflict: "owner_id,provider" });
  if (statusError) return NextResponse.json({ error: "Credential encrypted, but its connection status could not be saved." }, { status: 503 });

  return NextResponse.json({ success: true, message: "Credential encrypted and saved. Verify it before using it." }, { status: 201, headers: { "Cache-Control": "no-store" } });
}

export async function DELETE(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (origin && origin !== new URL(request.url).origin) {
    return NextResponse.json({ error: "Cross-site requests are not allowed." }, { status: 403 });
  }
  const supabase = await createClient();
  const { data: { user }, error: authError } = await supabase.auth.getUser();
  if (authError || !user) return NextResponse.json({ error: "Please sign in again." }, { status: 401 });

  const provider = request.nextUrl.searchParams.get("provider");
  if (!isProvider(provider)) return NextResponse.json({ error: "Choose a valid provider." }, { status: 400 });

  const { error } = await supabase.rpc("delete_integration_credential", { p_provider: provider });
  if (error) return NextResponse.json({ error: "Could not remove the saved credential. Apply Supabase migration 0003 if it has not been run." }, { status: 503 });
  const { error: statusError } = await supabase.from("integration_connections").delete().eq("owner_id", user.id).eq("provider", provider);
  if (statusError) return NextResponse.json({ error: "Credential removed, but connection status could not be cleared." }, { status: 503 });
  return NextResponse.json({ success: true });
}

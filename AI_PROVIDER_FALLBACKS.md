# Podcasti AI provider fallback

Podcasti uses the following AI generation order for scripts and episode metadata:

1. Groq — primary provider.
2. Google Gemini — second provider when Groq cannot complete a request.
3. OpenRouter — final fallback, restricted to free NVIDIA Nemotron model variants.

OpenRouter is configured to try these model IDs only:

- nvidia/nemotron-3.5-lightning:free
- nvidia/nemotron-3-ultra-550b-a55b:free

Both model IDs are explicitly marked :free. The fallback helper does not select paid models or use automatic paid routing. OpenRouter may try the second free model if the first model is unavailable.

## Connect OpenRouter

1. Create an API key at https://openrouter.ai/settings/keys.
2. In Podcasti, open Dashboard → API Connections.
3. Find OpenRouter · Free Nemotron backup.
4. Paste the API key there, save it, then select Verify connection.

The key is encrypted using Podcasti's existing server-side AES-256-GCM credential vault. The browser does not receive the saved key. Each workspace must connect and verify its own key.

## Free-tier limits and privacy

OpenRouter's free account quota is currently limited to 50 requests per day. Free model endpoints may also have per-minute rate limits and may be unavailable when providers are busy. A generation can use several requests for script sections plus a separate metadata request, so this is a reserve provider rather than unlimited capacity.

OpenRouter's free endpoints may log prompts and completions for safety and product improvement. Do not submit confidential, personal, customer, or other sensitive information through the free fallback. Use it only for content that is appropriate for the provider's published data handling terms.

## Failure handling

- Provider retries are bounded.
- Authentication, permission, and configuration errors do not enter endless retry loops.
- OpenRouter HTTP 429 stops immediately rather than spending more requests against a reached free quota.
- Provider API keys are never written to logs.
- The fallback does not start or publish episodes by itself; it only runs inside an already authorized Podcasti generation job.

Open-weight model availability and free-tier quotas are controlled by the provider and can change. The exact :free model IDs are intentionally fixed so the system never silently switches to a paid model.

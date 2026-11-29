# Podcasti AI provider fallback

Podcasti uses the following provider order for both podcast scripts and episode metadata:

1. **Groq** — primary provider.
2. **Google Gemini** — second provider.
3. **OpenRouter** — third fallback, restricted to free NVIDIA Nemotron models only:
   - `nvidia/nemotron-3.5-lightning:free`
   - `nvidia/nemotron-3-ultra-550b-a55b:free`
4. **Cloudflare Workers AI** — fourth fallback, fixed to `@cf/zai-org/glm-4.7-flash`.
5. **Z.AI** — fifth and final fallback, fixed to `glm-4.7-flash`.

The two new providers use only the named GLM-4.7-Flash model IDs. The fallback does not automatically select another model or a paid model.

## Connect Cloudflare Workers AI

1. Find the Account ID in your Cloudflare dashboard.
2. Create an account API token with **Workers AI Read** and **Workers AI Edit** permissions.
3. In Podcasti, open Dashboard → API Connections.
4. Find **Cloudflare Workers AI · Free GLM backup**.
5. Enter the Account ID and API token, save, then verify the connection.

Cloudflare's Workers Free allocation includes **10,000 Neurons per day** across the account. It resets at 00:00 UTC. Once the free daily allocation is exhausted, further Workers AI requests fail on the Free plan. Usage is shared with other Workers AI activity on the same Cloudflare account. Monitor consumption in Cloudflare's Workers AI dashboard.

## Connect Z.AI

1. Create an API key from the [official Z.AI API Keys page](https://z.ai/manage-apikey/apikey-list).
2. In Podcasti, open Dashboard → API Connections.
3. Find **Z.AI · Free GLM-4.7-Flash backup**.
4. Paste the API key, save, then verify the connection.

The fixed `glm-4.7-flash` model is listed with free input and output pricing by Z.AI. Z.AI's available rate limits can depend on the account and are shown in its dashboard; do not assume unlimited or guaranteed throughput. The verification button sends a minimal one-token request to the selected free model.

## Connect OpenRouter

1. Create an API key at https://openrouter.ai/settings/keys.
2. In Podcasti, open Dashboard → API Connections.
3. Find **OpenRouter · Free Nemotron backup**.
4. Paste the API key, save, then verify the connection.

The OpenRouter fallback is restricted to the two `:free` NVIDIA Nemotron model IDs listed above. Its free account quota has been 50 requests per day, with per-minute limits. Failed attempts may count against the quota. Free endpoints may log prompts and completions for safety and service improvement.

## Credential security and workspace isolation

All provider credentials are encrypted using Podcasti's existing server-side AES-256-GCM credential vault. The browser does not receive saved secrets. Each workspace must connect and verify its own keys. The worker only passes credentials marked as verified for that workspace into its generation process; it does not borrow another workspace's API keys.

The Cloudflare Account ID is stored in the same encrypted credential bundle as that workspace's Cloudflare API token. Z.AI and OpenRouter keys are separately encrypted per workspace.

Do not send confidential, personal, customer, or otherwise sensitive information through a third-party free AI endpoint. Review each provider's current data-handling terms before using it for production content.

## Failure handling and operating limits

- Script writing and metadata generation use the same provider order.
- Provider retries are bounded.
- Authentication, permission, and configuration errors move to the next configured provider rather than entering endless retry loops.
- HTTP 429 responses stop retries for that provider so the worker does not waste requests against an exhausted free quota.
- API keys are never written to logs.
- These providers do not independently schedule, start, or publish episodes. They run only inside an already-authorized Podcasti generation job.
- Free quotas, availability, and account limits are controlled by the providers and may change. Additional providers improve fallback coverage but do not guarantee unlimited free production capacity.

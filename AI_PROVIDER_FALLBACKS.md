# Podcasti AI provider fallback

Podcasti uses separate provider roles for script writing and sentence-level repairs.

## Script generation

For each new script section, Podcasti tries these primary providers in order:

1. **Groq** — first-choice generator.
2. **OpenRouter** — second-choice generator, restricted to the configured free NVIDIA Nemotron models.
3. **Z.AI** — third-choice generator, fixed to `glm-4.7-flash`.

Only when all three primary generators fail for that section does Podcasti use the emergency full-draft fallback:

4. **Google Gemini**.
5. **Cloudflare Workers AI** — fixed to Gemma 4 26B A4B: `@cf/google/gemma-4-26b-a4b-it`.

## Sentence repairs

When a generated section fails validation, Podcasti sends only the rejected sentence(s) to:

1. **Google Gemini**.
2. **Cloudflare Workers AI**.

The accepted sentences in that section remain unchanged. Groq, OpenRouter and Z.AI are not used for sentence-only repairs. Gemini and Cloudflare therefore have two roles: they are the repair providers, and they are the last-resort full-section generators only after Groq, OpenRouter and Z.AI have all failed.

Metadata generation keeps its own independent fallback chain; it does not use the script-section routing above.

Cloudflare's previous `@cf/zai-org/glm-4.7-flash` Workers AI model was retired on November 20, 2026. Podcasti now calls the supported Gemma 4 model through Cloudflare's OpenAI-compatible chat-completions endpoint. The Z.AI integration remains on its separate Z.AI-hosted GLM model. Podcasti does not dynamically select other Cloudflare models or silently switch to paid models.

## Connect Cloudflare Workers AI

1. Find the Account ID in your Cloudflare dashboard.
2. Create an account API token with **Workers AI Read** and **Workers AI Edit** permissions.
3. In Podcasti, open Dashboard → API Connections.
4. Find **Cloudflare Workers AI · Gemma 4 backup**.
5. Enter the Account ID and API token, save, then verify the connection.

Cloudflare Workers Free includes **10,000 Neurons per day** across the account. It resets at 00:00 UTC, and usage is shared with other Workers AI activity on the same account. This Gemma 4 model is priced at **$0.10 per million input tokens** and **$0.30 per million output tokens**. On Workers Free, requests stop when the daily included allocation is exhausted. On Workers Paid, usage beyond the included allocation is billed at **$0.011 per 1,000 Neurons**. No paid plan or billing change is made by this code update. Monitor consumption in Cloudflare's Workers AI dashboard.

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

- Groq, OpenRouter and Z.AI are tried first for each new script section. Gemini and Cloudflare are attempted for full-section generation only after all three primary generators fail.
- For validation repairs, Gemini is tried before Cloudflare, and only the failed sentence(s) are sent for correction. Unaffected accepted narration is preserved.
- Metadata generation uses a separate, independent fallback chain.
- Provider retries are bounded.
- Authentication, permission, and configuration errors move to the next configured provider rather than entering endless retry loops.
- HTTP 429 responses stop retries for that provider so the worker does not waste requests against an exhausted free quota.
- API keys are never written to logs.
- These providers do not independently schedule, start, or publish episodes. They run only inside an already-authorized Podcasti generation job.
- Free quotas, availability, and account limits are controlled by the providers and may change. Additional providers improve fallback coverage but do not guarantee unlimited free production capacity.

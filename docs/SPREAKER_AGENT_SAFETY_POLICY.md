# Podcasti Spreaker Agent Safety Policy

This policy governs every Podcasti agent that reads or changes a connected Spreaker account. It is a product safety baseline, not a guarantee that Spreaker will approve every podcast or action. Spreaker's terms and programme policies can change; operators must re-check the official pages before expanding capabilities.

## Spreaker's Artificial Intelligence restriction — required gate

The currently published Spreaker Terms include a broad Artificial Intelligence clause restricting the use of Spreaker IP & Data in connection with AI technologies. The published Terms page states it was last updated September 29, 2023; this policy must be re-checked before every material release.

Until the account owner obtains explicit written authorization from Spreaker that covers the exact proposed use:

- Do not send Spreaker-originated statistics, show or episode metadata, episode audio, listener information, source/device/geographic statistics, or any other Spreaker Data to an LLM or AI agent.
- Do not place Spreaker Data into prompts, model context, memory, retrieval indexes, embeddings, evaluations, fine-tuning datasets, or AI-generated recommendations.
- Do not let an AI agent summarize, transform, rewrite, classify, rank, or otherwise process Spreaker Data.
- Do not use an AI-generated recommendation to modify Spreaker content.
- A user's own OAuth connection or the existence of a public Spreaker API does not itself establish permission for AI processing under the Terms.

A deterministic, non-AI reporting path may retrieve statistics through documented API endpoints and calculate totals, deltas, tables and charts in ordinary application code, without passing the source data or derived values to an AI service. Keep that path isolated from AI tools and model providers. If the permitted boundary is unclear, disable even this path and ask Spreaker.

Before enabling any AI-assisted Spreaker feature, obtain written confirmation from Spreaker that specifically answers whether Podcasti may (a) access this owner's account through documented OAuth API v2, (b) send the owner's Spreaker-originated analytics and metadata to named third-party AI providers for private analysis, and (c) use AI-generated suggestions to propose or apply metadata changes. Store the permission evidence and the approved scope per workspace. A workspace owner checkbox is not a substitute for Spreaker's written authorization.

Request clarification from Spreaker's support/legal contact before enabling these capabilities. Until then, the Spreaker Account Manager must remain in read-only / non-AI mode; the AI-based Growth Analyst must not consume Spreaker data.

## Approved connection and API path

- Use only Spreaker's documented HTTPS API v2 at `https://api.spreaker.com/v2/`.
- Authenticate using the connected workspace's OAuth access token in the `Authorization: Bearer` header. Never put tokens in query strings, prompts, logs, issue comments, workflow output or client-side code.
- Use only the current workspace's encrypted Spreaker credential and its verified `spreaker_show_id`. Never reuse another workspace's credential, show ID, token, analytics or cached data.
- Before a write, verify the authenticated account using `GET /v2/me` and verify the configured show is among that account's editable shows. Restrict all show and episode writes to the configured show ID.
- Follow Spreaker's documented pagination links only when they remain on `https://api.spreaker.com/`. Do not crawl the Spreaker website or use browser automation, headless browsers, scraping, private endpoints or undocumented APIs.

## Allowed behaviour

- Read the connected account, its verified show, show episodes and official statistics through documented API endpoints only. AI-based agents must not process this data unless written Spreaker authorization has been obtained and recorded for the workspace as described above.
- Prepare suggestions for show and episode metadata, including titles, descriptions, categories, tags and artwork, only when the suggestion process does not expose Spreaker Data to an AI system or written Spreaker authorization explicitly permits that AI processing.
- Create a draft only when that operation is enabled in the workspace configuration and the account owner approves the specific draft.
- Apply show or episode metadata changes only when the operation is enabled and the account owner has approved the exact before/after change.
- Keep an audit record of the workspace, show ID, operation, target ID, requesting agent, approval identity/time, result and a redacted before/after diff. Never record secrets or audio bytes in the audit event.

## Actions that are not available to agents

- Never delete a show or episode, or perform irreversible account/profile/security/ownership changes.
- Never change an episode's visibility to PUBLIC, publish or schedule an episode, or upload a finished episode without a separate explicit owner approval for that exact action. The existing Podcasti publishing/review pipeline remains the source of truth for uploads.
- Never add likes, followers, comments or messages as a growth tactic; never follow/unfollow users for promotion.
- Never generate, simulate, repeat or purchase plays, downloads, likes, follows, ad impressions or other engagement. Never use bots, automated downloaders, paid-to-download traffic or traffic exchanges.
- Never click or stream episodes to create activity or test metrics. Read the documented Statistics API instead.
- Never overfill an episode with ads. For Spreaker Ad Exchange publishers, enforce the published limit that inserted ad duration must not exceed 25% of the episode duration excluding ads.
- Never submit a show to an external directory by automating a browser or bypassing that directory's verification, terms, CAPTCHA or account controls. Prepare instructions and links for the account owner when the process is not exposed by an official documented API.

## Rate limits and error handling

- Make only necessary API calls and avoid polling. Cache non-sensitive reads per workspace for a short period and use pagination rather than repeated full scans.
- If Spreaker returns `429 Too Many Requests`, stop requests for that workspace, apply exponential backoff with jitter, and do not continue hammering the API. The Developer Guide warns that hitting the rate limit can temporarily blacklist the requesting IP.
- Treat `401` as a connection failure: stop and ask the owner to reconnect. Treat `403` as a permission boundary: do not retry with another account or endpoint. Treat validation errors as a request to revise the proposed change, not to bypass the restriction.
- Never retry a write blindly after a timeout. First read the target state and determine whether the requested change already took effect.

## Approval model

- Default mode is `approval_required`; read-only mode disables all write capabilities.
- Show metadata edits, episode metadata edits and draft creation require a separate approval for each action. An enabled setting means the agent may prepare that action, not that it may execute without the corresponding approval.
- The owner must see the exact target show/episode and proposed values before approval. Approval must expire and be bound to that one action; it must not be reused for later actions.
- If the agent cannot verify ownership, policy status, target show, required approval or API permission, it must stop and ask the owner.

## Official references

- Spreaker Terms (including the Artificial Intelligence clause; published page says last updated September 29, 2023): https://www.spreaker.com/terms

- Spreaker Terms: https://www.spreaker.com/terms
- Spreaker API reference: https://developers.spreaker.com/api/
- Spreaker Developer Guide (authentication, HTTPS, pagination and rate limiting): https://developers.spreaker.com/guides/overview/
- Spreaker Ad Exchange Program Policies: https://help.spreaker.com/en/articles/6737161-ad-exchange-program-policies
- Spreaker directory submission terms page: https://help.spreaker.com/en/articles/3753212-services-terms-and-conditions

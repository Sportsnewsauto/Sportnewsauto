# Podcasti Editorial Agent Workflow

## Purpose and scope

The Podcast Editorial Team is an account-scoped editorial layer inside Podcasti's episode-creation process. It researches, fact-checks, edits and quality-checks content before narration and publishing.

Agents may use only:
- The current workspace's configured research RSS feeds and approved source material for the episode.
- The selected topic and podcast category.
- Podcasti's in-progress research brief and script draft.
- Draft title, description, keywords and category created in Podcasti.
- Thumbnail and other creative assets generated for that in-progress episode.

Agents must not access hosting-platform credentials, show or episode records, publishing platform APIs, listener/audience analytics or distribution controls. They do not upload, publish, schedule, delete or modify a hosted show. The existing publishing worker remains separate and receives only the approved episode assets after Podcasti's creation workflow completes.

## Editorial roles and order

1. **Topic Researcher** — runs after a story is selected and before script generation. It uses that selected feed item's headline, publication date and supplied summary to create an original evidence brief, separate supported points from unknowns, and list research questions. This stage does not fetch or claim to verify the linked article or any additional primary source.
2. **Evidence and Accuracy Checker** — reviews the complete draft against the selected feed item's supplied details and the research brief. It flags unsupported names, dates, numbers, attributions, causal claims and conclusions. It must not invent evidence; where the supplied material is insufficient, it makes the wording appropriately cautious.
3. **Originality and Copyright-Risk Reviewer** — compares the draft with the supplied headline and summary for distinctive phrase-level overlap or unnecessary quotation. It requests fresh wording for the specific affected sentence. This automated text check is not a legal review of image/audio rights and is not a guarantee against infringement.
4. **Script Editor** — improves structure, clarity, pacing, transitions, repetition and spoken flow. It repairs only exact affected sentences and preserves all other accepted passages and sections.
5. **Title and Metadata Editor** — reviews title, description and tags for factual accuracy, official show identity, clarity and discoverability. It enforces Podcasti's publication-name exclusion and metadata formatting rules.
6. **Thumbnail and Artwork Reviewer** — proofreads the exact title before rendering, rotates among the workspace's available AI reviewers after a rejection, and keeps correcting/rechecking until the title is approved. It scans generated backgrounds with OCR for visible lettering/pseudo-writing, verifies the title is rendered directly from the corrected metadata string, and regenerates rejected backgrounds. After three rejected generated backgrounds it switches to deterministic local artwork with no generated text.
7. **Final Episode Quality Gate** — performs the last AI review of narration and deterministic checks of metadata and thumbnail integrity before audio generation and publishing can proceed.

## Execution and retry behavior

- The Topic Researcher runs after feed selection; the Evidence Checker, Originality Reviewer and Script Editor run after script cleanup; the Metadata Editor runs after metadata generation; the Final Quality Gate runs after thumbnail generation and before audio.
- Only enabled agents for an Admin or permanent Lifetime workspace run. per_episode settings run for scheduled and manual jobs; manual settings run only for manual jobs.
- Review/repair calls use the workspace's Gemini then Cloudflare Workers AI repair chain. Primary script generation remains Groq → OpenRouter → Z.AI, with Gemini and Cloudflare Workers AI available as emergency full-section generators after the primary chain fails.
- Reviewers must return exact sentence-level replacements for script defects. Podcasti applies only a unique exact match, re-runs deterministic narration checks, and asks for another review. Metadata corrections are restricted to title, description and tags.
- Research and script reviewers allow up to eight review rounds in one worker lease. The Metadata Editor allows at most two improvement rounds and is not a hard approval dependency: Podcasti accepts the last package that passes deterministic metadata validation, or creates a deterministic fallback from the selected story and saved narration if the starting package is malformed. A non-converging Metadata Editor must not return a valid episode to the queue.
- If a required research or script stage cannot produce a valid result, the worker saves accepted script changes and returns the same job to the queue for another attempt instead of recording a failed episode.
- Editorial subprocesses receive only that workspace's verified Gemini and Cloudflare AI keys, podcast identity and agent preferences. They do not receive Supabase secrets, encryption keys, Spreaker tokens or show IDs.

## Required editorial rules

- Use facts supported by source material provided for the specific episode. Distinguish event dates from article publication dates.
- Do not invent quotes, statistics, results, identities, attributions, motives or outcomes.
- Do not copy source wording or mimic a living creator's distinctive style. Paraphrase independently and preserve factual meaning.
- Flag quotations that are longer than needed or whose permissions/attribution are unclear.
- Identify potential copyright, trademark, image, audio and licensing risks; never claim that an automated scan proves an asset is legally safe.
- Ensure headlines and metadata do not overstate the content or promise information not actually included.
- Keep the title, description, script and thumbnail consistent with one another.
- Retain the existing Podcasti narration requirements: expand abbreviations, render numbers in spoken words where required, avoid TTS-breaking punctuation and keep external publication names out of the narration where the existing masking policy requires it.
- When correcting a failure, target the failed sentence or passage and preserve all accepted sections unless a broader change is required and clearly explained.
- If a claim, asset or rights status cannot be verified, flag it for human review rather than guessing.

## Execution and isolation

- Every record, file, prompt input, output and run must be scoped to the authenticated workspace owner.
- Do not fetch or query any hosting-platform credential vault, integration connection, analytics endpoint, show listing or publishing API from an editorial agent.
- Do not include hosting credentials or platform access tokens in agent context, logs or outputs.
- Do not permit agents to publish, schedule, upload or delete content. The existing Podcasti publishing worker performs its existing job after the editorial quality gate has passed.
- Keep editorial agent tasks separate from the multi-tenant publishing worker's concurrency group and queue.
- Log agent role, workspace, episode job ID, review result, issues found and revisions made. Do not log credentials or secrets.

## Implementation status

The dashboard stores per-workspace settings and enforces Admin/permanent Lifetime access. The Topic Researcher, Evidence Checker, Originality Reviewer, Script Editor, Metadata Editor and Final Quality Gate are now wired into the multi-tenant creation worker at the stages described above. The Thumbnail Reviewer remains integrated in the thumbnail-generation step. This is an AI-assisted editorial workflow, not an independent factual verification service: the Topic Researcher uses only the selected feed item's supplied headline/date/summary, and reviewers cannot verify facts absent from those materials. The reviewer chain depends on the workspace's own Gemini/Cloudflare credentials, quotas and model availability. The workflow cannot guarantee perfect spelling, factual accuracy or copyright clearance.

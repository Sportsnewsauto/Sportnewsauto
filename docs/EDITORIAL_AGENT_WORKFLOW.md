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

1. **Topic Researcher** — creates a research brief from the configured source feeds and relevant primary materials. Records source URLs, publication dates, event dates, what each source supports and unresolved questions.
2. **Evidence and Accuracy Checker** — breaks the draft into material claims and checks names, dates, figures, quotes and attributions against the evidence. Flags unsupported claims, contradictions, missing context and misleading conclusions. It must not invent evidence.
3. **Originality and Copyright-Risk Reviewer** — identifies close wording, copied passages, overly long quotations, source-structure imitation, unlicensed images/audio/logos and other possible rights issues. Suggests an original rewrite or replacement asset. A clean check is not a legal clearance or a guarantee against infringement.
4. **Script Editor** — improves structure, clarity, pacing, transitions, repetition and spoken flow. It preserves accepted text and repairs only the passages that failed review instead of needlessly regenerating whole sections.
5. **Title and Metadata Editor** — checks that title, description, keywords and category truthfully represent the final episode. It avoids clickbait, unsupported promises, keyword stuffing, generic filler and details not supported by the script.
6. **Thumbnail and Artwork Reviewer** — proofreads the exact title before rendering, rotates among the workspace's available AI reviewers after a rejection, and keeps correcting/rechecking until the title is approved. It scans generated backgrounds with OCR for visible lettering/pseudo-writing, verifies the title is rendered directly from the corrected metadata string, and regenerates rejected backgrounds. After three rejected generated backgrounds it switches to deterministic local artwork with no generated text, so a background rejection does not fail the episode.
7. **Final Episode Quality Gate** — checks the script, evidence notes, metadata and thumbnail as one package. It returns PASS or BLOCKED with the exact issues and required fixes. A blocked episode must not proceed to narration until required repairs pass.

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

The dashboard stores per-workspace agent settings and enforces Admin/permanent Lifetime access. The Thumbnail Reviewer is integrated in the thumbnail-generation step: its title proofreader uses this workspace's verified AI credentials, its OCR check rejects generated backgrounds containing visible writing, and rejection triggers regeneration followed by a deterministic text-free fallback after three rejected candidates. The thumbnail subprocess receives workspace AI credentials but not Spreaker tokens, show IDs, Supabase credentials or encryption keys. The other six editorial roles still require their own creation-stage integrations; toggling them does not yet execute them.

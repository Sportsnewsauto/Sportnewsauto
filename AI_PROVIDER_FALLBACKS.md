# Podcasti AI provider and local-model fallback

Podcasti uses separate routing for long-form script generation, sentence-only repair, metadata, and editorial-agent reviews. Every model response is still checked by Podcasti's own validators. No model can bypass publication-name, acronym, numeric narration, originality, or evidence checks.

## Script generation

For each script section, Podcasti tries:

1. **Groq** — primary hosted generator.
2. **OpenRouter** — the `openrouter/free` router, which selects from models currently marked free. It is not pinned to one model.
3. **Z.AI** — hosted GLM-4.7-Flash.
4. **NVIDIA NIM** — optional Nemotron 3.5 Super VL free prototype endpoint. It requires the workspace owner's NVIDIA API key.
5. **Local Qwen 3 8B** — CPU-only GGUF, used when the runner has enough available RAM.
6. **Local Gemma 4 E4B** — CPU-only GGUF, used when the runner has enough available RAM.
7. **Local Qwen 3 4B** — smaller CPU-only GGUF fallback for lower-memory runners.

Only after those providers fail does the worker try emergency full-section generation with **Google Gemini** and **Cloudflare Workers AI**.

## Targeted sentence repair

Podcasti sends only the sentence(s) rejected by its validators to the repair chain:

1. **Google Gemini**.
2. **Cloudflare Workers AI**.
3. **Local Qwen 3 4B** — first local option for focused edits.
4. **Local Gemma 4 E4B** — a second independent local model.
5. **Local Qwen 3 8B** — used when the runner has sufficient memory.
6. **NVIDIA NIM**.
7. **OpenRouter free router**.
8. **Z.AI**.

Unchanged accepted sentences are kept byte-for-byte. Local-model replies are subjected to the same replacement and narration validators as hosted-model replies.

## Metadata and editorial agents

Metadata generation has its own bounded chain: Groq, Gemini, OpenRouter, Cloudflare Workers AI, Z.AI, NVIDIA NIM, then the local Qwen/Gemma models.

Topic Researcher, Evidence Checker, Originality Reviewer, Script Editor, Metadata Editor, Final Quality Gate and Thumbnail Reviewer can use the configured repair pool where their tasks call for AI review. Existing deterministic validation and thumbnail safeguards remain active.

## Local open-weight models — no API key

The multi-tenant worker optionally installs the CPU wheel for `llama-cpp-python`. When available, Podcasti downloads one quantized GGUF file on demand from the public model repository and runs inference inside the GitHub Actions worker. No account API key is needed for this local path, and the inference prompt is not sent to a remote AI provider.

| Model | Downloaded quantization | Approximate file size | Role |
|---|---|---:|---|
| Qwen 3 4B | Q4_K_M | 2.5 GB | Sentence repair, smaller-runner fallback |
| Gemma 4 E4B IT | Q4_0 | 4.59 GB | Independent generation and editorial review |
| Qwen 3 8B | Q4_K_M | 5.03 GB | Stronger local script generation and review |

Model sources:
- [Qwen 3 4B GGUF](https://huggingface.co/Qwen/Qwen3-4B-GGUF)
- [Qwen 3 8B GGUF](https://huggingface.co/Qwen/Qwen3-8B-GGUF)
- [Gemma 4 E4B IT GGUF](https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF)

The published GGUF model repositories list Apache 2.0 licensing. Keep each model's accompanying license and notices with any separate redistribution of the weights.

### Memory and disk safeguards

The models are not loaded together. Podcasti closes the current model before switching to another and keeps only one managed GGUF file in the worker cache. It checks free memory and disk before loading or downloading a model. If the worker cannot safely fit a model, that model is skipped and the fallback chain continues. This matters because standard GitHub-hosted Linux runners have different resource limits depending on repository visibility: current documentation lists 4 CPUs and 16 GB RAM for public repositories, and 2 CPUs and 8 GB RAM for private repositories.

The local CPU path will be slower than a hosted inference API, especially for long narration. It is an emergency/repair fallback, not a promise of unlimited throughput. The worker continues using hosted providers if the optional CPU runtime cannot be installed or a model cannot be loaded.

## NVIDIA NIM hosted fallback

To enable the additional hosted Nemotron option:

1. Generate an API key on [NVIDIA Build](https://build.nvidia.com/nvidia/nemotron-3.5-super-vl-120b-a12b/deploy).
2. Open Podcasti → Dashboard → API Connections.
3. Save and verify **NVIDIA NIM · Free Nemotron endpoint**.

NVIDIA currently marks this model endpoint as a free prototype. It is hosted inference, not a local model; account limits and availability can change. It is optional and separate from the no-key local models.

## OpenRouter free routing

OpenRouter is called with its `openrouter/free` model alias, rather than a brittle hard-coded list of individual free model IDs. The router only selects model routes marked free by OpenRouter. Free routing can change as models and provider availability change; 429 responses disable OpenRouter for the remainder of that worker process.

## Workspace isolation and credential security

All hosted provider credentials are encrypted using Podcasti's server-side AES-256-GCM credential vault. Each workspace must connect and verify its own keys. Only verified credentials belonging to the active workspace enter its subprocess environment. The worker never borrows another workspace's keys or passes platform secrets to customer pipelines.

Local models do not use or store customer API credentials. Their public model files are cached under the worker's temporary model-cache directory and are not uploaded to Spreaker or Supabase.

Free hosted endpoints may process prompts under their own service terms. Do not send confidential or sensitive material to a hosted provider unless its data-handling terms have been reviewed.

## Failure handling

- Provider retries are bounded. Authentication, permission, quota and model-availability failures move to the next provider.
- HTTP 429 responses stop retries for that provider in the current worker process.
- Local-model download, disk, memory or inference failures are logged without exposing credentials and move to the next fallback.
- The AI models do not decide whether unsupported facts are acceptable. Podcasti's validators remain the final gate.
- No provider independently schedules, starts or publishes episodes.

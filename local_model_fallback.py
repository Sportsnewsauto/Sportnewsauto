"""On-demand, CPU-only local open-weight models for Podcasti.

Only one GGUF model is cached and loaded at a time. Models are downloaded from
public Hugging Face repositories on first use; no inference API key or hosted
inference service is involved.
"""
from __future__ import annotations

import gc
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests


LOCAL_PROVIDER_MODELS = {
    "local_qwen3_4b": {
        "label": "Local Qwen 3 4B",
        "repo": "Qwen/Qwen3-4B-GGUF",
        "filename": "Qwen3-4B-Q4_K_M.gguf",
        "minimum_bytes": 2_350_000_000,
        "minimum_available_memory_mb": 4_600,
    },
    "local_gemma4_e4b": {
        "label": "Local Gemma 4 E4B",
        "repo": "ggml-org/gemma-4-E4B-it-GGUF",
        "filename": "gemma-4-E4B-it-Q4_0.gguf",
        "minimum_bytes": 4_350_000_000,
        "minimum_available_memory_mb": 7_400,
    },
    "local_qwen3_8b": {
        "label": "Local Qwen 3 8B",
        "repo": "Qwen/Qwen3-8B-GGUF",
        "filename": "Qwen3-8B-Q4_K_M.gguf",
        "minimum_bytes": 4_800_000_000,
        "minimum_available_memory_mb": 9_500,
    },
}

LOCAL_MODEL_ORDER = {
    "generation": ("local_qwen3_8b", "local_gemma4_e4b", "local_qwen3_4b"),
    "repair": ("local_qwen3_4b", "local_gemma4_e4b", "local_qwen3_8b"),
}
LOCAL_DOWNLOAD_TIMEOUT = (30, 180)
LOCAL_DOWNLOAD_RETRIES = 2
LOCAL_CONTEXT_SIZE = 8192

_LOADED_MODEL: Any = None
_LOADED_PROVIDER: str | None = None
_LOADED_PATH: Path | None = None


def local_model_runtime_enabled() -> bool:
    """Local inference is opt-in at worker startup and never needs a secret."""
    if os.getenv("PODCASTI_LOCAL_AI_ENABLED", "").strip().casefold() not in {"1", "true", "yes"}:
        return False
    try:
        from importlib.util import find_spec
        return find_spec("llama_cpp") is not None
    except (ImportError, ValueError):
        return False


def available_memory_mb() -> int:
    """Read Linux MemAvailable without requiring psutil or shell commands."""
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _cache_directory() -> Path:
    configured = os.getenv("PODCASTI_LOCAL_MODEL_CACHE", "").strip()
    path = Path(configured) if configured else Path("/tmp/podcasti-local-models")
    path.mkdir(parents=True, exist_ok=True)
    return path


def local_model_providers(role: str) -> list[str]:
    """Return local provider IDs in role-specific order when runtime is installed."""
    normalized = str(role or "generation").strip().casefold()
    if normalized not in LOCAL_MODEL_ORDER or not local_model_runtime_enabled():
        return []
    return list(LOCAL_MODEL_ORDER[normalized])


def _close_loaded_model() -> None:
    global _LOADED_MODEL, _LOADED_PROVIDER, _LOADED_PATH
    model, _LOADED_MODEL = _LOADED_MODEL, None
    _LOADED_PROVIDER = None
    _LOADED_PATH = None
    if model is not None:
        close = getattr(model, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
    gc.collect()


def _model_path(provider: str) -> Path:
    model = LOCAL_PROVIDER_MODELS[provider]
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "-", model["filename"])
    return _cache_directory() / safe_name


def _remove_other_cached_models(target: Path) -> None:
    """Keep only one model file on the ephemeral runner disk."""
    for candidate in _cache_directory().glob("*.gguf"):
        if candidate != target:
            try:
                candidate.unlink()
            except FileNotFoundError:
                pass
    for candidate in _cache_directory().glob("*.partial"):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def _download_model(provider: str, target: Path) -> Path:
    spec = LOCAL_PROVIDER_MODELS[provider]
    expected_minimum = int(spec["minimum_bytes"])
    required_free = expected_minimum + 1_000_000_000
    free_bytes = shutil.disk_usage(target.parent).free
    if free_bytes < required_free:
        raise RuntimeError(
            f"{spec['label']} needs about {expected_minimum // 1_000_000_000 + 1} GB "
                       "of free runner storage; the local model fallback was skipped."
        )

    url = (
        "https://huggingface.co/"
        + spec["repo"]
        + "/resolve/main/"
        + quote(spec["filename"])
        + "?download=true"
    )
    temporary = target.with_suffix(target.suffix + ".partial")
    last_error: Exception | None = None
    for attempt in range(1, LOCAL_DOWNLOAD_RETRIES + 1):
        try:
            with requests.get(
                url,
                stream=True,
                allow_redirects=True,
                headers={"User-Agent": "Podcasti-local-model-runner/1.0"},
                timeout=LOCAL_DOWNLOAD_TIMEOUT,
            ) as response:
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").casefold()
                if "text/html" in content_type:
                    raise RuntimeError(f"{spec['label']} download returned a web page, not a model file.")
                total = 0
                with temporary.open("wb") as output:
                    for chunk in response.iter_content(chunk_size=8 * 1024 * 1024):
                        if chunk:
                            output.write(chunk)
                            total += len(chunk)
                if total < expected_minimum:
                    raise RuntimeError(
                        f"{spec['label']} download was incomplete ({total} bytes received)."
                    )
            temporary.replace(target)
            return target
        except Exception as exc:
            last_error = exc
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            if attempt < LOCAL_DOWNLOAD_RETRIES:
                time.sleep(2 * attempt)
    raise RuntimeError(
        f"{spec['label']} could not be downloaded from its public model repository."
    ) from last_error


def _load_model(provider: str):
    global _LOADED_MODEL, _LOADED_PROVIDER, _LOADED_PATH
    spec = LOCAL_PROVIDER_MODELS[provider]
    target = _model_path(provider)

    if _LOADED_PROVIDER == provider and _LOADED_MODEL is not None:
        return _LOADED_MODEL

    _close_loaded_model()
    available = available_memory_mb()
    minimum = int(spec["minimum_available_memory_mb"])
    if available <= 0 or available < minimum:
        raise RuntimeError(
            f"{spec['label']} was skipped because the runner has only "
            f"{available} MB available; it requires approximately {minimum} MB."
        )

    _remove_other_cached_models(target)
    if not target.exists() or target.stat().st_size < int(spec["minimum_bytes"]):
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        print(f"Downloading {spec['label']} GGUF weights for local CPU inference.", flush=True)
        _download_model(provider, target)

    from llama_cpp import Llama

    cpu_count = os.cpu_count() or 2
    threads = max(1, min(4, cpu_count))
    model = Llama(
        model_path=str(target),
        n_ctx=LOCAL_CONTEXT_SIZE,
        n_threads=threads,
        n_batch=256,
        n_gpu_layers=0,
        use_mmap=True,
        use_mlock=False,
        verbose=False,
    )
    _LOADED_MODEL = model
    _LOADED_PROVIDER = provider
    _LOADED_PATH = target
    print(f"{spec['label']} loaded locally using {threads} CPU thread(s).", flush=True)
    return model


def generate_local_model_content(
    prompt: str,
    provider: str,
    *,
    temperature: float = 0.45,
    max_tokens: int = 3500,
):
    """Generate a response locally with the requested GGUF model."""
    if provider not in LOCAL_PROVIDER_MODELS:
        raise ValueError("Unknown Podcasti local model provider.")
    if not local_model_runtime_enabled():
        raise RuntimeError("Podcasti's optional local model runtime is not installed for this worker.")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("A non-empty prompt is required for local generation.")

    model = _load_model(provider)
    # Qwen 3 defaults to emitting a separate reasoning stream. Podcasti needs
    # only the requested deliverable, so explicitly select its non-thinking mode.
    model_prompt = ("/no_think\n" if provider.startswith("local_qwen3_") else "") + prompt
    result = model.create_chat_completion(
        messages=[{"role": "user", "content": model_prompt}],
        temperature=temperature,
        top_p=0.9,
        max_tokens=max(1, int(max_tokens)),
    )
    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("The local model returned an unreadable chat completion.") from None
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("The local model returned an empty chat completion.")
    return type("LocalModelResponse", (), {
        "text": content.strip(),
        "provider": provider,
    })()


def unload_local_model() -> None:
    """Explicitly free model RAM, useful before a heavy audio-generation stage."""
    _close_loaded_model()

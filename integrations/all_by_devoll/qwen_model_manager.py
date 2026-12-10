"""In-app management of the Qwen models served by the bundled local Ollama."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

OLLAMA_BASE = os.environ.get("EL_GRANDE_OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_REGISTRY = "https://registry.ollama.ai"
MODELS = {
    "qwen3:0.6b": {"label": "Qwen3 0.6B — lightest", "size": "about 0.5 GB"},
    "qwen3:1.7b": {"label": "Qwen3 1.7B — compact", "size": "about 1.4 GB"},
    "qwen3:4b": {"label": "Qwen3 4B — balanced", "size": "about 2.5 GB"},
    "qwen3:8b": {"label": "Qwen3 8B — largest", "size": "about 5.2 GB"},
}

_lock = threading.Lock()
_job = {"state": "idle", "model": "", "status": "", "completed": 0, "total": 0, "error": ""}


def _clean_error(text: str) -> str:
    """Keep the real failure reason visible by stripping long signed URL query strings."""
    cleaned = re.sub(r'(https?://[^\s"\'?]+)\?[^\s"\']+', r'\1', str(text or ""))
    return cleaned.strip()[:420]


def _ssl_context() -> ssl.SSLContext:
    """Use Android's exported system CA bundle when present, else certifi/default CAs."""
    candidates = [
        os.environ.get("EL_GRANDE_CA_BUNDLE", ""),
        os.environ.get("SSL_CERT_FILE", ""),
    ]
    for path in candidates:
        if path and os.path.isfile(path) and os.path.getsize(path) > 1000:
            return ssl.create_default_context(cafile=path)
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _request(path: str, *, data: bytes | None = None, timeout: int = 15):
    req = urllib.request.Request(
        OLLAMA_BASE + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    return urllib.request.urlopen(req, timeout=timeout)


def _installed_models() -> list[str]:
    with _request("/api/tags", timeout=5) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return [item.get("name", "") for item in payload.get("models", []) if item.get("name")]


def _runtime_status() -> dict:
    path = os.environ.get("EL_GRANDE_OLLAMA_RUNTIME_STATUS")
    if not path:
        return {"runtime_state": "", "runtime_error": ""}
    try:
        with open(path, encoding="utf-8") as status_file:
            lines = status_file.read().splitlines()
        return {
            "runtime_state": lines[0] if lines else "",
            "runtime_error": lines[1] if len(lines) > 1 else "",
        }
    except OSError:
        return {"runtime_state": "", "runtime_error": ""}


def status() -> dict:
    with _lock:
        job = dict(_job)
    error = ""
    try:
        installed = _installed_models()
    except (OSError, ValueError, urllib.error.URLError) as exc:
        error = _clean_error(str(exc)) or "Ollama did not respond"
        installed = []
    runtime = _runtime_status()
    from office_settings import existing
    selected = (
        existing().get("EL_GRANDE_QWEN_MODEL")
        or os.environ.get("EL_GRANDE_QWEN_MODEL")
        or "qwen3:4b"
    )
    return {
        "models": MODELS,
        "installed": installed,
        "selected": selected,
        "job": job,
        "ollama_error": error,
        **runtime,
    }


def _activate_model(model: str) -> None:
    os.environ["EL_GRANDE_QWEN_MODEL"] = model
    try:
        import qwen_controller
        qwen_controller.MODEL = model
    except ImportError:
        pass
    try:
        import config
        if hasattr(config, "LLM"):
            config.LLM["model"] = model
    except ImportError:
        pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(512 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _download_blob_resumable(
    repo: str,
    digest: str,
    expected_size: int,
    blobs_dir: Path,
    prior_done: int,
    grand_total: int,
    ctx: ssl.SSLContext,
) -> None:
    if not digest.startswith("sha256:"):
        raise RuntimeError(f"Unsupported blob digest format: {digest}")
    hex_hash = digest.split(":", 1)[1]
    final_path = blobs_dir / f"sha256-{hex_hash}"
    if final_path.is_file() and (expected_size <= 0 or final_path.stat().st_size == expected_size):
        with _lock:
            _job["completed"] = prior_done + final_path.stat().st_size
            _job["total"] = grand_total
        return

    part_path = blobs_dir / f"sha256-{hex_hash}.part"
    blob_url = f"{OLLAMA_REGISTRY}/v2/library/{repo}/blobs/{digest}"
    last_err: Exception | None = None

    for attempt in range(1, 13):
        existing = part_path.stat().st_size if part_path.is_file() else 0
        if expected_size > 0 and existing > expected_size:
            part_path.unlink(missing_ok=True)
            existing = 0
        if expected_size > 0 and existing == expected_size:
            break

        headers = {"User-Agent": "ElGrande/0.18"}
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"

        try:
            with _lock:
                _job["status"] = (
                    "Downloading model weights"
                    if expected_size > 10_000_000
                    else "Downloading model metadata"
                ) + (f" (retry {attempt - 1})" if attempt > 1 else "")
                _job["completed"] = prior_done + existing
                _job["total"] = grand_total

            req = urllib.request.Request(blob_url, headers=headers)
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                resp_status = getattr(resp, "status", 200)
                if existing > 0 and resp_status == 206:
                    mode = "ab"
                    written = existing
                else:
                    mode = "wb"
                    written = 0
                with part_path.open(mode) as out:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        written += len(chunk)
                        with _lock:
                            _job["completed"] = prior_done + written
                            _job["total"] = grand_total
            if expected_size <= 0 or part_path.stat().st_size >= expected_size:
                break
            last_err = IOError(
                f"Download interrupted at {part_path.stat().st_size}/{expected_size} bytes"
            )
        except urllib.error.HTTPError as exc:
            if exc.code == 416:
                part_path.unlink(missing_ok=True)
            last_err = exc
        except Exception as exc:
            last_err = exc

        time.sleep(min(15, attempt * 2))
    else:
        raise RuntimeError(f"Download failed after retries: {_clean_error(str(last_err))}")

    with _lock:
        _job["status"] = "Verifying model checksum"
    actual_hash = _sha256_file(part_path)
    if actual_hash != hex_hash:
        part_path.unlink(missing_ok=True)
        raise RuntimeError("Downloaded model file failed SHA-256 verification. Tap install to retry.")
    part_path.replace(final_path)


def _direct_registry_pull(model: str, models_root: Path) -> None:
    """Download Ollama OCI manifest + blobs directly in Python with resume support."""
    repo, _, tag = model.partition(":")
    tag = tag or "latest"
    ctx = _ssl_context()

    with _lock:
        _job["status"] = "Fetching model manifest"
    manifest_url = f"{OLLAMA_REGISTRY}/v2/library/{repo}/manifests/{tag}"
    req = urllib.request.Request(
        manifest_url,
        headers={
            "Accept": "application/vnd.docker.distribution.manifest.v2+json",
            "User-Agent": "ElGrande/0.18",
        },
    )
    with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
        manifest_bytes = resp.read()
    manifest = json.loads(manifest_bytes.decode("utf-8"))

    blobs: list[tuple[str, int]] = []
    cfg = manifest.get("config") or {}
    if cfg.get("digest"):
        blobs.append((str(cfg["digest"]), int(cfg.get("size") or 0)))
    for layer in manifest.get("layers") or []:
        if layer.get("digest"):
            blobs.append((str(layer["digest"]), int(layer.get("size") or 0)))
    if not blobs:
        raise RuntimeError("Ollama registry returned an empty model manifest.")

    blobs_dir = models_root / "blobs"
    manifest_path = models_root / "manifests" / "registry.ollama.ai" / "library" / repo / tag
    blobs_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    grand_total = sum(size for _, size in blobs)
    remaining_needed = 0
    for digest, size in blobs:
        hex_hash = digest.split(":", 1)[1]
        final_file = blobs_dir / f"sha256-{hex_hash}"
        if not (final_file.is_file() and final_file.stat().st_size == size):
            part_file = blobs_dir / f"sha256-{hex_hash}.part"
            already = part_file.stat().st_size if part_file.is_file() else 0
            remaining_needed += max(0, size - already)

    free_bytes = shutil.disk_usage(models_root).free
    if remaining_needed > 0 and free_bytes < remaining_needed + (128 * 1024 * 1024):
        need_gb = remaining_needed / (1024 ** 3)
        free_gb = free_bytes / (1024 ** 3)
        raise RuntimeError(
            f"Not enough free phone storage for {model} (needs {need_gb:.1f} GB, "
            f"{free_gb:.1f} GB free). Choose a smaller Qwen3 model or free up space."
        )

    prior_done = 0
    for digest, size in blobs:
        _download_blob_resumable(repo, digest, size, blobs_dir, prior_done, grand_total, ctx)
        prior_done += size

    tmp_manifest = manifest_path.with_name(f".{tag}.tmp")
    tmp_manifest.write_bytes(manifest_bytes)
    tmp_manifest.replace(manifest_path)

    installed = _installed_models()
    if model not in installed and f"{model}:latest" not in installed:
        raise RuntimeError(
            f"{model} finished downloading, but Ollama has not registered it yet. Tap Check Ollama again."
        )


def _ollama_api_pull(model: str) -> None:
    body = json.dumps({"name": model, "stream": True}).encode("utf-8")
    with _request("/api/pull", data=body, timeout=3600) as response:
        for line in response:
            if not line.strip():
                continue
            update = json.loads(line.decode("utf-8"))
            with _lock:
                _job["status"] = str(update.get("status", "Downloading model"))[:120]
                _job["completed"] = int(update.get("completed") or 0)
                _job["total"] = int(update.get("total") or 0)
            if update.get("error"):
                raise RuntimeError(_clean_error(str(update["error"])))


def _pull_worker(model: str) -> None:
    global _job
    try:
        models_dir = os.environ.get("EL_GRANDE_OLLAMA_MODELS", "").strip()
        if models_dir:
            _direct_registry_pull(model, Path(models_dir))
        else:
            _ollama_api_pull(model)
        from office_settings import save
        save({"EL_GRANDE_QWEN_MODEL": model})
        _activate_model(model)
        with _lock:
            _job.update(state="complete", status="Model installed and selected", error="")
    except Exception as exc:
        with _lock:
            _job.update(
                state="failed",
                status="Model installation failed",
                error=_clean_error(str(exc)),
            )


def start_pull(model: str) -> tuple[bool, str]:
    global _job
    if model not in MODELS:
        return False, "Choose one of the listed Qwen3 models."
    try:
        installed = _installed_models()
    except (OSError, ValueError, urllib.error.URLError):
        runtime = _runtime_status()
        detail = runtime.get("runtime_error", "")
        return (
            False,
            "El Grande's bundled Ollama runtime is not ready."
            + (" " + detail if detail else " Start it here, then check again."),
        )
    if model in installed or f"{model}:latest" in installed:
        from office_settings import save
        save({"EL_GRANDE_QWEN_MODEL": model})
        _activate_model(model)
        with _lock:
            _job = {
                "state": "complete",
                "model": model,
                "status": "Model already installed and selected",
                "completed": 1,
                "total": 1,
                "error": "",
            }
        return True, f"{model} is already installed and is now active."
    with _lock:
        if _job["state"] == "running":
            return False, "A model download is already running."
        _job = {
            "state": "running",
            "model": model,
            "status": "Connecting to Ollama registry",
            "completed": 0,
            "total": 0,
            "error": "",
        }
    thread = threading.Thread(target=_pull_worker, args=(model,), name="qwen-model-pull", daemon=True)
    thread.start()
    return True, "Model download started."

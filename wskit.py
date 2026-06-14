"""wskit: the workshop toolkit for the akamai-workshop-platform.

A dependency-light helper that hides the platform's environment contract behind
a few stable names so notebooks never have to re-derive env logic.

The platform injects a set of environment variables into each student's pod.
Any of them may be ABSENT depending on how the classroom was configured, so
every function here is best-effort and never raises just because something the
classroom did not enable is missing.

Public API (use these names verbatim in notebooks):
    capabilities() -> dict[str, bool]    what this classroom turned on
    model_client() -> openai.OpenAI      a client pointed at your vLLM endpoint
    model_name()   -> str | None         the model id to send as "model"
    metrics_url()  -> str | None         the vLLM Prometheus /metrics URL
    s3_client()    -> boto3 client|None   scoped to your own session bucket
    my_namespace() -> str | None         your Kubernetes namespace
    banner(cap)    -> None               prints an enabled/skipped lab header

Only the stdlib is required at import time. `openai` is needed for
model_client(); `boto3` and `requests` are imported lazily so this module
imports cleanly even when they are absent.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

__all__ = [
    "capabilities",
    "model_client",
    "model_name",
    "metrics_url",
    "s3_client",
    "my_namespace",
    "banner",
]

_KUBECONFIG_PATH = Path.home() / ".kube" / "config"
_SA_NAMESPACE_PATH = Path("/var/run/secrets/kubernetes.io/serviceaccount/namespace")


# --------------------------------------------------------------------------- #
# Environment helpers
# --------------------------------------------------------------------------- #
def _env(name: str) -> str | None:
    """Return a stripped env var, or None if unset/blank."""
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _has_kubectl() -> bool:
    """True when a kubeconfig is mounted AND the kubectl binary is on PATH."""
    return _KUBECONFIG_PATH.exists() and shutil.which("kubectl") is not None


# --------------------------------------------------------------------------- #
# Capabilities
# --------------------------------------------------------------------------- #
def capabilities() -> dict:
    """Report which workshop capabilities this classroom enabled.

    Returns a dict of booleans inferred from the environment:

        inference       VLLM_HOST is set (you can talk to a model)
        metrics         VLLM_HOST is set (you can scrape /metrics)
        kubectl         ~/.kube/config exists and `kubectl` is on PATH
        object_storage  SESSION_BUCKET + both AWS keys are set
        dedicated_vllm  kubectl AND a dedicated-mode hint (best-effort)

    Every check is defensive: a missing capability returns False rather than
    raising, so the same notebook runs in any classroom configuration.
    """
    has_inference = _env("VLLM_HOST") is not None
    has_kubectl = _has_kubectl()
    has_object_storage = (
        _env("SESSION_BUCKET") is not None
        and _env("AWS_ACCESS_KEY_ID") is not None
        and _env("AWS_SECRET_ACCESS_KEY") is not None
    )
    return {
        "inference": has_inference,
        "metrics": has_inference,
        "kubectl": has_kubectl,
        "object_storage": has_object_storage,
        "dedicated_vllm": _dedicated_vllm(has_kubectl),
    }


def _dedicated_vllm(has_kubectl: bool) -> bool:
    """Best-effort: is this student running their OWN dedicated vLLM?

    True when we can manage a cluster (kubectl) AND either an explicit env hint
    says so OR we can discover a vllm deployment in our namespace. Defaults to
    False whenever we are unsure: we never block on this and never raise.
    """
    if not has_kubectl:
        return False

    hint = (_env("INFERENCE_MODE") or "").lower()
    if hint == "dedicated":
        return True
    if hint in {"shared", "gateway"}:
        return False

    # Fall back to a quick, bounded kubectl discovery. Any failure means False.
    try:
        result = subprocess.run(
            ["kubectl", "get", "deploy", "-o", "name"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        return False
    if result.returncode != 0:
        return False
    return "vllm" in result.stdout.lower()


# --------------------------------------------------------------------------- #
# Inference
# --------------------------------------------------------------------------- #
def model_client():
    """Return an `openai.OpenAI` client pointed at your vLLM endpoint.

    Uses VLLM_HOST as the base_url and VLLM_API_KEY as the bearer token,
    falling back to the literal "not-needed" (the OpenAI client insists on a
    non-empty key; vLLM is open by default). Raises a clear error only if the
    `openai` package itself is missing, since that is a hard dependency.
    """
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise RuntimeError(
            "The 'openai' package is required for model_client(). "
            "Install it with `pip install -r requirements.txt`."
        ) from exc

    base_url = _env("VLLM_HOST") or "http://vllm:8000/v1"
    api_key = _env("VLLM_API_KEY") or "not-needed"
    return OpenAI(base_url=base_url, api_key=api_key)


def model_name() -> str | None:
    """Return the model id to send as "model".

    Prefers MODEL_NAME; otherwise the first entry of the comma-separated
    MODEL_NAMES list. Returns None when neither is set.
    """
    single = _env("MODEL_NAME")
    if single:
        return single
    many = _env("MODEL_NAMES")
    if many:
        first = many.split(",")[0].strip()
        return first or None
    return None


def metrics_url() -> str | None:
    """Return the vLLM Prometheus /metrics URL, or None.

    vLLM serves /metrics at the server ROOT, not under /v1, so we strip a
    trailing /v1 from VLLM_HOST and append /metrics. The two URLs stay in sync
    from a single variable.
    """
    host = _env("VLLM_HOST")
    if not host:
        return None
    root = host.rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    return f"{root}/metrics"


# --------------------------------------------------------------------------- #
# Object storage
# --------------------------------------------------------------------------- #
def s3_client():
    """Return a boto3 S3 client for your session bucket, or None.

    Built from SESSION_ENDPOINT_URL + SESSION_REGION + the AWS_* creds the
    platform scoped to your OWN bucket. Returns None (never raises) when object
    storage isn't enabled or boto3 isn't installed.
    """
    if not capabilities()["object_storage"]:
        return None
    try:
        import boto3
    except ImportError:
        return None

    endpoint = _env("SESSION_ENDPOINT_URL")
    region = _env("SESSION_REGION")
    try:
        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            aws_access_key_id=_env("AWS_ACCESS_KEY_ID"),
            aws_secret_access_key=_env("AWS_SECRET_ACCESS_KEY"),
        )
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# Kubernetes
# --------------------------------------------------------------------------- #
def my_namespace() -> str | None:
    """Return your Kubernetes namespace, best-effort.

    Tries `kubectl config view --minify` first (honors the mounted, scoped
    context), then the in-pod service-account namespace file. Returns None when
    neither is available. Never raises.
    """
    if _has_kubectl():
        try:
            result = subprocess.run(
                [
                    "kubectl",
                    "config",
                    "view",
                    "--minify",
                    "-o",
                    "jsonpath={..namespace}",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            ns = result.stdout.strip()
            if result.returncode == 0 and ns:
                return ns
        except Exception:
            pass

    try:
        if _SA_NAMESPACE_PATH.exists():
            ns = _SA_NAMESPACE_PATH.read_text().strip()
            if ns:
                return ns
    except Exception:
        pass
    return None


# --------------------------------------------------------------------------- #
# Banner
# --------------------------------------------------------------------------- #
def banner(cap: str) -> None:
    """Print a header telling the student if a lab is part of their class.

    `cap` is one of the capabilities() keys. When enabled, prints a ready
    header; when not, prints a clear, non-erroring "skipping" notice so the
    same notebook reads consistently in every classroom.
    """
    caps = capabilities()
    enabled = caps.get(cap, False)
    title = cap.replace("_", " ")
    if enabled:
        print(f"[READY] This lab needs '{title}'. Your classroom enabled it.")
    else:
        print(
            f"[SKIP] This lab requires '{title}', which this classroom didn't enable. "
            f"Below, in markdown, is what it WOULD do."
        )

#!/usr/bin/env python3
"""verify_env.py: a local preflight for the akamai-workshop-platform template.

Mirrors wskit's view of the world and prints PASS / SKIP / FAIL for each check:

    python verify_env.py

Exit codes:
    0  everything that COULD run, ran (capabilities a classroom didn't enable
       are reported as SKIP, not failures).
    1  a HARD failure: a required Python dependency is missing, or a capability
       the environment claims to provide is broken.

The distinction matters: a shared classroom legitimately has no kubectl and no
bucket. That is a SKIP, not a problem. A vLLM endpoint that is set but
unreachable IS a problem, so it FAILs.

Uses only the standard library plus the packages in requirements.txt.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PASS = "PASS"
SKIP = "SKIP"
FAIL = "FAIL"

_ICON = {PASS: "PASS", SKIP: "SKIP", FAIL: "FAIL"}

_hard_failure = False


def report(status: str, name: str, detail: str = "") -> None:
    """Print one check line and remember whether anything hard-failed."""
    global _hard_failure
    if status == FAIL:
        _hard_failure = True
    line = f"  {_ICON[status]} {status:4}  {name}"
    if detail:
        line += f"  -  {detail}"
    print(line)


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


# --------------------------------------------------------------------------- #
def check_python() -> None:
    major, minor = sys.version_info[:2]
    detail = f"{major}.{minor}.{sys.version_info[2]}"
    if (major, minor) >= (3, 10):
        report(PASS, "Python version (>= 3.10)", detail)
    else:
        report(FAIL, "Python version (>= 3.10)", detail)


def check_imports() -> None:
    # openai is required; the rest are required by requirements.txt too.
    required = ["openai", "requests", "boto3"]
    optional = ["matplotlib"]
    for mod in required:
        try:
            __import__(mod)
            report(PASS, f"import {mod}")
        except ImportError as exc:
            report(FAIL, f"import {mod}", f"{exc}. run: pip install -r requirements.txt")
    for mod in optional:
        try:
            __import__(mod)
            report(PASS, f"import {mod} (optional)")
        except ImportError:
            report(SKIP, f"import {mod} (optional)", "notebooks guard this import")


def check_inference() -> None:
    host = _env("VLLM_HOST")
    if not host:
        report(SKIP, "vLLM inference", "VLLM_HOST not set: classroom didn't enable inference")
        return
    model = _env("MODEL_NAME") or ((_env("MODEL_NAMES") or "").split(",")[0].strip() or None)
    if not model:
        report(FAIL, "vLLM inference", "VLLM_HOST set but no MODEL_NAME / MODEL_NAMES")
        return
    try:
        from openai import OpenAI
    except ImportError:
        report(FAIL, "vLLM inference", "openai not installed")
        return
    try:
        client = OpenAI(base_url=host, api_key=_env("VLLM_API_KEY") or "not-needed")
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
            temperature=0,
        )
        _ = resp.choices[0].message.content
        report(PASS, "vLLM inference", f"{host} model={model}")
    except Exception as exc:
        report(FAIL, "vLLM inference", f"{host} unreachable: {exc}")


def check_kubectl() -> None:
    kubeconfig = Path.home() / ".kube" / "config"
    if not kubeconfig.exists() or shutil.which("kubectl") is None:
        report(SKIP, "kubectl access", "no kubeconfig mounted: classroom didn't enable cluster access")
        return
    try:
        result = subprocess.run(
            ["kubectl", "get", "pods", "-o", "name"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception as exc:
        report(FAIL, "kubectl access", f"kubectl get pods failed: {exc}")
        return
    if result.returncode != 0:
        report(FAIL, "kubectl access", result.stderr.strip() or "kubectl get pods returned non-zero")
        return
    count = len([ln for ln in result.stdout.splitlines() if ln.strip()])
    report(PASS, "kubectl access", f"{count} pod(s) visible in your namespace")


def check_object_storage() -> None:
    bucket = _env("SESSION_BUCKET")
    have_keys = _env("AWS_ACCESS_KEY_ID") and _env("AWS_SECRET_ACCESS_KEY")
    if not bucket or not have_keys:
        report(SKIP, "object storage", "SESSION_BUCKET / AWS creds not set: classroom didn't enable it")
        return
    try:
        import boto3
    except ImportError:
        report(FAIL, "object storage", "boto3 not installed")
        return
    try:
        client = boto3.client(
            "s3",
            endpoint_url=_env("SESSION_ENDPOINT_URL"),
            region_name=_env("SESSION_REGION"),
            aws_access_key_id=_env("AWS_ACCESS_KEY_ID"),
            aws_secret_access_key=_env("AWS_SECRET_ACCESS_KEY"),
        )
        client.head_bucket(Bucket=bucket)
        report(PASS, "object storage", f"bucket '{bucket}' reachable")
    except Exception as exc:
        report(FAIL, "object storage", f"bucket '{bucket}' head failed: {exc}")


def main() -> int:
    print("akamai-workshop-platform: environment preflight")
    print("=" * 56)
    print("Python")
    check_python()
    check_imports()
    print("Capabilities")
    check_inference()
    check_kubectl()
    check_object_storage()
    print("=" * 56)
    if _hard_failure:
        print("Result: FAIL. Fix the FAIL items above. (SKIP is fine: your classroom")
        print("        didn't enable that capability.)")
        return 1
    print("Result: OK. Everything your classroom enabled is working.")
    print("        SKIP items are capabilities this classroom didn't turn on.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

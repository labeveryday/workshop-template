# akamai-workshop-platform workshop template

A clonable Jupyter workshop template for the **akamai-workshop-platform**.

## What this is

It serves two purposes:

1. **A starter you fork.** Build your own hands-on workshop on top of it. Drop in your
   lesson notebooks, push to your repo, point the platform at it.
2. **A platform acceptance and security harness.** Notebooks `00` to `03` prove, from the
   student's seat, that the classroom delivered a working and **isolated** environment:
   inference reaches your model, metrics scrape, `kubectl` (if enabled) sees only your
   namespace, and your session bucket is yours alone.

The same template runs in a stripped-down shared classroom (no kubectl, no bucket)
and in a full "own your inference" classroom (dedicated vLLM, scoped kubeconfig,
private Object Storage bucket). It self-skips anything your classroom did not enable.

## For students

1. Open **`00_start_here.ipynb`** and run it top to bottom.
2. Continue through the notebooks **in order** (`01`, `02`, `03`, and so on).
3. If a lab says it is skipping, that is expected. Notebooks **self-skip** any lab your
   classroom did not turn on, and tell you what it would have done. Nothing errors.

Everything is cloned into `~/workshop`. Your model, metrics, cluster view, and storage are
all reached through the shared `wskit` helper, so you never hand-edit endpoints.

## For instructors: use this template

1. **Fork** this repo.
2. (Optional) Replace the `0X` lesson notebooks with your own, but **keep `00` to `03`** as
   your smoke and security check. They are how you know the classroom provisioned correctly.
3. Add your dependencies to `requirements.txt` (the platform installs it at pod startup).
4. **Push** to your repo.
5. In the platform's deploy config, set `content_repo` to your fork's git URL and
   `editor: jupyter`.
6. Deploy a **1-student classroom** to test, open JupyterLab, and run the notebooks.

## The platform contract

The platform injects these environment variables into each pod. **Any may be absent**, so
code defensively against all of them (`wskit` already does).

| Variable | Meaning |
|---|---|
| `VLLM_HOST` | OpenAI-compatible base URL, e.g. `http://vllm:8000/v1`. The model endpoint. |
| `MODEL_NAME` | The model id to send as `"model"`. |
| `MODEL_NAMES` | Comma-separated list when multiple models are routed (else `== MODEL_NAME`). |
| `VLLM_API_KEY` | Bearer key for `Authorization`; often the literal `not-needed`. |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | S3 creds (object storage only), scoped to your bucket. |
| `SESSION_BUCKET` | Your **own** Akamai Object Storage bucket (object storage only). |
| `SESSION_ENDPOINT_URL` / `SESSION_REGION` | S3-compatible endpoint and region for that bucket. |
| `~/.kube/config` (mounted file) | A scoped kubeconfig (cluster access only). `kubectl` is on PATH; its context and token are RBAC-scoped to **your** namespace. |

**File conventions the platform expects:**

- `requirements.txt` at the repo root is **auto-installed** at pod startup.
- `capacity-prompts.txt` feeds the capacity-test "workshop" profile.
- Everything in the repo is cloned into `~/workshop`.

**Inference:** use the `openai` client (>= 1.x) with `base_url=VLLM_HOST` and
`api_key=VLLM_API_KEY or "not-needed"` (Chat Completions).

**Metrics:** vLLM serves Prometheus text at the server **root**, not under `/v1`. Strip a
trailing `/v1` from `VLLM_HOST` and append `/metrics`. Useful series:
`vllm:num_requests_waiting` (queue/capacity), `vllm:kv_cache_usage_perc` (approaching 1.0
means preemption is imminent), `vllm:num_preemptions_total` (the clearest signal of KV
pressure), `vllm:time_to_first_token_seconds`, `vllm:e2e_request_latency_seconds`.

## Capability gating

Near the top of every lab, call `wskit.capabilities()`, which returns a dict of booleans:

```python
import wskit
caps = wskit.capabilities()
# {'inference': ..., 'metrics': ..., 'kubectl': ..., 'object_storage': ..., 'dedicated_vllm': ...}
wskit.banner("kubectl")   # prints an enabled or "skipping" header
```

If a lab's required capability is missing, it prints a clear "this lab requires X, which
this classroom didn't enable, skipping" and **does not error**. That is how one template
runs in every configuration. Notebooks import and use `wskit` rather than re-deriving env
logic. Use its names verbatim: `capabilities()`, `model_client()`, `model_name()`,
`metrics_url()`, `s3_client()`, `my_namespace()`, `banner()`.

## Local sanity check

Before (or instead of) the platform, run the preflight from a shell:

```bash
python verify_env.py
```

It prints **PASS / SKIP / FAIL** for the Python version, required imports, vLLM reachability
(a 1-token completion), `kubectl get pods`, and an Object Storage bucket head. It exits
non-zero only on a **hard** failure (for example a missing dependency or a broken-but-claimed
capability). Capabilities your classroom legitimately did not enable are **SKIP**, not FAIL.

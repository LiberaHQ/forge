# Ancore

My own model customization platform (train, eval, serve open models on rented GPUs).
Phase 1 (prove the loop by hand) is done. Phase 2 (train from the CLI) is in progress: 2.1 and 2.2 are built.

```
api/                          control plane: FastAPI + Postgres (ancore_api)
  ancore_api/models.py         Org, User, ApiKey, Project, Secret, Dataset, Run, Checkpoint, RunEvent
  ancore_api/routers/          REST endpoints, all behind API-key auth and scoped to your org
  migrations/                 Alembic migrations
  tests/                      pytest against a real Postgres (forge_test)
worker/                       job runner: trains queued runs on your GPU machine over SSH
cli/                          the `ancore` command: login, project, secrets, datasets, train
sdk/                          ancore_sdk: Agent, Environment, Grader, SimulatedUser, Trace for evals
examples/math/                worked eval example (ancore.yaml, classes, 30 tasks)
web/                          Next.js console: projects, runs (live logs), datasets, secrets
trainer/                      GPU-side code (installed on the GPU box, not in the laptop env)
  ancore_trainer/
    spec.py                   JSON run spec (the platform will store this on each Run)
    data.py                   dataset loading; same held-out split for train and eval
    models.py                 model loading for old GPUs (fp16, optional 4-bit)
    sft.py                    LoRA / QLoRA fine-tuning  -> adapter + metrics.jsonl
    compare.py                base vs tuned on 30 held-out questions -> compare.jsonl
    serve.py                  OpenAI-compatible server (transformers, no vLLM)
    upload_hf.py              push the adapter to a private Hugging Face repo
    check_env.py              GPU / library sanity check
  configs/                    run specs (0.6B default, 1.7B option)
  scripts/                    setup, sync, tunnel, pull, client test
```

## Run the control plane on your laptop (Phase 2)

Needs uv, Postgres 16 and Redis. On this Mac they run as Homebrew services
(`brew services start postgresql@16 redis`); `docker compose up -d` works too if you install Docker.

```bash
uv sync
```

```bash
createdb Ancore && createdb forge_test
```

```bash
cp .env.example .env
```

Put a master key in `.env` (`ANCORE_MASTER_KEY=`) from:

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```bash
uv run alembic -c api/alembic.ini upgrade head
```

```bash
uv run python -m ancore_api.seed --email you@example.com --org personal
```

Copy the printed key into `.env` as `ANCORE_API_KEY=`, then start the API (port 8800, because Vast's ssh line uses 8080):

```bash
uv run uvicorn ancore_api.main:app --port 8800 --reload
```

In another terminal:

```bash
set -a; . ./.env; set +a; uv run ancore health && uv run ancore whoami
```

```bash
curl -s -X POST localhost:8800/v1/projects -H "Authorization: Bearer $ANCORE_API_KEY" -H 'Content-Type: application/json' -d '{"name":"writing"}'
```

Use the CLI (activate the env once per terminal with `source .venv/bin/activate`, or prefix with `uv run`):

```bash
ancore login
```

```bash
ancore project init writing
```

```bash
ancore datasets upload trainer/data/wp_train.jsonl --name wp
```

```bash
ancore train run --model Qwen/Qwen3-0.6B --train-dataset wp --config trainer/configs/sft_qwen3_0.6b_wp.json
```

```bash
ancore train list
```

```bash
ancore train logs <run> -f
```

Uploads are checked line by line on your laptop and again on the server, which marks the dataset ready with its row count (or failed with the first bad line). `ancore datasets preview wp` shows the first rows.  `ancore secrets put --key HF_TOKEN` asks for the value hidden.
Run ids can be shortened to the 8 characters the tables show. Repeat `--set` for each field (`--set max_steps=20 --set save_steps=10`).

**Training on the GPU (worker).** Put the machine's SSH details in `.env` (`ANCORE_GPU_SSH_HOST`, `ANCORE_GPU_SSH_PORT`,
price and limits; see `.env.example`), then leave the worker running in its own terminal:

```bash
uv run python -m ancore_worker
```

It takes queued runs one at a time: copies the trainer code and the dataset to the machine (installing libraries on a
fresh box), starts training, streams loss and checkpoints into the run's logs, stops the process if you
`ancore train stop` it or it passes the time or cost limit, and finally copies the adapter into storage
(`runs/<run-id>/adapter/`) and marks the run succeeded or failed. It never rents or destroys machines: start and
stop the Vast instance yourself. `--once` handles a single run and exits.

**Evals (Phase 3.1).** Subclass `Agent`, `Environment` and `Grader` from `ancore_sdk`, register them in a `ancore.yaml`,
and run them against any OpenAI-compatible endpoint (the trainer's `serve.py` through the SSH tunnel, vLLM, OpenAI):

```bash
uv run ancore eval local --project examples/math/ancore.yaml --agent math --env math --grader math --dataset examples/math/tasks.jsonl --base-url http://localhost:8000/v1 --model Qwen/Qwen3-0.6B
```

It prints the mean score, pass rate and the tasks that failed with the grader's reason, and writes one trace per task
(every message, model call, score and error) to `traces.jsonl`. A grader that crashes scores 0 with its error in the
trace; the eval keeps going.

**Evals on the platform (Phase 3.3).** From the folder with your `ancore.yaml`:

```bash
ancore datasets upload tasks.jsonl --name math --kind eval
```

```bash
ancore eval run --agent math --env math --grader math --dataset math --model Qwen/Qwen3-0.6B
```

```bash
ancore eval run --agent math --env math --grader math --dataset math --run <training-run>
```

The CLI packs the folder (code only, no `.env*`, files over 20 MB skipped) into a tarball named by its hash and uploads
it once. The worker serves the model (or the run's final checkpoint) on the GPU, then runs your classes in a separate
process on your laptop that gets no `ANCORE_*` settings or other secrets, with a time limit per task. Scores land in
Postgres, traces in storage: `ancore eval list`, `ancore eval scores <id> --failed`, `ancore eval trace <id> <task>`, or
the run page and Compare page in the console. `ancore train run ... --eval-dataset math --agent math --env math
--grader math` queues an eval of the final checkpoint automatically.

**GRPO (Phase 3.4).** `ancore train run --method grpo --model Qwen/Qwen3-0.6B --train-dataset math-train --env math
--grader math` trains with your Grader's score as the reward (single-turn: `Environment.reset(task)` is the prompt).
Logs show reward and answer length per step. On the 6 GB card keep it small (`--set max_steps=12 --set
max_completion_length=200`); it is meant for the 24 GB+ machine.

**Deploy (Phase 4).**

```bash
ancore checkpoints promote --run <training-run>
```

```bash
ancore inference deploy --name story-model --run <training-run>
```

Then switch serving on from the console (**Inference → Start serving**) or with `ancore serving start`. The worker
then keeps one model server on the GPU, loads each deployment's adapter, unloads deleted ones and restarts the server
if it dies. Because one small GPU can't train and serve at once, serving pauses by itself while a training, eval or
promote job runs and resumes when it ends (deployments answer 503 with `Retry-After` meanwhile). `ancore serving stop`
or **Stop serving** turns it off. (`uv run python -m ancore_worker.serving` still runs the manager on its own, for
machines where a separate process makes sense; don't run both.)

Call it like any OpenAI model, with your Ancore API key, as `<project>/<deployment>`:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8800/v1", api_key="<ANCORE_API_KEY>")
print(
    client.chat.completions.create(model="writing/story-model", messages=[{"role": "user", "content": "Hello"}])
    .choices[0]
    .message.content
)
```

Requests before a deployment is ready get HTTP 503 with `Retry-After`. Usage (requests, tokens in and out, errors) is
counted per deployment per day (`ancore inference get story-model`, or the console's Deployments tab). Every response
carries an `X-Ancore-Trace-Id` header. The gateway is part of the Ancore API instead of LiteLLM: one less service to run.
On this GPU the server is the trainer's `serve.py` (one request at a time); on a newer GPU vLLM exposes the same
`/v1/load_lora_adapter` endpoints the manager uses.

**Sign in with Google.** Set `ANCORE_GOOGLE_CLIENT_ID` / `ANCORE_GOOGLE_CLIENT_SECRET` (an OAuth client of type "Web
application" with redirect URI `http://localhost:8800/v1/auth/google/callback`) and list who may sign in in
`ANCORE_ALLOWED_EMAILS`. The console's login page then shows **Continue with Google**; new accounts join
`ANCORE_DEFAULT_ORG`, sessions last 7 days and **Log out** ends them. API keys still work for the CLI, scripts and the
"Use an API key instead" link.

**Coding agents.** Point Claude Code or Cursor at `http://localhost:3000/agents.md` ("Fetch
http://localhost:3000/agents.md and follow it"): it checks the API, signs in the CLI, connects the
read-only MCP server and explains the everyday commands.

**Playground.** Try any ready deployment or router with your Ancore key: the console's **Playground** (top bar, or
**Try it** on a deployment) streams answers, can send the same prompt to two models side by side, shows latency, time
to first token, tokens, which deployment a router picked and the trace id, and gives the same request as Python and
curl. From the terminal:

```bash
ancore inference chat story-model "Write a two-line poem about rain."
```

**Routers (Phase 5.1).** One stable model name over several deployments:

```bash
ancore routers create --name chat --target story-v1=90 --target story-v2=10 --rate-limit 60
```

Clients call `<project>/chat`; each request goes to a ready deployment by weight (the `X-Ancore-Routed-To` header says
which). `ancore routers update chat --target story-v1=50 --target story-v2=50` shifts traffic for a gradual rollout.
`--shadow story-v2 --shadow-fraction 0.1` copies 10% of requests to a deployment and throws its answers away (to test
it on real traffic). `--rate-limit` caps requests per minute per API key in Redis; over the cap the gateway answers 429
with `Retry-After`.

**MCP server (Phase 5.5).** `ancore mcp install` prints the command that adds a read-only Ancore MCP server to Claude
Code (`--run` runs it). Agents can then list projects, runs, logs, metrics, eval scores and traces, compare two evals,
and read deployments, versions, usage, routers, workflows, collections, code versions and billing. It cannot start, change or delete anything.

**Workflows.** One YAML runs the whole loop: train, evaluate, check a gate (a minimum score, or beat a baseline),
wait for your approval, promote, deploy. Step outputs feed later steps (`{{steps.train.checkpoint_id}}`); webhooks
fire on start, each step, success and failure; `ancore workflow retry` reruns a failed workflow and reuses the steps that
already finished. Example: `examples/stories/workflow.yaml`.

```bash
cd examples/stories && ancore workflow run workflow.yaml -f
ancore workflow approve <id>
```

**More training.** Warm start from a checkpoint (`--from-checkpoint`) or a Hugging Face LoRA adapter (`--from-hf`,
private repos with `--secret HF_TOKEN`); `ancore train continue <run> --steps 50`; dataset mixtures (`--mix name:N`,
or `mixture: proportional` with weights) and curriculum order (`--in-order`); LR schedules; held-out loss every N
steps; `--keep-checkpoints N` stores step checkpoints and evaluates each one; `--tensorboard`. GRPO adds loss variants
(`grpo`, `dr_grpo`, `bnpo`, `dapo`), GSPO, clip bounds, dropping truncated answers, a probe filter that drops prompts
the model always or never solves, group grading and length-penalty graders. OPSD (`--method opsd`) trains the model to
answer as if it had a hint (online reverse-KL self-distillation, or offline hinted answers); decision models
(`--method decision --labels yes,no`) are small classifiers served at `/v1/decide`.

**More evals.** `--num-samples` (pass@k), retries, `--on-error raise`, several eval sets in one job, `--hinter` to
measure what a hint is worth, structured judges (`ancore judge run`) that label traces, trace download, and spans and
annotations from your own code (`ancore_sdk.tracing`). Harnesses bundle agent + environment + grader by name; tool-using
agents (`@tool`, `ToolAgent`), sandboxes, task files (`blob:<sha256>`), subagents and orchestrators are in
`examples/agentic`. `ancore_sdk.remote` runs an environment and grader on your own servers (bring your own harness).

**Serving extras.** Deployment versions swap a checkpoint without downtime (`ancore inference update <n> --run <run>`,
`--rollback 1`); decision routers send each request to a deployment chosen by a decision model (train it on your traffic
with `ancore datasets from-conversations --as-decision`); `/v1/messages` serves Anthropic-format clients.

**Organizing and cost.** Data pipelines (`ancore pipelines run`), collections, run tags, code versions (`ancore project
push/pull/versions`), org-wide secrets, and `ancore billing` (GPU cost estimates and inference usage).
`ANCORE_MONTHLY_BUDGET_USD` stops new GPU runs once the month's estimate reaches it.

**Signing in.** An API key is required. New people use **Request an API key** on the sign-in page; an admin approves
them (their own workspace, or your org with a role) and they collect their key once. Google/SSO buttons only show with
`ANCORE_LOGIN_SSO=true`.

**Teams and where things run.** Roles (owner, admin, member, viewer: viewers can call models but change nothing),
invites (`ancore org invite a@b.com --role viewer`), personal API keys (`ancore org new-key laptop`), single sign-on with
any OpenID Connect provider (`ANCORE_OIDC_ISSUER`, `ANCORE_OIDC_CLIENT_ID`, `ANCORE_OIDC_CLIENT_SECRET`, callback
`<api>/v1/auth/oidc/callback`), SCIM user provisioning at `<api>/scim/v2` (`ANCORE_SCIM_TOKEN`), and an org-wide zero
data retention default (`ancore org zdr-default --on`). More GPU machines: `ancore compute add big --ssh root@host:port`,
start `uv run python -m ancore_worker --compute big`, and send a project there with `ancore project settings --compute
big`. Hosted harnesses: `ancore harnesses create mine --env E --grader G` runs your environment and grader as a service
at `<api>/v1/harnesses/<id>/h` (use it from anywhere with `ancore_sdk.remote` and your Ancore key). Base models deploy
without training: `ancore inference deploy --name base --model Qwen/Qwen3-0.6B`. Monthly statements:
`ancore billing statement 2026-11 --csv nov.csv` (token prices: `ANCORE_PRICE_INPUT_PER_MTOK_USD`,
`ANCORE_PRICE_OUTPUT_PER_MTOK_USD`). Workflow `check` steps poll your own function (`checks:` in ancore.yaml) and gates
can check any step output (`gate: {field: result.rows, min: 500}`). GRPO adds `entropy_bonus`,
`top_entropy_quantile`, `generation_batch_size`, `steps_per_generation`; OPSD adds `one_step` and `eval` modes;
`ancore train tensorboard <run> -f` follows a run live. Gateway trace ids also come from `traceparent` or `X-Trace-Id`.

**Storage.** Datasets live in `./.forge-data/` (git-ignored) by default. Clients never get storage credentials, only
one-hour signed links. To move to Cloudflare R2, set `ANCORE_STORAGE_BACKEND=s3` and the `ANCORE_S3_*` values in `.env`
(see `.env.example`); for browser uploads also add a CORS rule on the bucket allowing PUT from your console's origin.

Web console (another terminal): `cd web && npm install && npm run dev`, then open http://localhost:3000 (homepage; the console is at /projects) and log in with your `ANCORE_API_KEY`.

Interactive API docs: http://localhost:8800/docs. Tests and lint:

```bash
uv run pytest -q && uv run ruff check .
```

## Why it looks like this on a GTX 1660 Super

| Limit | What the code does |
|---|---|
| 6 GB VRAM | Qwen3-0.6B (1.7B optional), QLoRA 4-bit NF4, batch 2 x 8 accumulation, gradient checkpointing, 768-token sequences |
| No bf16, no tensor cores | fp16 everywhere; `precision=fp32` fallback if the loss goes NaN |
| vLLM needs newer GPUs | `serve.py` is a small FastAPI server on plain transformers that serves the base model and the adapter under two names, like vLLM's `--enable-lora` |
| 16 GB disk | torch is never reinstalled, pip runs with no cache, only the final adapter is saved |

GRPO (prompt 1.4) is left for the 24 GB machine: on 6 GB it would mostly prove patience.

## Run Phase 1 on the Vast machine

### 0. Connect (one time)

1. Make an SSH key if you have none: `ssh-keygen -t ed25519`, then paste the contents of
   `~/.ssh/id_ed25519.pub` into Vast **Account > Keys** (it's a public key, safe to paste there).
2. On the instance card click **Connect** (the `>_` button). Copy the "Direct ssh connect" line.
   It looks like `ssh -p 41234 root@<ip> -L 8080:localhost:8080`.
3. In your laptop terminal set the two values from that line:

```bash
export ANCORE_GPU_HOST=<ip> ANCORE_GPU_PORT=<port>
```

```bash
ssh -p $ANCORE_GPU_PORT root@$ANCORE_GPU_HOST nvidia-smi
```

No SSH? Use Jupyter instead: on the laptop run `tar czf trainer.tgz trainer`, upload it in the
Jupyter file browser, open **New > Terminal**, and run `tar xzf trainer.tgz`. Every command
below then runs in that Jupyter terminal, and you download `outputs/` through the file browser.

### 1. Copy the code and set up (about 5 minutes)

```bash
bash trainer/scripts/sync_to_gpu.sh
```

Then on the GPU box (`ssh -p $ANCORE_GPU_PORT root@$ANCORE_GPU_HOST`):

```bash
cd /workspace/forge/trainer && bash scripts/setup_gpu.sh
```

Expect `GPU: NVIDIA GeForce GTX 1660 SUPER | 6.2 GB | compute 7.5`, `bf16 supported: False`,
`fp16 matmul OK | bitsandbytes 4-bit OK` and finally `ALL GOOD`.
If `/workspace` doesn't exist on your image, set `export ANCORE_REMOTE_DIR=/root/forge` before syncing.

### 2. Fine-tune (smoke test first, then the real run)

```bash
python -m ancore_trainer.sft --config configs/sft_qwen3_0.6b.json --set max_steps=10 logging_steps=2
```

```bash
nohup python -m ancore_trainer.sft --config configs/sft_qwen3_0.6b.json > sft.log 2>&1 &
tail -f sft.log
```

The real run is ~125 optimizer steps on 2,000 `no_robots` chats. My guess is 20 to 40 minutes on
this card. Healthy loss starts around 2 to 2.5 and settles near 1.5 to 1.9; it should drift down,
not jump around or hit 0. `nohup` keeps it running if your SSH drops.
Check: `outputs/sft-qwen3-0.6b/adapter/adapter_model.safetensors` exists and `summary.json`
shows `last_loss` below `first_loss`.

If you see out-of-memory, add `--set max_seq_length=512`. If loss shows `nan`, add `--set precision=fp32`.

### 3. Before-and-after test (about 5 to 10 minutes)

```bash
python -m ancore_trainer.compare --config configs/sft_qwen3_0.6b.json
```

Check: `outputs/sft-qwen3-0.6b/compare.jsonl` has 30 rows with `base` and `tuned` answers.
The summary prints a token-overlap score against the human reference answers and the average
answer length. Expect the tuned model's length and style to move toward the references;
don't expect a 0.6B model to get smart.

### 4. Serve it with an OpenAI-style API

On the GPU box:

```bash
python -m ancore_trainer.serve --base Qwen/Qwen3-0.6B --adapter outputs/sft-qwen3-0.6b/adapter --name my-first-model
```

On your laptop, in a second terminal:

```bash
bash trainer/scripts/tunnel.sh
```

Then in a third:

```bash
curl -s localhost:8000/v1/chat/completions -H 'Content-Type: application/json' -d '{"model":"my-first-model","messages":[{"role":"user","content":"Give me three tips for a first 5k run."}],"max_tokens":200}'
```

```bash
pip install openai && python trainer/scripts/client_test.py
```

Phase 1 gate: the curl returns an answer from `my-first-model`. Ask for `"model":"Qwen/Qwen3-0.6B"`
to get the untouched base from the same server.

### 5. Save it, then stop the instance

```bash
bash trainer/scripts/pull_from_gpu.sh
```

That copies the adapter, metrics and compare results into `artifacts/sft-qwen3-0.6b/` on your laptop.
Optionally also push to a private Hugging Face repo from the GPU box (type the token into the
`hf auth login` prompt there, never into a chat or a file in this repo):

```bash
hf auth login
```

```bash
python -m ancore_trainer.upload_hf outputs/sft-qwen3-0.6b/adapter <your-hf-username>/my-first-model
```

**Then stop the instance in the Vast console.** Stopped instances still bill a little for disk;
destroy it once the adapter is safely on your laptop.

## Moving to a 24 GB+ GPU later

Same code, bigger spec: `--set model=Qwen/Qwen3-4B per_device_batch_size=4 grad_accum_steps=4 max_seq_length=2048`.
On Ampere or newer, vLLM replaces `serve.py` and bf16 replaces fp16 (that switch comes with Phase 2).

## Phase 1 result (2026-11-26, GTX 1660 Super on Vast.ai)

Gate passed: `my-first-model` answered curl and the OpenAI SDK (plain and streaming) through an SSH tunnel.

| | |
|---|---|
| Run | Qwen3-0.6B, LoRA r16 (plain fp16, no 4-bit), 2,000 `wp` stories, 1 epoch, 125 steps |
| Time / cost | 56 min training + 7 min compare, about $0.07 of GPU |
| Loss | 4.02 → 3.05, peak GPU memory 4.6 GB |
| Compare (30 held-out prompts) | tuned answers average 112 words (references 129, base 216); no more markdown titles; word-overlap score 0.22 vs base 0.24 (a weak metric for stories) |
| Weakness | the tuned 0.6B model repeats itself; expect better from a bigger model and complete (not truncated) stories |

Results live in `artifacts/sft-qwen3-0.6b-wp/` (adapter, metrics, compare.jsonl, logs; git-ignored).

Manual steps, which Phase 2 automates: rent GPU, copy code over SSH, install libraries, convert the dataset, train, compare, start the server, open a tunnel, copy the adapter back, stop the GPU.

Lessons from this card:
- TRL casts QLoRA adapters to bf16; on Turing with fp16 that crashes the grad scaler, so `sft.py` casts them back to fp32.
- QLoRA used only 1.2 GB; plain LoRA without gradient checkpointing was ~25% faster here.
- Training checkpoints every 25 steps and resumes automatically, so a stopped instance loses little.

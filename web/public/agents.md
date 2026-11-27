# forge: instructions for coding agents

You are helping someone use **forge**, a self-hosted platform to fine-tune, evaluate and serve open
models on rented GPUs. Follow these steps in order, and ask the person before anything that costs money
(renting GPUs, starting runs) or that changes their machine's settings.

## 1. Check the platform is up

```bash
curl -s http://localhost:8800/health
```

`{"status":"ok"}` means the API is running. If not, the person starts it from the repo root with
`uv run uvicorn forge_api.main:app --port 8800`. The console is at http://localhost:3000.

## 2. Sign in to the CLI

From the repo root, run `source .venv/bin/activate` (or prefix commands with `uv run`), then `forge login`.
The person pastes their API key into the hidden prompt. **Never ask for keys, tokens or secrets in chat,
and never write them into files that git tracks.** API keys belong in `.env` (git-ignored) or
`~/.forge/config.json`; tokens a run needs go in `forge secrets put --key NAME` (asks for the value hidden).

## 3. Connect the read-only MCP server

```bash
forge mcp install
```

That prints the `claude mcp add ...` command to run; restart your agent afterwards. The MCP tools can list
projects, datasets, runs, logs, metrics, eval scores and traces, compare evals, and read deployments,
versions, usage, routers, workflows, collections, code versions and billing. They cannot change anything; use the CLI for actions.

## 4. The everyday loop

| Goal | Command |
|---|---|
| Pick a project | `forge project init <name>` · save code versions with `forge project push -m "..."` |
| Upload data | `forge datasets upload data.jsonl --name <ds> [--kind eval]` · task files: `forge blobs upload f.csv` |
| Make data with Python | `forge pipelines run <pipeline> --output <ds> [--input <ds>] [--param k=v]` |
| Train | `forge train run --model Qwen/Qwen3-0.6B --train-dataset <ds> [--method sft\|grpo\|distill\|opsd\|decision]` |
| Training options | `--mix other:200 --in-order --from-checkpoint <id> --from-hf repo@rev --lr-schedule linear --eval-every 25 --keep-checkpoints 3 --tensorboard --secret HF_TOKEN` |
| GRPO options | `--set loss_type=dr_grpo gspo=true filter_truncated=true probe_samples=4 min_passrate=0.1 max_passrate=0.9` |
| Watch / more steps | `forge train logs <run> -f` · `forge train continue <run> --steps 50` · `forge train tensorboard <run>` |
| Evaluate | `forge eval run --harness H --dataset <ds> --run <training-run> [--num-samples 4] [--max-retries 2] [--sets more.yaml] [--hinter X]` |
| Regrade / label / resume | `forge grade run --grader G --run <eval>` · `forge judge run --judge J --run <eval>` · `forge eval resume <eval>` |
| Traces | `forge traces download <eval> [--failed-only]` |
| Deploy | `forge checkpoints promote --run <run>` then `forge inference deploy --name <n> --run <run>` |
| New version, no downtime | `forge inference update <n> --run <run>` · `forge inference update <n> --rollback 1` |
| Serve | `forge serving start` (the worker pauses serving while a job uses the GPU) |
| Try it | `forge inference chat <n> "hello"` · decision models: `forge inference decide <project>/<n> "text"` |
| Whole pipeline at once | `forge workflow run workflow.yaml -f` (train → eval → gate → approval → promote → deploy), `forge workflow approve <id>` |
| Improve | `forge inference online-eval <n> --grader G`, then `forge datasets from-conversations --name <ds> --min-score 1` |
| Route by difficulty | `forge datasets from-conversations --as-decision ...`, train `--method decision --labels a,b`, then `forge routers create --decision-model <dm> --label-target a=<dep> ...` |
| Organize / cost | `forge collections create/add/show` · `forge train tag <run> --add x` · `forge billing` · `forge billing statement` |
| Team | `forge org members` · `forge org invite a@b.com --role viewer` · `forge org new-key laptop` |
| Where it runs | `forge compute add big --ssh root@host:port` then `forge project settings --compute big` · `forge harnesses create mine --env E --grader G` |
| Base model | `forge inference deploy --name base --model Qwen/Qwen3-0.6B` |

Evals and graders live in a project folder with a `forge.yaml` that registers `Agent`, `Environment`, `Grader`,
`SimulatedUser`, `Orchestrator`, `Judge`, `Hinter` classes and `pipelines`, plus `harnesses` that bundle
agent + env + grader by name (see `examples/math`, `examples/stories`, `examples/agentic`). Tools are Environment
methods marked `@tool` (`forge_sdk.tools`, used by `ToolAgent`); `forge_sdk.sandbox.Sandbox` runs commands;
`forge_sdk.remote` connects an environment and grader hosted on your own servers. Python scripts can use
`from forge_sdk import Client`.

The gateway speaks OpenAI (`/v1/chat/completions`, tools included) and Anthropic (`/v1/messages`, x-api-key).

## 5. Things to know

- The worker (`uv run python -m forge_worker`) must be running for anything to happen on the GPU.
- Small GPUs can't train and serve at once: serving pauses during jobs and resumes after.
- Stopping a run in the console or with `forge train stop` also stops its process on the GPU.
- The person rents and stops GPU machines themselves; remind them to stop instances when done.
- `FORGE_MONTHLY_BUDGET_USD` in `.env` stops new GPU runs once the month's cost estimate reaches it.
- Org-wide secrets: `forge secrets put-org --key NAME`; a project secret with the same name wins.

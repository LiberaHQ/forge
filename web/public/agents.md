# ancore: instructions for coding agents

You are helping someone use **ancore**, a self-hosted platform to fine-tune, evaluate and serve open
models on rented GPUs. Follow these steps in order, and ask the person before anything that costs money
(renting GPUs, starting runs) or that changes their machine's settings.

## 1. Check the platform is up

```bash
curl -s http://localhost:8800/health
```

`{"status":"ok"}` means the API is running. If not, the person starts it from the repo root with
`uv run uvicorn ancore_api.main:app --port 8800`. The console is at http://localhost:3000.

## 2. Sign in to the CLI

From the repo root, run `source .venv/bin/activate` (or prefix commands with `uv run`), then `ancore login`.
The person pastes their API key into the hidden prompt. **Never ask for keys, tokens or secrets in chat,
and never write them into files that git tracks.** API keys belong in `.env` (git-ignored) or
`~/.ancore/config.json`; tokens a run needs go in `ancore secrets put --key NAME` (asks for the value hidden).

## 3. Connect the read-only MCP server

```bash
ancore mcp install
```

That prints the `claude mcp add ...` command to run; restart your agent afterwards. The MCP tools can list
projects, datasets, runs, logs, metrics, eval scores and traces, compare evals, and read deployments,
versions, usage, routers, workflows, collections, code versions and billing. They cannot change anything; use the CLI for actions.

## 4. The everyday loop

| Goal | Command |
|---|---|
| Pick a project | `ancore project init <name>` · save code versions with `ancore project push -m "..."` |
| Upload data | `ancore datasets upload data.jsonl --name <ds> [--kind eval]` · task files: `ancore blobs upload f.csv` |
| Make data with Python | `ancore pipelines run <pipeline> --output <ds> [--input <ds>] [--param k=v]` |
| Train | `ancore train run --model Qwen/Qwen3-0.6B --train-dataset <ds> [--method sft\|grpo\|distill\|opsd\|decision]` |
| Training options | `--mix other:200 --in-order --from-checkpoint <id> --from-hf repo@rev --lr-schedule linear --eval-every 25 --keep-checkpoints 3 --tensorboard --secret HF_TOKEN` |
| GRPO options | `--set loss_type=dr_grpo gspo=true filter_truncated=true probe_samples=4 min_passrate=0.1 max_passrate=0.9` |
| Watch / more steps | `ancore train logs <run> -f` · `ancore train continue <run> --steps 50` · `ancore train tensorboard <run>` |
| Evaluate | `ancore eval run --harness H --dataset <ds> --run <training-run> [--num-samples 4] [--max-retries 2] [--sets more.yaml] [--hinter X]` |
| Regrade / label / resume | `ancore grade run --grader G --run <eval>` · `ancore judge run --judge J --run <eval>` · `ancore eval resume <eval>` |
| Traces | `ancore traces download <eval> [--failed-only]` |
| Deploy | `ancore checkpoints promote --run <run>` then `ancore inference deploy --name <n> --run <run>` |
| New version, no downtime | `ancore inference update <n> --run <run>` · `ancore inference update <n> --rollback 1` |
| Serve | `ancore serving start` (the worker pauses serving while a job uses the GPU) |
| Try it | `ancore inference chat <n> "hello"` · decision models: `ancore inference decide <project>/<n> "text"` |
| Whole pipeline at once | `ancore workflow run workflow.yaml -f` (train → eval → gate → approval → promote → deploy), `ancore workflow approve <id>` |
| Improve | `ancore inference online-eval <n> --grader G`, then `ancore datasets from-conversations --name <ds> --min-score 1` |
| Route by difficulty | `ancore datasets from-conversations --as-decision ...`, train `--method decision --labels a,b`, then `ancore routers create --decision-model <dm> --label-target a=<dep> ...` |
| Organize / cost | `ancore collections create/add/show` · `ancore train tag <run> --add x` · `ancore billing` · `ancore billing statement` |
| Team | `ancore org members` · `ancore org invite a@b.com --role viewer` · `ancore org new-key laptop` |
| Where it runs | `ancore compute add big --ssh root@host:port` then `ancore project settings --compute big` · `ancore harnesses create mine --env E --grader G` |
| Base model | `ancore inference deploy --name base --model Qwen/Qwen3-0.6B` |

Evals and graders live in a project folder with a `ancore.yaml` that registers `Agent`, `Environment`, `Grader`,
`SimulatedUser`, `Orchestrator`, `Judge`, `Hinter` classes and `pipelines`, plus `harnesses` that bundle
agent + env + grader by name (see `examples/math`, `examples/stories`, `examples/agentic`). Tools are Environment
methods marked `@tool` (`ancore_sdk.tools`, used by `ToolAgent`); `ancore_sdk.sandbox.Sandbox` runs commands;
`ancore_sdk.remote` connects an environment and grader hosted on your own servers. Python scripts can use
`from ancore_sdk import Client`.

The gateway speaks OpenAI (`/v1/chat/completions`, tools included) and Anthropic (`/v1/messages`, x-api-key).

## 5. Things to know

- The worker (`uv run python -m ancore_worker`) must be running for anything to happen on the GPU.
- Small GPUs can't train and serve at once: serving pauses during jobs and resumes after.
- Stopping a run in the console or with `ancore train stop` also stops its process on the GPU.
- The person rents and stops GPU machines themselves; remind them to stop instances when done.
- `ANCORE_MONTHLY_BUDGET_USD` in `.env` stops new GPU runs once the month's cost estimate reaches it.
- Org-wide secrets: `ancore secrets put-org --key NAME`; a project secret with the same name wins.

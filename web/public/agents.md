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
usage and routers. They cannot change anything; use the CLI for actions.

## 4. The everyday loop

| Goal | Command |
|---|---|
| Pick a project | `forge project init <name>` |
| Upload data | `forge datasets upload data.jsonl --name <ds> [--kind eval]` |
| Train | `forge train run --model Qwen/Qwen3-0.6B --train-dataset <ds> [--method sft\|grpo\|distill]` |
| Watch | `forge train logs <run> -f` |
| Evaluate | `forge eval run --agent A --env E --grader G --dataset <ds> --run <training-run>` (from the folder with `forge.yaml`) |
| Regrade / resume | `forge grade run --grader G --run <eval>` · `forge eval resume <eval>` |
| Deploy | `forge checkpoints promote --run <run>` then `forge inference deploy --name <n> --run <run>` |
| Serve | `forge serving start` (the worker pauses serving while a job uses the GPU) |
| Try it | `forge inference chat <n> "hello"` |
| Improve | `forge inference online-eval <n> --grader G`, then `forge datasets from-conversations --name <ds> --min-score 1` |

Evals and graders live in a project folder with a `forge.yaml` that registers `Agent`, `Environment` and
`Grader` classes from `forge_sdk` (see `examples/math` and `examples/stories`). Python scripts can use
`from forge_sdk import Client`.

## 5. Things to know

- The worker (`uv run python -m forge_worker`) must be running for anything to happen on the GPU.
- Small GPUs can't train and serve at once: serving pauses during jobs and resumes after.
- Stopping a run in the console or with `forge train stop` also stops its process on the GPU.
- The person rents and stops GPU machines themselves; remind them to stop instances when done.

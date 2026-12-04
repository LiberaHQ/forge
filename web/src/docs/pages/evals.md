# Evals
Score a model on your tasks with your own code.

An eval runs every task through three pieces you write, registered in [ancore.yaml](/docs/ancore-yaml):

- **Environment**: `reset(task)` gives the first observation; `step(action, trace)` returns the next one and whether it's done.
- **Agent**: `act(observation, trace)` usually makes one model call.
- **Grader**: `grade(trace, params)` returns `Grade(score 0..1, explanation)`.

Optionally a **simulated user** (multi-turn tasks) and an **orchestrator** (custom control flow). A **[harness](/docs/harnesses)** bundles them under one name.

```python
from ancore_sdk import Agent, Environment, Grade, Grader


class Math(Environment):
    def reset(self, task):
        return task["prompt"]

    def step(self, action, trace):
        return None, True


class Solver(Agent):
    def act(self, observation, trace):
        trace.add_message("user", observation)
        reply = self.model.chat(trace.messages, trace)
        trace.add_message("assistant", reply)
        return reply


class Exact(Grader):
    def grade(self, trace, params):
        ok = str(params["answer"]) in trace.last_assistant
        return Grade(1.0 if ok else 0.0, "right" if ok else "wrong")
```

## Run one

**From the console:**

Push your code once (`ancore project push` in the folder with ancore.yaml), then on the **Evals** page click **New eval**: pick a trained model (its final checkpoint) or a base model, the dataset of tasks, the code version, and the grader, environment and agent by name. Tick any secrets your code reads (an AI judge's key). The form sends `bundle: "version:latest"` (or `version:3`) and `run_id`; the API swaps in that version's code and the run's final checkpoint, and refuses names the version doesn't have.

**From the CLI:**

```bash
ancore eval local --harness math --dataset tasks.jsonl --base-url http://localhost:8000/v1 --model my-model   # on your machine
ancore eval run --harness math --dataset math --run <training-run>                                         # on the platform
```

On the platform the model is served on the GPU and your code runs in a separate process holding only the secrets you pass with `--secret`.

## Options

| Option | Default | What it does |
|---|---|---|
| `--num-samples` | 1 | Answers per task; reports pass@k |
| `--temperature` | 0 (0.7 with samples) | |
| `--max-retries` | 2 | Rerun episodes that errored |
| `--on-error` | record | `raise` stops at the first error |
| `--max-tokens`, `--pass-threshold`, `--limit`, `--concurrency` | | |
| `--sets more.yaml` | | Several eval sets against the same model in one job |
| `--hinter` | | Run without and with a hint ([OPSD](/docs/opsd)) |

## After it runs

On the eval's page, rate answers yourself with 👍 / 👎 next to the grader's score. The Scores card then shows how often you and the grader agree (both pass at 0.5 or more, or both fail) and the average gap, and marks answers where you disagree with ≠: a quick way to check a grader before you trust it, or before you use it as a GRPO reward. API: `PUT /v1/runs/{id}/scores/{task}/rating` with `{"score": 0..1, "note"}`, `GET /v1/runs/{id}/agreement`.

- `ancore eval resume <eval>` reruns only the tasks that errored.
- `ancore grade run --grader G --run <eval>` rescores saved traces without calling the model.
- `ancore judge run --judge J --run <eval>` labels them ([judges](/docs/judges)).
- `ancore traces download <eval>` saves every trace as JSONL.

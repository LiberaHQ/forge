# Evals
Score a model on your tasks with your own code.

An eval runs every task through three pieces you write, registered in [forge.yaml](/docs/forge-yaml):

- **Environment**: `reset(task)` gives the first observation; `step(action, trace)` returns the next one and whether it's done.
- **Agent**: `act(observation, trace)` usually makes one model call.
- **Grader**: `grade(trace, params)` returns `Grade(score 0..1, explanation)`.

Optionally a **simulated user** (multi-turn tasks) and an **orchestrator** (custom control flow). A **[harness](/docs/harnesses)** bundles them under one name.

```python
from forge_sdk import Agent, Environment, Grade, Grader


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

```bash
forge eval local --harness math --dataset tasks.jsonl --base-url http://localhost:8000/v1 --model my-model   # on your machine
forge eval run --harness math --dataset math --run <training-run>                                         # on the platform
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

- `forge eval resume <eval>` reruns only the tasks that errored.
- `forge grade run --grader G --run <eval>` rescores saved traces without calling the model.
- `forge judge run --judge J --run <eval>` labels them ([judges](/docs/judges)).
- `forge traces download <eval>` saves every trace as JSONL.

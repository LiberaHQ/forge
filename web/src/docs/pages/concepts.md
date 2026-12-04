# Core concepts
The handful of objects everything else is built from.

## Organization and projects

An **organization** holds members, org-wide secrets and settings. A **project** holds datasets, runs, deployments, routers, workflows and secrets. Models are addressed as `<project>/<name>`.

## Runs

A **run** is one job the worker executes. Its `kind` says what it does:

| Kind | Needs the GPU | What it does |
|---|---|---|
| `sft`, `grpo`, `distill`, `opsd`, `decision` | yes | Training; produces checkpoints |
| `eval` | yes | Serves a model and runs your eval code against it |
| `promote` | yes | Test-loads a checkpoint so it can be deployed |
| `grade`, `judge` | no | Rescores or labels an eval's saved traces |
| `pipeline` | no | Runs your Python to write a dataset |

Runs move through `queued → provisioning → running → succeeded | failed | cancelled`. Cancelling also stops the process on the GPU.

## Checkpoints and deployments

Training saves **checkpoints** (LoRA adapters). A checkpoint must be **promoted** (copied to a stable place and test-loaded) before a **deployment** can serve it. A deployment can also serve a base model as is. Deployments have **versions**: pointing one at a new checkpoint loads it next to the live one and switches traffic when it's ready.

## Your code

Evals, rewards, judges, hints, checks and pipelines are Python classes and functions in your own folder, registered by name in a [ancore.yaml](/docs/ancore-yaml). The platform packs that folder into a **code bundle** (stored once per unique content) and runs it in a separate process that only sees the secrets you name.

## Traces

Every eval episode is saved as a **trace**: the messages, tool calls, model calls, spans, score and explanation. Traces can be regraded, labeled by judges, downloaded, or turned into training data.

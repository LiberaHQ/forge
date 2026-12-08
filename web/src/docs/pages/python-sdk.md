# Python SDK
Drive Ancore from notebooks and scripts.

```python
from ancore_sdk import Client

fc = Client()  # ANCORE_API_URL / ANCORE_API_KEY, or your ancore login
ds = fc.datasets.create("stories", "math", kind="eval")
fc.datasets.add_tasks(ds, [{"id": "1", "prompt": "2+2?", "grader_params": {"answer": 4}}])

run = fc.train.run("stories", model="Qwen/Qwen3-0.6B", dataset="wp", spec={"max_steps": 50})
fc.runs.wait(run["id"])

ev = fc.eval.run(
    "stories",
    harness="math",
    dataset="math",
    model="Qwen/Qwen3-0.6B",
    project_file="examples/math/ancore.yaml",
    num_samples=4,
)
print(fc.runs.wait(ev["id"])["result"])

ck = fc.runs.checkpoints(run["id"])[-1]
fc.checkpoints.promote(ck["id"])
fc.inference.deploy("stories", "math-model", checkpoint_id=ck["id"])
print(fc.inference.chat("stories/math-model", "What is 17 * 3?"))
```

| Part | Methods |
|---|---|
| `projects` | `list`, `get`, `create` |
| `datasets` | `list`, `get`, `create`, `add_tasks`, `upload`, `preview` |
| `train` | `run` |
| `eval` | `run`, `regrade`, `resume`, `judge`, `traces` |
| `runs` | `get`, `list`, `logs`, `checkpoints`, `scores`, `stop`, `wait`, `continue_`, `files` |
| `checkpoints` | `get`, `promote`, `deploy_hf`, `attest` |
| `inference` | `list`, `deploy`, `update`, `versions`, `set_defaults`, `chat`, `conversations` |
| `workflows` | `run`, `get`, `list`, `approve`, `reject`, `cancel`, `wait` |

The same package holds the classes you subclass for evals (`Agent`, `Environment`, `Grader`, `SimulatedUser`, `Orchestrator`, `Judge`, `Hinter`) and helpers (`ancore_sdk.tools`, `sandbox`, `blobs`, `tracing`, `remote`, `judges`, `hinters`).

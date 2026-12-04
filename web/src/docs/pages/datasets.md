# Datasets
Training data and eval tasks, checked line by line before anything runs on them.

## Formats

Every dataset is JSONL: one JSON object per line.

| Use | Row |
|---|---|
| SFT | `{"messages": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}]}` or `{"prompt": "...", "completion": "..."}` |
| OPSD | `{"prompt": "...", "hint": "..."}` |
| Decision models | `{"input": "...", "label": "yes"}` or `{"input": "...", "probs": {"yes": 0.8, "no": 0.2}}` |
| Eval tasks | `{"prompt": "..."}`, `{"messages": [...]}` or `{"input": [...], "env_params": {...}, "grader_params": {...}}` |

Eval tasks may carry any extra fields (an `id`, the expected `answer`, a [task file](/docs/task-files)); your environment and grader receive them.

## Upload

```bash
ancore datasets upload data.jsonl --name wp                 # training data
ancore datasets upload tasks.jsonl --name math --kind eval   # eval tasks
ancore datasets preview wp
```

From Python:

```python
from ancore_sdk import Client

fc = Client()
ds = fc.datasets.create("stories", "math", kind="eval")
fc.datasets.add_tasks(ds, [{"id": "1", "prompt": "2+2?", "grader_params": {"answer": 4}}])
```

## From production traffic

```bash
ancore datasets from-conversations --name good-answers --deployment story-model --min-score 1
```

Turns logged conversations (optionally only those your [online eval](/docs/online-evals) scored well) into a training set. With `--as-decision` each row becomes `{"input", "label": <deployment>}`, training data for a [decision router](/docs/routers).

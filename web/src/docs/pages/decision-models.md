# Decision models
Small classifiers on a chat model: yes/no, a category, the cheapest model that can handle a request.

```bash
ancore train run --method decision --model Qwen/Qwen3-0.6B --train-dataset story-or-math --labels story,math \
  --set max_steps=50 eval_every=10
```

Rows are `{"input": "...", "label": "story"}` or target probabilities `{"input": "...", "probs": {"story": 0.7, "math": 0.3}}`. Training reports held-out accuracy before and after. Labels must start with different tokens.

## Use one

Deploy it like any checkpoint, then:

```bash
ancore inference decide stories/topic "What is 17 times 3?"
# math  story 0.002  math 0.998
```

```http
POST /v1/decide
{"model": "stories/topic", "input": "What is 17 times 3?"}
```

Decision models power [decision graders](/docs/graders#decision-grader) and [decision routers](/docs/routers#decision-routers).

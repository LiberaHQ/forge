# Routers
One stable model name in front of several deployments.

```bash
ancore routers create --name chat --target story-v1=90 --target story-v2=10 --rate-limit 60
ancore routers update chat --target story-v1=50 --target story-v2=50
```

Clients call `<project>/chat`; each request goes to a ready deployment by weight.

| Option | What it does |
|---|---|
| Weights | Gradual rollouts and A/B tests |
| `--shadow story-v3 --shadow-fraction 0.1` | Copies 10% of requests to a deployment and discards its answers, to test it on real traffic |
| `--rate-limit 60` | Requests per minute per API key (429 with `Retry-After` over the cap) |

## Decision routers

A [decision model](/docs/decision-models) reads each request and its label picks the target, for example sending easy requests to a small model and hard ones to a big one. Weights are the fallback.

```bash
ancore routers create --name smart --target small=1 --decision-model router-brain \
  --label-target easy=small --label-target hard=big
```

Train the decision model on your own traffic: score conversations with an [online eval](/docs/online-evals), then `ancore datasets from-conversations --as-decision --min-score 1 --deployments small,big` labels each request with the deployment that handled it well.

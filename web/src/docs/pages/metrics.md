# Metrics and logs
How each deployment is doing.

```bash
ancore inference metrics story-model      # requests, errors, p50/p95 latency, time to first token, tokens/s
ancore inference logs story-model -f      # each request as it happens
```

The console shows the same on each deployment, plus daily usage (requests and tokens). [Usage and billing](/docs/billing) adds it up across the org.

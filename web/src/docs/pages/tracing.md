# Tracing
See inside your own code during an episode.

```python
from ancore_sdk import tracing


class MyAgent(Agent):
    def act(self, obs, trace):
        with tracing.span("retrieve", query=obs):
            docs = search(obs)
        tracing.annotate("n_docs", len(docs))
        ...
```

Spans nest and record their start, duration, attributes and any error; annotations are key/values. Both are saved on the trace and drawn in the console's trace view, next to messages, tool calls, subagents and sandbox actions. Inside an episode you don't pass the trace; outside one, pass `trace=`.

## Trace ids at the gateway

Each request gets a trace id: yours from `X-Ancore-Trace-Id`, `X-Trace-Id` or a W3C `traceparent` header, or a new one. It's returned in `X-Ancore-Trace-Id` and `X-Trace-Id` and saved with the conversation.

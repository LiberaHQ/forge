# Tools and sandboxes
Agents that call functions and run code.

## Tools

Mark environment methods with `@tool`; type hints become the JSON schema. `ToolAgent` offers them to the model and loops until it answers without a tool call.

```python
from forge_sdk import Environment
from forge_sdk.tools import ToolAgent, tool

class Shop(Environment):
    def reset(self, task):
        self.stock = task["stock"]
        return task["question"]

    @tool
    def check_stock(self, item: str) -> int:
        "How many of an item are in stock."
        return self.stock.get(item, 0)

    def step(self, action, trace):
        return None, True
```

```yaml
agents:
  shopper: {class: forge_sdk.tools:ToolAgent, config: {system_prompt: "Use the tools.", max_tool_calls: 6}}
```

Tool calls and results are saved on the trace. The model server and the gateway speak OpenAI tool calling (`tools`, `tool_calls`, `role: tool`), and `/v1/messages` speaks Anthropic's `tool_use` blocks.

## Sandboxes

```python
from forge_sdk.sandbox import Sandbox

box = Sandbox()                     # docker (no network) if available, else a process sandbox
box.write_file("main.py", code)
r = box.run("python3 main.py", timeout=30)
box.record(trace)                   # what ran, shown in the trace view
box.close()
```

| Backend | Isolation |
|---|---|
| `docker` | An image, `--network none`, memory, CPU and process limits |
| `process` | A temp folder with CPU, memory and time limits and a minimal environment; not a security boundary |

## Subagents

`run_subagent(agent, prompt, trace)` runs another agent on its own conversation (for example from inside a tool) and keeps its messages on the parent trace. `examples/agentic` uses tools, a sandbox, a task file, a subagent reviewer and an orchestrator together.

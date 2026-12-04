# Harnesses
Agent, environment, grader (and optionally a simulated user and orchestrator) under one name.

```yaml
harnesses:
  analyst: {agent: analyst, env: analyst, grader: number}
  analyst-retry: {agent: analyst, env: analyst, grader: number, orchestrator: two-tries}
```

Use `--harness analyst` wherever you'd pass `--agent/--env/--grader`: evals, GRPO (environment and grader become the reward), training follow-up evals and workflows.

## Orchestrators

An orchestrator replaces the default `reset → act → step` loop of an episode: let two agents debate, retry with feedback, plan then execute.

```python
from ancore_sdk import Orchestrator


class TwoTries(Orchestrator):
    def run(self, task, agent, env, user, trace):
        obs = env.reset(task)
        answer = agent.act(obs, trace)
        if not any(c.isdigit() for c in str(answer)):
            answer = agent.act("Give the final answer as a number.", trace)
        env.step(answer, trace)
```

## Where harness code runs

By default on the worker, in its own process. You can also run it as a [hosted harness](/docs/custom-harnesses#hosted-harnesses) or on [your own servers](/docs/custom-harnesses).

# Coding agents
Let Claude Code, Cursor or Codex drive ancore for you.

Tell your coding agent:

```text
Fetch http://localhost:3000/agents.md and follow it to set up ancore here.
```

The file walks the agent through checking the API, signing in the CLI, connecting the read-only [MCP server](/docs/mcp) and the everyday commands. It also tells the agent to remind you to stop rented GPU machines.

## What the agent can see

With the MCP server connected, the agent can list projects, datasets, runs, logs, metrics, eval scores and traces, compare evals, and read deployments, versions, routers, workflows, collections, code versions and billing. It cannot change anything through MCP; actions go through the CLI, where your permission settings apply.

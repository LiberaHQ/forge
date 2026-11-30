# MCP server
Read-only ancore tools for coding agents.

```bash
ancore mcp install          # prints the `claude mcp add` command
ancore mcp install --run    # runs it
```

Tools: `whoami`, `list_projects`, `list_datasets`, `preview_dataset`, `list_runs`, `get_run`, `run_logs`, `training_metrics`, `list_checkpoints`, `eval_scores`, `eval_trace`, `compare_evals`, `list_deployments`, `deployment_usage`, `deployment_versions`, `list_routers`, `list_workflows`, `list_collections`, `code_versions`, `usage_and_billing`.

All of them only read. Agents take actions through the CLI.

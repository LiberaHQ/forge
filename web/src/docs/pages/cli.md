# CLI reference
Every `ancore` command group. Add `--help` to any command for its options.

| Group | Commands |
|---|---|
| account | `login`, `logout`, `whoami`, `health` |
| `project` | `init`, `use`, `list`, `delete`, `push`, `pull`, `versions`, `settings` |
| `secrets` | `put`, `list`, `delete`, `put-org`, `list-org` |
| `datasets` | `upload`, `list`, `preview`, `from-conversations` |
| `blobs` | `upload`, `list` |
| `pipelines` | `run` |
| `hints` | `materialize` |
| `train` | `run`, `list`, `get`, `logs`, `stop`, `continue`, `tensorboard`, `tag` |
| `eval` | `run`, `local`, `list`, `logs`, `resume` |
| `grade` | `run` |
| `judge` | `run`, `show` |
| `traces` | `download` |
| `checkpoints` | `promote`, `download`, `delete`, `deploy-hf`, `attest` |
| `inference` | `deploy`, `list`, `update`, `versions`, `defaults`, `chat`, `decide`, `logs`, `metrics`, `conversations`, `zdr`, `online-eval` |
| `routers` | `create`, `update`, `list`, `delete` |
| `serving` | `start`, `stop`, `status` |
| `workflow` | `run`, `check`, `list`, `status`, `approve`, `reject`, `cancel`, `retry` |
| `harnesses` | `create`, `list`, `start`, `stop`, `delete` |
| `collections` | `create`, `add`, `show`, `list` |
| `org` | `members`, `invite`, `role`, `deactivate`, `zdr-default`, `keys`, `new-key`, `revoke-key`, `requests`, `approve`, `reject`, `all-keys`, `give-key`, `edit-key`, `remove-key` |
| `compute` | `add`, `list`, `remove` |
| `billing` | (summary), `statement` |
| `mcp` | (serve), `install` |

`ANCORE_API_KEY`, `ANCORE_API_URL` and `ANCORE_PROJECT` override the saved login and project; `-p <project>` works on every project command.

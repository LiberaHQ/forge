# Quickstart
From an empty project to a fine-tuned model behind an API, in about ten commands.

## Before you start

- The forge API, worker and console are running (see [self-hosting](/docs/self-hosting)).
- A GPU machine is set in `.env` (`FORGE_GPU_SSH_HOST`, `FORGE_GPU_SSH_PORT`) and reachable with your SSH key.

## 1. Sign in

```bash
forge login --api-url http://localhost:8800
forge whoami
```

The console signs in with an API key too. No key yet? Click **Request an API key** on the sign-in page; an admin approves it and you collect it there.

## 2. Create a project and upload data

```bash
forge project init stories
forge datasets upload train.jsonl --name wp
```

Each line is a chat example (`{"messages": [...]}`) or a prompt with its answer (`{"prompt": ..., "completion": ...}`). The CLI checks every line before uploading.

## 3. Train

```bash
forge train run --model Qwen/Qwen3-0.6B --train-dataset wp --set max_steps=100
forge train logs <run> -f
```

The worker copies your data to the GPU machine, trains a LoRA adapter, saves checkpoints as it goes and stores the final adapter.

## 4. Evaluate

Evals are Python classes registered in a `forge.yaml` (see [evals](/docs/evals)). From that folder:

```bash
forge datasets upload tasks.jsonl --name story-prompts --kind eval
forge eval run --harness story --dataset story-prompts --run <training-run>
forge eval run --harness story --dataset story-prompts --model Qwen/Qwen3-0.6B
```

Compare the two runs on the console's **Compare** page.

## 5. Deploy and call it

```bash
forge checkpoints promote --run <training-run>
forge inference deploy --name story-model --run <training-run>
forge serving start
```

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8800/v1", api_key="<your forge key>")
reply = client.chat.completions.create(
    model="stories/story-model",
    messages=[{"role": "user", "content": "Write a two-line poem about rain."}],
)
print(reply.choices[0].message.content)
```

> **Note**: Small GPUs can't train and serve at once. The worker pauses serving while a job uses the GPU and resumes afterwards.

## Next steps

- Make the loop one command with a [workflow](/docs/workflows).
- Score live traffic with [online evals](/docs/online-evals) and train on the best conversations.

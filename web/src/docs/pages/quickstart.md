# Quickstart
From an empty project to a fine-tuned model behind an API, in about ten commands.

## Before you start

- The Ancore API, worker and console are running (see [self-hosting](/docs/self-hosting)).
- A GPU machine is set in `.env` (`ANCORE_GPU_SSH_HOST`, `ANCORE_GPU_SSH_PORT`) and reachable with your SSH key.

## 1. Install the CLI and sign in

```bash
uv tool install "git+https://github.com/LiberaHQ/forge#subdirectory=cli"
ancore login                                   # https://api.ancore.si; add --api-url for your own server
ancore whoami
```

The console signs in with an API key too. No key yet? Click **Request an API key** on the sign-in page; an admin approves it and you collect it there.

## 2. Create a project and upload data

```bash
ancore project init stories
ancore datasets upload train.jsonl --name wp
```

Each line is a chat example (`{"messages": [...]}`) or a prompt with its answer (`{"prompt": ..., "completion": ...}`). The CLI checks every line before uploading.

## 3. Train

```bash
ancore train run --model Qwen/Qwen3-0.6B --train-dataset wp --set max_steps=100
ancore train logs <run> -f
```

The worker copies your data to the GPU machine, trains a LoRA adapter, saves checkpoints as it goes and stores the final adapter.

## 4. Evaluate

Evals are Python classes registered in a `ancore.yaml` (see [evals](/docs/evals)). From that folder:

```bash
ancore datasets upload tasks.jsonl --name story-prompts --kind eval
ancore eval run --harness story --dataset story-prompts --run <training-run>
ancore eval run --harness story --dataset story-prompts --model Qwen/Qwen3-0.6B
```

Compare the two runs on the console's **Compare** page.

## 5. Deploy and call it

```bash
ancore checkpoints promote --run <training-run>
ancore inference deploy --name story-model --run <training-run>
ancore serving start
```

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8800/v1", api_key="<your Ancore key>")
reply = client.chat.completions.create(
    model="stories/story-model",
    messages=[{"role": "user", "content": "Write a two-line poem about rain."}],
)
print(reply.choices[0].message.content)
```

> **Note**: Jobs share the GPU with serving when they fit in its free memory, so your models keep answering while you train. Serving pauses only for a job that doesn't fit (a big model, or GRPO on a small card) and resumes by itself afterwards. See [Compute](/docs/compute#sharing-the-gpu-with-serving).

## Next steps

- Make the loop one command with a [workflow](/docs/workflows).
- Score live traffic with [online evals](/docs/online-evals) and train on the best conversations.

# Supervised fine-tuning
Teach the model to answer like your examples.

```bash
ancore train run --model Qwen/Qwen3-0.6B --train-dataset wp \
  --set max_steps=125 per_device_batch_size=4 grad_accum_steps=4 max_seq_length=512 load_in_4bit=false
```

## Useful settings

| Field | Default | Notes |
|---|---|---|
| `lora_r`, `lora_alpha` | 16, 32 | Adapter size |
| `learning_rate` | 2e-4 | |
| `epochs` / `max_steps` | 1 / -1 | `max_steps` wins when > 0 |
| `max_seq_length` | 768 | Longer rows are cut |
| `load_in_4bit` | true | QLoRA; on small GPUs plain LoRA is often faster |
| `gradient_checkpointing` | true | Less memory, about 30% slower |
| `precision` | fp16 | Use fp32 if the loss goes NaN |

> **Tip**: On Turing GPUs (no bf16), ancore keeps trainable weights in fp32 so fp16 mixed precision works.

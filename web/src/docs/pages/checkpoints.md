# Checkpoints
What training leaves behind, and how to use it.

A run stores its final LoRA adapter, plus step checkpoints when you keep them. A checkpoint is used to:

- **Evaluate**: `ancore eval run ... --checkpoint <id>` (or `--run <run>` for its final checkpoint)
- **Warm start** another run: `--from-checkpoint <id>`
- **Promote and deploy**: `ancore checkpoints promote --run <run>`, then `ancore inference deploy`
- **Download**: `ancore checkpoints download <id> --output adapter/` (load it with PEFT on the base model)
- **Delete**: `ancore checkpoints delete <id>` (refused while a deployment, or one of its versions, uses it)

Promotion copies the adapter to a stable place and test-loads it on the GPU with a sample request; only promoted checkpoints can be deployed.

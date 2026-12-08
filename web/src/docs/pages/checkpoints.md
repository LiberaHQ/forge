# Checkpoints
What training leaves behind, and how to use it.

A run stores its final LoRA adapter, plus step checkpoints when you keep them. A checkpoint is used to:

- **Evaluate**: `ancore eval run ... --checkpoint <id>` (or `--run <run>` for its final checkpoint)
- **Warm start** another run: `--from-checkpoint <id>`
- **Promote and deploy**: `ancore checkpoints promote --run <run>`, then `ancore inference deploy`
- **Download**: `ancore checkpoints download <id> --output adapter/` (load it with PEFT on the base model)
- **Delete**: `ancore checkpoints delete <id>` (refused while a deployment, or one of its versions, uses it)

Promotion copies the adapter to a stable place and test-loads it on the GPU with a sample request; only promoted checkpoints can be deployed.

## Post-quantum attestation

Ancore signs checkpoint manifests, project bundle versions, and Hugging Face exports with **ML-DSA-65 (NIST FIPS 204)** post-quantum signatures, and encrypts project and org secrets at rest using **AES-256-GCM** (256-bit key derived via `HKDF-SHA256`).

- **Fetch & verify in CLI**: `ancore checkpoints attest <id>`
- **Fetch & verify in Python**: `fc.checkpoints.attest(checkpoint_id)`
- **API endpoints**: `GET /v1/checkpoints/{id}/attestation`, `GET /v1/pqc/public-key`, `POST /v1/pqc/verify`
- **Hugging Face exports**: Every upload includes a signed `ancore-attestation.json` file alongside the adapter weights so anyone can verify model provenance.

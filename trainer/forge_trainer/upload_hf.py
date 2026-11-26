"""Upload an adapter folder to a private Hugging Face repo.

    hf auth login            # paste your token into the prompt on the GPU box
    python -m forge_trainer.upload_hf outputs/sft-qwen3-0.6b/adapter <hf-user>/my-first-model
"""

from __future__ import annotations

import argparse

from huggingface_hub import HfApi


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("repo_id", help="e.g. your-hf-username/my-first-model")
    ap.add_argument("--public", action="store_true")
    args = ap.parse_args()
    api = HfApi()
    api.create_repo(args.repo_id, private=not args.public, exist_ok=True)
    api.upload_folder(folder_path=args.folder, repo_id=args.repo_id, commit_message="forge: upload LoRA adapter")
    print(f"Uploaded to https://huggingface.co/{args.repo_id}")


if __name__ == "__main__":
    main()

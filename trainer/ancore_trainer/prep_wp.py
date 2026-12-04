"""Turn the wp/ (WritingPrompts-style) folder into ancore chat JSONL.

    python3 -m ancore_trainer.prep_wp ../wp data/wp_train.jsonl --n 2000

The folder has parallel files: <split>.src (one prompt per line) and
<split>.tgt (one story per line). Every prompt appears twice in a row: the
first story is the clean one, the second is a corrupted copy (sentences
repeated, shuffled or swapped). Training on the corrupted copies would teach
the model to repeat itself, so we keep only the first of each pair.

Pure standard library, so it runs on a laptop before upload.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from pathlib import Path

PROMPT = "Write a short story for this writing prompt:\n\n{}"


def detok(text: str) -> str:
    """Undo the tokenized spacing: 'we 're here .' -> "We're here." """
    t = text.strip()
    t = t.replace("``", '"').replace("''", '"').replace("“", '"').replace("”", '"').replace("’", "'")
    t = re.sub(r" (n't|'s|'re|'ve|'ll|'d|'m)\b", r"\1", t)
    t = re.sub(r" ([.,!?;:%)])", r"\1", t)
    t = re.sub(r"\( ", "(", t)
    t = re.sub(r'" (.*?) "', r'"\1"', t)
    t = re.sub(r"\bi\b", "I", t)
    t = re.sub(r"(^|[.!?]\s+|\"\s*)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    t = t.replace("<newline>", "\n")
    return re.sub(r"[ \t]+", " ", t).strip()


def load_pairs(folder: Path, split: str) -> list[tuple[str, str]]:
    src = (folder / f"{split}.src").read_text(encoding="utf-8").split("\n")
    tgt = (folder / f"{split}.tgt").read_text(encoding="utf-8").split("\n")
    rows, seen = [], set()
    for i, (s, t) in enumerate(zip(src, tgt, strict=False)):
        if not s.strip() or not t.strip():
            continue
        if i > 0 and s == src[i - 1]:
            continue  # second (corrupted) copy of the same prompt
        key = s.strip()
        if key in seen:
            continue
        seen.add(key)
        rows.append((detok(s), detok(t)))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", help="the wp/ folder")
    ap.add_argument("out", help="output .jsonl")
    ap.add_argument("--split", default="train")
    ap.add_argument("--n", type=int, default=2000, help="rows to keep (0 = all)")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    rows = load_pairs(Path(args.folder), args.split)
    print(f"{len(rows)} clean prompt/story pairs in {args.split}")
    random.Random(args.seed).shuffle(rows)
    if args.n:
        rows = rows[: args.n]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for prompt, story in rows:
            f.write(
                json.dumps(
                    {
                        "messages": [
                            {"role": "user", "content": PROMPT.format(prompt)},
                            {"role": "assistant", "content": story},
                        ]
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(f"wrote {len(rows)} rows to {out}")


if __name__ == "__main__":
    main()

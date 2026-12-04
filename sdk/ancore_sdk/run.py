"""Run one eval from the command line. The ancore worker starts this in its own process,
with no platform secrets in its environment, so user code can't read them.

    python -m ancore_sdk.run --project ancore.yaml --agent math --env math --grader math \\
        --dataset tasks.jsonl --base-url http://localhost:8000/v1 --model my-model --out traces.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .model import ChatModel
from .project import AncoreProject, ProjectError
from .runner import EvalAborted, run_eval


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--harness", help="a harness from ancore.yaml (instead of --agent/--env/--grader)")
    ap.add_argument("--agent")
    ap.add_argument("--env")
    ap.add_argument("--grader")
    ap.add_argument("--user")
    ap.add_argument("--orchestrator")
    ap.add_argument("--hinter", help="evaluate a hint: the first observation gets this hinter's hint appended")
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--pass-threshold", type=float, default=1.0)
    ap.add_argument("--episode-timeout", type=float, default=300)
    ap.add_argument("--num-samples", type=int, default=1)
    ap.add_argument("--max-retries", type=int, default=0)
    ap.add_argument("--on-error", choices=["record", "raise"], default="record")
    a = ap.parse_args(argv)

    try:
        proj = AncoreProject(a.project)
        if a.harness:
            h = proj.harness(a.harness)
            a.agent, a.env, a.grader = h["agent"], h["env"], h["grader"]
            a.user, a.orchestrator = a.user or h.get("user"), a.orchestrator or h.get("orchestrator")
        if not (a.agent and a.env and a.grader):
            raise ProjectError("give --harness, or all of --agent, --env and --grader")
        agent, env, grader = proj.get("agents", a.agent), proj.get("environments", a.env), proj.get("graders", a.grader)
        user = proj.get("users", a.user) if a.user else None
        orch = proj.get("orchestrators", a.orchestrator) if a.orchestrator else None
        if a.hinter:
            hinter = proj.get("hinters", a.hinter).make()
            base_env = env

            class _Hinted:  # same environment, the first observation carries the hint
                def make(self, *args, **kw):
                    e = base_env.make(*args, **kw)
                    reset = e.reset

                    def hinted_reset(task):
                        return f"{reset(task)}\n\nHint: {hinter.hint(task)}"

                    e.reset = hinted_reset
                    return e

            env = _Hinted()
    except ProjectError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    tasks = [json.loads(ln) for ln in Path(a.dataset).read_text(encoding="utf-8").splitlines() if ln.strip()]
    tasks = tasks[: a.limit] if a.limit else tasks
    chat = ChatModel(a.base_url, a.model, temperature=a.temperature, max_tokens=a.max_tokens, timeout=a.episode_timeout)

    with open(a.out, "w") as f:

        def save(t):
            f.write(json.dumps(t.to_dict(), ensure_ascii=False, default=str) + "\n")
            f.flush()

        try:
            result = run_eval(
                tasks,
                lambda: agent.make(chat),
                env.make,
                grader.make,
                (lambda: user.make(chat)) if user else None,
                concurrency=a.concurrency,
                pass_threshold=a.pass_threshold,
                on_trace=save,
                episode_timeout=a.episode_timeout,
                num_samples=a.num_samples,
                max_retries=a.max_retries,
                on_error=a.on_error,
                make_orchestrator=orch.make if orch else None,
            )
        except EvalAborted as e:
            print(f"error: eval stopped: {e}", file=sys.stderr)
            return 3
    summary = result.summary()
    if a.summary:
        Path(a.summary).write_text(json.dumps(summary))
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())

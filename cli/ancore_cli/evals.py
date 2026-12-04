"""ancore eval: run evals defined with ancore_sdk."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer
from rich import print as rprint
from rich.console import Console
from rich.progress import Progress
from rich.table import Table

from ancore_sdk import AncoreProject, ChatModel, ProjectError, run_eval

from .client import fail

eval_app = typer.Typer(help="Run evals: your Agent, Environment and Grader against a model.", no_args_is_help=True)
console = Console()


def load_tasks(path: Path, limit: int | None) -> list[dict]:
    tasks = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return tasks[:limit] if limit else tasks


@eval_app.command("local")
def eval_local(
    dataset: Annotated[Path, typer.Option(exists=True, dir_okay=False, help="Tasks JSONL")],
    base_url: Annotated[str, typer.Option(help="OpenAI-compatible endpoint, e.g. http://localhost:8000/v1")],
    model: Annotated[str, typer.Option(help="Model name the endpoint serves")],
    project: Annotated[Path, typer.Option(exists=True, dir_okay=False, help="ancore.yaml")] = Path("ancore.yaml"),
    agent: Annotated[str, typer.Option()] = "default",
    env: Annotated[str, typer.Option()] = "default",
    grader: Annotated[str, typer.Option()] = "default",
    user: Annotated[str | None, typer.Option(help="Simulated user, for multi-turn tasks")] = None,
    concurrency: Annotated[int, typer.Option()] = 4,
    limit: Annotated[int | None, typer.Option(help="Only the first N tasks")] = None,
    temperature: Annotated[float, typer.Option()] = 0.0,
    max_tokens: Annotated[int, typer.Option()] = 512,
    pass_threshold: Annotated[float, typer.Option(help="Score that counts as a pass")] = 1.0,
    out: Annotated[Path, typer.Option(help="Where to write one trace per task")] = Path("traces.jsonl"),
) -> None:
    """Run an eval on this machine against any OpenAI-compatible endpoint, and write traces."""
    try:
        proj = AncoreProject(project)
        a, e, g = proj.get("agents", agent), proj.get("environments", env), proj.get("graders", grader)
        u = proj.get("users", user) if user else None
    except ProjectError as err:
        raise fail(str(err)) from err
    tasks = load_tasks(dataset, limit)
    chat = ChatModel(
        base_url, model, api_key=os.environ.get("OPENAI_API_KEY"), temperature=temperature, max_tokens=max_tokens
    )
    rprint(
        f"Eval [bold]{proj.name}[/bold]: {len(tasks)} tasks, agent={agent} env={env} grader={grader}, "
        f"model {model} at {base_url}"
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f, Progress(console=console, transient=True) as prog:
        bar = prog.add_task("running", total=len(tasks))

        def save(t):
            f.write(json.dumps(t.to_dict(), ensure_ascii=False, default=str) + "\n")
            f.flush()
            prog.advance(bar)

        result = run_eval(
            tasks,
            lambda: a.make(chat),
            e.make,
            g.make,
            (lambda: u.make(chat)) if u else None,
            concurrency=concurrency,
            pass_threshold=pass_threshold,
            on_trace=save,
        )

    failed = [t for t in result.traces if (t.score or 0) < pass_threshold]
    if failed:
        tbl = Table("task", "score", "why", title=f"Not passed ({len(failed)})", show_lines=False)
        for t in failed[:10]:
            why = (t.error or "").splitlines()[0] if t.error else t.explanation
            tbl.add_row(t.task_id, f"{t.score:.2f}", why[:90])
        console.print(tbl)
    s = result.summary()
    rprint(
        f"\n[bold]mean score {s['mean_score']:.3f}[/bold]   pass rate {s['pass_rate']:.1%}   "
        f"errors {s['errors']}   traces → {out}"
    )

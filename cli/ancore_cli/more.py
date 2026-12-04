"""CLI commands for workflows and deployment versions (more commands live in main.py)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Annotated

import typer
import yaml
from rich import print as rprint
from rich.table import Table

from . import client
from .client import fail
from .main import ProjectOpt, ago, console, inference_app, resolve_deployment, resolve_project, status, upload_bundle

workflow_app = typer.Typer(
    help="Workflows: train → eval → gate → approve → deploy, as one command.", no_args_is_help=True
)

NEEDS_BUNDLE = {"eval", "grade", "grpo", "opsd", "pipeline"}
WF_ACTIVE = {"running", "waiting"}


def resolve_workflow(wid: str, project: str | None) -> dict:
    if len(wid) == 36:
        return client.get(f"/v1/workflows/{wid}")
    p = resolve_project(project)
    found = [w for w in client.get(f"/v1/projects/{p['id']}/workflows") if w["id"].startswith(wid)]
    if len(found) != 1:
        raise fail(f"{'no' if not found else 'more than one'} workflow starts with '{wid}'")
    return found[0]


def load_spec(path: Path) -> dict:
    try:
        spec = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as e:
        raise fail(f"can't read {path}: {e}") from e
    if not isinstance(spec, dict):
        raise fail(f"{path} must be a mapping with a 'steps' list")
    return spec


def show(w: dict) -> None:
    rprint(f"[bold]{w['name']}[/bold] {status(w['status'])}  [dim]{w['id']}[/dim]")
    for st in w["steps"]:
        s = w["state"].get(st["name"], {})
        mark = {"succeeded": "[green]✓[/]", "failed": "[red]✗[/]", "running": "[blue]…[/]", "waiting": "[yellow]?[/]"}
        line = f"  {mark.get(s.get('status'), '[dim]○[/]')} {st['name']} [dim]({st['type']})[/dim]"
        if s.get("run_id"):
            line += f" run {s['run_id'][:8]}"
        if s.get("message"):
            line += f" — {s['message']}"
        rprint(line)
    if w["status"] == "waiting":
        rprint(f"[yellow]Waiting for approval:[/] ancore workflow approve {w['id'][:8]}  (or reject)")
    if w.get("error"):
        rprint(f"[red]{w['error']}[/red]")


@workflow_app.command("run")
def workflow_run(
    file: Annotated[Path, typer.Argument(help="workflow YAML")],
    project_file: Annotated[Path, typer.Option(help="ancore.yaml whose code eval/GRPO steps use")] = Path(
        "ancore.yaml"
    ),
    name: Annotated[str | None, typer.Option()] = None,
    follow: Annotated[bool, typer.Option("--follow", "-f")] = False,
    project: ProjectOpt = None,
) -> None:
    """Start a workflow from a YAML file. Steps that run your code get the bundle next to ancore.yaml."""
    p = resolve_project(project)
    spec = load_spec(file)
    need = [
        s for s in spec.get("steps", []) if s.get("type") in NEEDS_BUNDLE and not (s.get("spec") or {}).get("bundle")
    ]
    if need:
        pf = project_file if project_file.exists() else file.parent / "ancore.yaml"
        if not pf.exists():
            raise fail(f"steps {', '.join(s['name'] for s in need)} run your code: pass --project-file ancore.yaml")
        key = upload_bundle(p, pf)
        for s in need:
            s["spec"] = {**s["spec"], "bundle": key, "project_file": pf.name}
    w = client.post(f"/v1/projects/{p['id']}/workflows", {"spec": spec, "name": name})
    rprint(f"Started workflow [bold]{w['name']}[/bold] ({w['id'][:8]}), {len(w['steps'])} steps.")
    if follow:
        workflow_status(w["id"], follow=True, project=project)


@workflow_app.command("list")
def workflow_list(project: ProjectOpt = None) -> None:
    p = resolve_project(project)
    t = Table("ID", "NAME", "STATUS", "STEP", "STARTED")
    for w in client.get(f"/v1/projects/{p['id']}/workflows"):
        cur = w["steps"][w["step_index"]]["name"] if w["step_index"] < len(w["steps"]) else "done"
        t.add_row(w["id"][:8], w["name"], status(w["status"]), cur, ago(w["created_at"]))
    console.print(t)


@workflow_app.command("status")
def workflow_status(
    workflow_id: str, follow: Annotated[bool, typer.Option("--follow", "-f")] = False, project: ProjectOpt = None
) -> None:
    """Show each step; -f keeps watching until the workflow ends or waits for you."""
    w = resolve_workflow(workflow_id, project)
    last = None
    while True:
        snap = (w["status"], w["step_index"], str(w["state"]))
        if snap != last:
            show(w)
            last = snap
        if not follow or w["status"] not in WF_ACTIVE or w["status"] == "waiting":
            return
        time.sleep(5)
        w = client.get(f"/v1/workflows/{w['id']}")


@workflow_app.command("approve")
def workflow_approve(workflow_id: str, note: str | None = None, project: ProjectOpt = None) -> None:
    w = resolve_workflow(workflow_id, project)
    show(client.post(f"/v1/workflows/{w['id']}/approve", {"note": note}))


@workflow_app.command("reject")
def workflow_reject(workflow_id: str, note: str | None = None, project: ProjectOpt = None) -> None:
    w = resolve_workflow(workflow_id, project)
    show(client.post(f"/v1/workflows/{w['id']}/reject", {"note": note}))


@workflow_app.command("cancel")
def workflow_cancel(workflow_id: str, project: ProjectOpt = None) -> None:
    """Stop the workflow and any run it started."""
    w = resolve_workflow(workflow_id, project)
    show(client.post(f"/v1/workflows/{w['id']}/cancel"))


@workflow_app.command("retry")
def workflow_retry(workflow_id: str, project: ProjectOpt = None) -> None:
    """Run a finished or failed workflow again, keeping the steps that already succeeded."""
    w = resolve_workflow(workflow_id, project)
    show(client.post(f"/v1/workflows/{w['id']}/retry"))


@workflow_app.command("check")
def workflow_check(file: Path, project: ProjectOpt = None) -> None:
    """Validate a workflow file without starting it."""
    p = resolve_project(project)
    r = client.post(f"/v1/projects/{p['id']}/workflows/validate", {"spec": load_spec(file)})
    rprint(f"[green]ok[/green]: {' → '.join(r['steps'])}")


# --- deployment versions ---------------------------------------------------------------


@inference_app.command("update")
def inference_update(
    name: str,
    checkpoint_id: Annotated[str | None, typer.Option(help="Promoted checkpoint to serve")] = None,
    run: Annotated[str | None, typer.Option(help="Serve this run's final checkpoint")] = None,
    rollback: Annotated[int | None, typer.Option(help="Serve an earlier version again")] = None,
    rename: Annotated[str | None, typer.Option(help="New deployment name")] = None,
    note: str = "",
    project: ProjectOpt = None,
) -> None:
    """New version of a deployment (no downtime: the old one serves until the new one is loaded)."""
    d = resolve_deployment(name, project)
    if rename:
        d = client.call("PATCH", f"/v1/deployments/{d['id']}/meta", json={"name": rename})
        rprint(f"Renamed to {d['model']}.")
    if run and not checkpoint_id:
        from .main import resolve_run

        r = resolve_run(run, project)
        cks = [c for c in client.get(f"/v1/runs/{r['id']}/checkpoints") if c["r2_prefix"].startswith("runs/")]
        if not cks:
            raise fail("that run has no stored final checkpoint")
        checkpoint_id = cks[-1]["id"]
    if checkpoint_id or rollback is not None:
        body = {"rollback_to": rollback} if rollback is not None else {"checkpoint_id": checkpoint_id, "note": note}
        d = client.post(f"/v1/deployments/{d['id']}/versions", body)
        rprint(f"{d['model']} is now on version {d['version']} (live: v{d['live_version'] or d['version']}).")
    elif not rename:
        raise fail("give --checkpoint-id, --run, --rollback or --rename")


@inference_app.command("versions")
def inference_versions(name: str, project: ProjectOpt = None) -> None:
    d = resolve_deployment(name, project)
    t = Table("VERSION", "CHECKPOINT", "NOTE", "CREATED", "")
    for v in client.get(f"/v1/deployments/{d['id']}/versions"):
        flag = "live" if v["live"] else ("loading" if v["current"] else "")
        t.add_row(f"v{v['version']}", v["checkpoint_id"][:8], v["note"], ago(v["created_at"]), flag)
    console.print(t)


# --- training extras --------------------------------------------------------------------

from .main import checkpoints_app, resolve_run, train_app  # noqa: E402


def _download(files: list[dict], dest: Path) -> int:
    import httpx

    n = 0
    for f in files:
        target = dest / f["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", f["url"], timeout=300) as r:
            r.raise_for_status()
            with target.open("wb") as out:
                for chunk in r.iter_bytes():
                    out.write(chunk)
        n += 1
    return n


@train_app.command("continue")
def train_continue(
    run_id: str,
    steps: Annotated[int, typer.Option(help="How many more steps")],
    checkpoint_id: Annotated[
        str | None, typer.Option(help="Start from this checkpoint (default: the final one)")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Train a finished run for more steps (a new run, warm-started from its checkpoint, same settings)."""
    r = resolve_run(run_id, project)
    new = client.post(f"/v1/runs/{r['id']}/continue", {"steps": steps, "checkpoint_id": checkpoint_id})
    rprint(f"Queued run [bold]{new['id'][:8]}[/bold]: {steps} more steps from run {r['id'][:8]}.")


@train_app.command("tensorboard")
def train_tensorboard(
    run_id: str,
    output: Annotated[Path | None, typer.Option(help="Folder (default ~/.ancore/tensorboard/<run>)")] = None,
    follow: Annotated[bool, typer.Option("--follow", "-f", help="Keep downloading new data while it trains")] = False,
    project: ProjectOpt = None,
) -> None:
    """Download a run's TensorBoard logs (train with --tensorboard), then: tensorboard --logdir <folder>.
    With --follow, run tensorboard in another terminal and watch the charts update during training."""
    r = resolve_run(run_id, project)
    dest = output or Path.home() / ".ancore" / "tensorboard" / r["id"]
    sizes: dict[str, int] = {}
    while True:
        files = client.get(f"/v1/runs/{r['id']}/files", params={"prefix": "tensorboard"})
        fresh = [f for f in files if sizes.get(f["path"]) != f["size"]]
        if fresh:
            _download(fresh, dest)
            sizes.update({f["path"]: f["size"] for f in fresh})
            rprint(f"Saved {len(fresh)} file(s) to {dest}  (tensorboard --logdir {dest})")
        if not follow:
            if not files:
                raise fail("no TensorBoard logs for this run (train with --tensorboard)")
            return
        if client.get(f"/v1/runs/{r['id']}")["status"] in ("succeeded", "failed", "cancelled") and not fresh:
            rprint("Run finished.")
            return
        time.sleep(15)


@checkpoints_app.command("download")
def checkpoints_download(
    checkpoint_id: str, output: Annotated[Path, typer.Option(help="Folder for the adapter files")] = Path("adapter")
) -> None:
    """Download a checkpoint's LoRA adapter (load it with PEFT on top of the base model)."""
    files = client.get(f"/v1/checkpoints/{checkpoint_id}/files")
    n = _download(files, output)
    rprint(f"Saved {n} files to {output}/")


@checkpoints_app.command("delete")
def checkpoints_delete(checkpoint_id: str, yes: Annotated[bool, typer.Option("--yes")] = False) -> None:
    """Delete a checkpoint and its stored files (refused while a deployment uses it)."""
    if not yes and not typer.confirm(f"Delete checkpoint {checkpoint_id[:8]} and its files?"):
        raise typer.Exit(1)
    client.call("DELETE", f"/v1/checkpoints/{checkpoint_id}")
    rprint("Deleted.")


# --- blobs ------------------------------------------------------------------------------

blobs_app = typer.Typer(help="Files your tasks use (refer to them as blob:<sha256>).", no_args_is_help=True)


@blobs_app.command("upload")
def blobs_upload(files: list[Path], project: ProjectOpt = None) -> None:
    """Upload files once; prints the ref to put in a task (e.g. {"file": "blob:…"})."""
    import hashlib

    p = resolve_project(project)
    for f in files:
        data = f.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        b = client.post(f"/v1/projects/{p['id']}/blobs", {"sha256": sha})
        if not b["exists"]:
            client.upload_file(b["upload_url"], f, len(data))
        rprint(f"{f}  →  [bold]blob:{sha}[/bold]" + ("" if not b["exists"] else "  (already uploaded)"))


@blobs_app.command("list")
def blobs_list(project: ProjectOpt = None) -> None:
    p = resolve_project(project)
    t = Table("REF", "SIZE")
    for b in client.get(f"/v1/projects/{p['id']}/blobs"):
        t.add_row(b["ref"], f"{b['size'] / 1024:.0f} KB")
    console.print(t)


# --- judges and traces ------------------------------------------------------------------

judge_app = typer.Typer(help="Structured annotations (labels) for an eval's traces.", no_args_is_help=True)
traces_app = typer.Typer(help="Download eval traces.", no_args_is_help=True)


@judge_app.command("run")
def judge_run(
    judge: Annotated[str, typer.Option(help="Judge from your ancore.yaml (judges:)")],
    run: Annotated[str, typer.Option("--run", help="The eval whose traces to annotate")],
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    secret: Annotated[list[str] | None, typer.Option("--secret")] = None,
    project: ProjectOpt = None,
) -> None:
    """Label every trace of an eval (e.g. hallucinated yes/no). No GPU needed."""
    from ancore_sdk import AncoreProject, ProjectError

    p = resolve_project(project)
    src = resolve_run(run, project)
    try:
        AncoreProject(project_file).get("judges", judge)
    except ProjectError as e:
        raise fail(str(e)) from e
    body = {
        "kind": "judge",
        "spec": {
            "source_run": src["id"],
            "judge": judge,
            "bundle": upload_bundle(p, project_file),
            "project_file": project_file.name,
            "secrets": secret or [],
            "model": src["spec"].get("model"),
        },
    }
    r = client.post(f"/v1/projects/{p['id']}/runs", body)
    rprint(
        f"Queued judge run [bold]{r['id'][:8]}[/bold] on eval {src['id'][:8]}. Results: ancore judge show {r['id'][:8]}"
    )


@judge_app.command("show")
def judge_show(run: str, project: ProjectOpt = None) -> None:
    """Label counts and each trace's annotations."""
    r = resolve_run(run, project)
    res = r.get("result") or {}
    for k, c in (res.get("labels") or {}).items():
        rprint(f"[bold]{k}[/bold]: " + ", ".join(f"{v} {n}" for v, n in sorted(c.items())))
    for k, v in (res.get("means") or {}).items():
        rprint(f"[bold]{k}[/bold]: mean {v}")
    t = Table("TASK", "ANNOTATIONS")
    for s in client.get(f"/v1/runs/{r['id']}/scores"):
        t.add_row(s["task_id"], s["error"] or ", ".join(f"{k}={v}" for k, v in (s.get("annotations") or {}).items()))
    console.print(t)


@traces_app.command("download")
def traces_download(
    run: str,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    failed_only: Annotated[bool, typer.Option("--failed-only")] = False,
    project: ProjectOpt = None,
) -> None:
    """Save an eval's traces as JSONL (every message, tool call, span, score)."""
    import json as _json

    r = resolve_run(run, project)
    out = output or Path(f"traces-{r['id'][:8]}.jsonl")
    n, offset = 0, 0
    with out.open("w", encoding="utf-8") as f:
        while True:
            page = client.get(
                f"/v1/runs/{r['id']}/traces", params={"limit": 200, "offset": offset, "failed_only": failed_only}
            )
            for t in page["traces"]:
                f.write(_json.dumps(t, ensure_ascii=False) + "\n")
                n += 1
            offset += 200
            if offset >= page["total"]:
                break
    rprint(f"Saved {n} traces to {out}")


# --- hints --------------------------------------------------------------------------------

hints_app = typer.Typer(help="Hints for OPSD: write a hinter's hints into a dataset.", no_args_is_help=True)


@hints_app.command("materialize")
def hints_materialize(
    hinter: Annotated[str, typer.Option(help="Hinter from ancore.yaml")],
    dataset: Annotated[str, typer.Option(help="Source dataset")],
    name: Annotated[str, typer.Option(help="New dataset with a 'hint' on every row")],
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    project: ProjectOpt = None,
) -> None:
    """Run the hinter here over every row and upload the result, so OPSD runs need no code."""
    import json as _json

    import httpx

    from ancore_sdk import AncoreProject, ProjectError

    try:
        h = AncoreProject(project_file).get("hinters", hinter).make()
    except ProjectError as e:
        raise fail(str(e)) from e
    p = resolve_project(project)
    src = next((d for d in client.get(f"/v1/projects/{p['id']}/datasets") if d["name"] == dataset), None)
    if src is None:
        raise fail(f"dataset '{dataset}' not found")
    url = client.get(f"/v1/datasets/{src['id']}/download")["url"]
    rows = [_json.loads(ln) for ln in httpx.get(url, timeout=300).text.splitlines() if ln.strip()]
    for r in rows:
        r["hint"] = h.hint(r)
    body = "".join(_json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode()
    d = client.post(f"/v1/projects/{p['id']}/datasets", {"name": name, "kind": src["kind"]})
    link = client.post(f"/v1/datasets/{d['id']}/upload")["url"]
    import tempfile as _tmp

    with _tmp.NamedTemporaryFile(suffix=".jsonl") as f:
        f.write(body)
        f.flush()
        client.upload_file(link, f.name, len(body))
    d = client.post(f"/v1/datasets/{d['id']}/finalize")
    rprint(f"Dataset [bold]{name}[/bold]: {d.get('row_count')} rows with hints ({d['status']}).")


@inference_app.command("decide")
def inference_decide(
    model: Annotated[str, typer.Argument(help="<project>/<deployment> of a decision model")],
    text: str,
    labels: Annotated[str | None, typer.Option(help="Comma-separated labels (default: the trained ones)")] = None,
) -> None:
    """Ask a decision model: prints the label and each label's probability."""
    body = {"model": model, "input": text, **({"labels": [x.strip() for x in labels.split(",")]} if labels else {})}
    r = client.post("/v1/decide", body)
    rprint(f"[bold]{r['label']}[/bold]  " + "  ".join(f"{k} {v:.3f}" for k, v in r["probs"].items()))


# --- pipelines, collections, project versions, org secrets, billing, tags ---------------------

from .main import project_app, secrets_app  # noqa: E402

pipelines_app = typer.Typer(help="Python data pipelines that write a dataset.", no_args_is_help=True)
collections_app = typer.Typer(help="Group runs, deployments, datasets and workflows.", no_args_is_help=True)


@pipelines_app.command("run")
def pipelines_run(
    pipeline: str,
    output: Annotated[str, typer.Option(help="Dataset to write")],
    input_: Annotated[list[str] | None, typer.Option("--input", help="Input dataset (repeatable)")] = None,
    param: Annotated[list[str] | None, typer.Option("--param", help="key=value (repeatable)")] = None,
    output_kind: Annotated[str, typer.Option(help="train or eval")] = "train",
    overwrite: Annotated[bool, typer.Option("--overwrite")] = False,
    secret: Annotated[list[str] | None, typer.Option("--secret")] = None,
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    project: ProjectOpt = None,
) -> None:
    """Run a pipeline from ancore.yaml (pipelines:) on the platform; its rows become a dataset."""
    import json as _json

    import yaml as _yaml

    names = (_yaml.safe_load(project_file.read_text()) or {}).get("pipelines") or {} if project_file.exists() else {}
    if pipeline not in names:
        raise fail(f"no pipeline '{pipeline}' in {project_file} (have: {', '.join(names) or 'none'})")
    params = {}
    for kv in param or []:
        k, _, v = kv.partition("=")
        try:
            params[k] = _json.loads(v)
        except ValueError:
            params[k] = v
    p = resolve_project(project)
    spec = {
        "pipeline": pipeline,
        "output": output,
        "output_kind": output_kind,
        "overwrite": overwrite,
        "inputs": input_ or [],
        "params": params,
        "secrets": secret or [],
        "bundle": upload_bundle(p, project_file),
        "project_file": project_file.name,
    }
    r = client.post(f"/v1/projects/{p['id']}/runs", {"kind": "pipeline", "spec": spec})
    rprint(
        f"Queued pipeline run [bold]{r['id'][:8]}[/bold] → dataset {output}. "
        f"Follow it with: ancore eval logs {r['id'][:8]} -f"
    )


@collections_app.command("create")
def collections_create(name: str, description: str = "", project: ProjectOpt = None) -> None:
    p = resolve_project(project)
    client.post(f"/v1/projects/{p['id']}/collections", {"name": name, "description": description})
    rprint(f"Created collection [bold]{name}[/bold].")


def _collection(name: str, project: str | None) -> dict:
    p = resolve_project(project)
    c = next((x for x in client.get(f"/v1/projects/{p['id']}/collections") if x["name"] == name), None)
    if c is None:
        raise fail(f"no collection '{name}'")
    return c


@collections_app.command("add")
def collections_add(
    name: str,
    kind: Annotated[str, typer.Option(help="run, deployment, dataset or workflow")],
    item_id: Annotated[str, typer.Option("--id", help="The item's id (runs: the full id or its first characters)")],
    note: str = "",
    project: ProjectOpt = None,
) -> None:
    c = _collection(name, project)
    if kind == "run" and len(item_id) < 36:
        item_id = resolve_run(item_id, project)["id"]
    client.post(f"/v1/collections/{c['id']}/items", {"kind": kind, "id": item_id, "note": note})
    rprint(f"Added {kind} {item_id[:8]} to {name}.")


@collections_app.command("show")
def collections_show(name: str, project: ProjectOpt = None) -> None:
    c = _collection(name, project)
    rprint(f"[bold]{c['name']}[/bold] {c['description']}")
    t = Table("KIND", "ITEM", "STATUS", "RESULT", "NOTE")
    for it in c["items"]:
        res = it.get("result") or {}
        t.add_row(
            it["kind"],
            it["label"],
            it.get("status") or "",
            f"{res['mean_score']:.3f}" if "mean_score" in res else "",
            it["note"],
        )
    console.print(t)


@collections_app.command("list")
def collections_list(project: ProjectOpt = None) -> None:
    p = resolve_project(project)
    for c in client.get(f"/v1/projects/{p['id']}/collections"):
        rprint(f"{c['name']}  ({len(c['items'])} items)  {c['description']}")


@project_app.command("push")
def project_push(
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    message: Annotated[str, typer.Option("--message", "-m")] = "",
    project: ProjectOpt = None,
) -> None:
    """Save the code next to ancore.yaml as the project's next version."""
    import yaml as _yaml

    from ancore_common.bundle import make_bundle

    if not project_file.exists():
        raise fail(f"{project_file} not found")
    p = resolve_project(project)
    key = upload_bundle(p, project_file)
    _, sha, _ = make_bundle(project_file.resolve().parent)
    data = _yaml.safe_load(project_file.read_text()) or {}
    comps = {k: sorted(v) for k, v in data.items() if isinstance(v, dict) and k != "config"}
    v = client.post(
        f"/v1/projects/{p['id']}/versions", {"bundle": key, "sha256": sha, "message": message, "components": comps}
    )
    rprint(f"{p['name']} version [bold]{v['version']}[/bold] ({sha[:12]})")


@project_app.command("versions")
def project_versions(project: ProjectOpt = None) -> None:
    p = resolve_project(project)
    t = Table("VERSION", "SHA", "MESSAGE", "BY", "WHEN")
    for v in client.get(f"/v1/projects/{p['id']}/versions"):
        t.add_row(str(v["version"]), v["sha256"][:12], v["message"], v["created_by"], ago(v["created_at"]))
    console.print(t)


@project_app.command("pull")
def project_pull(
    version: int,
    dest: Annotated[Path, typer.Option(help="Folder to unpack into (must be empty or new)")] = Path("."),
    project: ProjectOpt = None,
) -> None:
    """Download a version's code into a folder."""
    import io
    import tarfile

    import httpx

    p = resolve_project(project)
    v = client.get(f"/v1/projects/{p['id']}/versions/{version}")
    if dest.exists() and any(dest.iterdir()):
        raise fail(f"{dest} is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    data = httpx.get(v["download_url"], timeout=300).content
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    rprint(f"Version {version} of {p['name']} is in {dest} (used by {len(v['runs'])} runs).")


@secrets_app.command("put-org")
def secrets_put_org(
    key: Annotated[str, typer.Option("--key", "-k")],
    value: Annotated[str | None, typer.Option("--value", help="Prompted (hidden) if left out")] = None,
) -> None:
    """Store a secret every project in your org can use (a project secret with the same name wins)."""
    value = value or typer.prompt(f"Value for {key}", hide_input=True)
    client.put(f"/v1/org/secrets/{key}", {"value": value})
    rprint(f"Saved org secret [bold]{key}[/bold].")


@secrets_app.command("list-org")
def secrets_list_org() -> None:
    t = Table("key", "updated")
    for s in client.get("/v1/org/secrets"):
        t.add_row(s["key"], ago(s["updated_at"]))
    console.print(t)


@train_app.command("tag")
def train_tag(
    run_id: str,
    add: Annotated[list[str] | None, typer.Option("--add")] = None,
    remove: Annotated[list[str] | None, typer.Option("--remove")] = None,
    project: ProjectOpt = None,
) -> None:
    """Add or remove tags on a run (list runs by tag in the console or with the API)."""
    r = resolve_run(run_id, project)
    r = client.post(f"/v1/runs/{r['id']}/tags", {"add": add or [], "remove": remove or []})
    rprint(f"{r['id'][:8]} tags: {', '.join(r.get('tags') or []) or 'none'}")


billing_app = typer.Typer(help="What runs cost and how much inference you used.", invoke_without_command=True)


@billing_app.callback()
def billing_show(ctx: typer.Context, days: int = 30) -> None:
    if ctx.invoked_subcommand:
        return
    b = client.get("/v1/billing", params={"days": days})
    r = b["runs"]
    rprint(
        f"[bold]Last {days} days:[/bold] ${r['total_usd']:.2f} over {r['count']} runs, "
        f"{r['gpu_minutes']:.0f} GPU minutes"
    )
    for k, v in r["by_project"].items():
        rprint(f"  {k}: ${v:.2f}")
    m = b["month"]
    if m["budget_usd"]:
        rprint(f"This month: ${m['spent_usd']:.2f} of ${m['budget_usd']:.2f} budget")
    t = Table("MODEL", "REQUESTS", "TOKENS IN", "TOKENS OUT", "ERRORS")
    for u in b["inference"]:
        t.add_row(
            u["model"], str(u["requests"]), str(u["prompt_tokens"]), str(u["completion_tokens"]), str(u["errors"])
        )
    console.print(t)


# --- hosted harnesses -----------------------------------------------------------------------------

harnesses_app = typer.Typer(help="Run your environment + grader as a hosted service.", no_args_is_help=True)


def _harness(name: str, project: str | None) -> dict:
    p = resolve_project(project)
    h = next((x for x in client.get(f"/v1/projects/{p['id']}/harnesses") if x["name"] == name), None)
    if h is None:
        raise fail(f"no hosted harness '{name}'")
    return h


@harnesses_app.command("create")
def harnesses_create(
    name: str,
    env: Annotated[str, typer.Option(help="Environment from ancore.yaml")],
    grader: Annotated[str, typer.Option(help="Grader from ancore.yaml")],
    secret: Annotated[list[str] | None, typer.Option("--secret")] = None,
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    project: ProjectOpt = None,
) -> None:
    """Host your environment and grader (the worker runs them). Use the printed URL with ancore_sdk.remote."""
    from ancore_sdk import AncoreProject, ProjectError

    try:
        proj = AncoreProject(project_file)
        proj.get("environments", env)
        proj.get("graders", grader)
    except ProjectError as e:
        raise fail(str(e)) from e
    p = resolve_project(project)
    body = {
        "name": name,
        "env": env,
        "grader": grader,
        "secrets": secret or [],
        "bundle": upload_bundle(p, project_file),
        "project_file": project_file.name,
    }
    h = client.post(f"/v1/projects/{p['id']}/harnesses", body)
    rprint(
        f"Hosted harness [bold]{name}[/bold] is {h['status']}.\n  url: {h['url']}\n"
        "  ancore.yaml: environments: {mine: {class: ancore_sdk.remote:HttpEnvironment, "
        f"config: {{url: {h['url']}, api_key_env: ANCORE_API_KEY}}}}}}"
    )


@harnesses_app.command("list")
def harnesses_list(project: ProjectOpt = None) -> None:
    p = resolve_project(project)
    t = Table("NAME", "ENV", "GRADER", "STATUS", "URL")
    for h in client.get(f"/v1/projects/{p['id']}/harnesses"):
        t.add_row(h["name"], h["env"], h["grader"], status(h["status"]), h["url"])
    console.print(t)


@harnesses_app.command("start")
def harnesses_start(name: str, project: ProjectOpt = None) -> None:
    hid = _harness(name, project)["id"]
    rprint(f"{name}: {client.post(f'/v1/harnesses/{hid}/start')['status']}")


@harnesses_app.command("stop")
def harnesses_stop(name: str, project: ProjectOpt = None) -> None:
    hid = _harness(name, project)["id"]
    rprint(f"{name}: {client.post(f'/v1/harnesses/{hid}/stop')['status']}")


@harnesses_app.command("delete")
def harnesses_delete(name: str, project: ProjectOpt = None) -> None:
    hid = _harness(name, project)["id"]
    client.call("DELETE", f"/v1/harnesses/{hid}")
    rprint(f"Deleted {name}.")


# --- organization -------------------------------------------------------------------------------

org_app = typer.Typer(help="Members, roles, invites, org settings and your API keys.", no_args_is_help=True)


@org_app.command("members")
def org_members() -> None:
    t = Table("EMAIL", "ROLE", "ACTIVE")
    for m in client.get("/v1/org/members"):
        t.add_row(m["email"], m["role"], "yes" if m["active"] else "no")
    console.print(t)


@org_app.command("invite")
def org_invite(email: str, role: Annotated[str, typer.Option(help="admin, member or viewer")] = "member") -> None:
    """They sign in with Google or SSO and join your org with this role."""
    i = client.post("/v1/org/invites", {"email": email, "role": role})
    rprint(f"Invited {i['email']} as {i['role']}.")


def _member_id(email: str) -> str:
    m = next((x for x in client.get("/v1/org/members") if x["email"] == email.lower()), None)
    if m is None:
        raise fail(f"no member {email}")
    return m["id"]


@org_app.command("role")
def org_role(email: str, role: Annotated[str, typer.Argument(help="owner, admin, member or viewer")]) -> None:
    m = client.call("PATCH", f"/v1/org/members/{_member_id(email)}", json={"role": role})
    rprint(f"{m['email']} is now {m['role']}.")


@org_app.command("deactivate")
def org_deactivate(email: str) -> None:
    """Their keys and sessions stop working; their runs stay."""
    client.call("PATCH", f"/v1/org/members/{_member_id(email)}", json={"active": False})
    rprint(f"Deactivated {email}.")


@org_app.command("zdr-default")
def org_zdr_default(on: Annotated[bool, typer.Option("--on/--off")] = True) -> None:
    """New deployments start with zero data retention."""
    s = client.call("PATCH", "/v1/org/settings", json={"zdr_default": on})
    rprint(f"Zero data retention for new deployments: {'on' if s['zdr_default'] else 'off'}.")


@org_app.command("keys")
def org_keys() -> None:
    """Your API keys (prefix, name, last use)."""
    t = Table("ID", "PREFIX", "NAME", "SEES", "LAST USED", "EXPIRES")
    for k in client.get("/v1/keys"):
        sees = "own projects" if k.get("scope") == "own" else "all projects"
        t.add_row(k["id"][:8], k["prefix"], k["name"], sees, ago(k["last_used_at"]), (k["expires_at"] or "never")[:10])
    console.print(t)


@org_app.command("new-key")
def org_new_key(
    name: str,
    days: Annotated[int | None, typer.Option(help="Expire after N days")] = None,
    all_projects: Annotated[
        bool, typer.Option("--all-projects", help="See all your projects (default: only ones created with this key)")
    ] = False,
) -> None:
    k = client.post("/v1/keys", {"name": name, "days": days, "scope": "all" if all_projects else "own"})
    rprint(f"New key (shown once): [bold]{k['key']}[/bold]")


@org_app.command("revoke-key")
def org_revoke_key(key_id: str) -> None:
    full = next((k["id"] for k in client.get("/v1/keys") if k["id"].startswith(key_id)), None)
    if full is None:
        raise fail("no such key")
    client.call("DELETE", f"/v1/keys/{full}")
    rprint("Revoked.")


@billing_app.command("statement")
def billing_statement(
    month: Annotated[str | None, typer.Argument(help="YYYY-MM (default: this month)")] = None,
    csv: Annotated[Path | None, typer.Option(help="Save as CSV")] = None,
) -> None:
    """A month's line items: GPU runs and inference tokens at your prices."""
    from datetime import UTC, datetime

    month = month or datetime.now(UTC).strftime("%Y-%m")
    if csv:
        import httpx

        from . import config

        r = httpx.get(
            f"{config.api_url()}/v1/billing/statements/{month}",
            params={"format": "csv"},
            headers={"Authorization": f"Bearer {config.api_key()}"},
            timeout=60,
        )
        r.raise_for_status()
        csv.write_text(r.text)
        rprint(f"Saved {csv}")
        return
    st = client.get(f"/v1/billing/statements/{month}")
    t = Table("DATE", "TYPE", "PROJECT", "ITEM", "QTY", "USD")
    for x in st["lines"]:
        t.add_row(
            x["date"] or "",
            x["type"],
            x["project"],
            x["item"],
            f"{x['quantity'] or ''} {x['unit']}",
            f"{x['amount_usd']:.4f}",
        )
    console.print(t)
    rprint(
        f"[bold]{month} ({st['status']}): ${st['total_usd']:.2f}[/bold]  "
        f"(GPU ${st['gpu_usd']:.2f}, inference ${st['inference_usd']:.2f})"
    )
    rprint(f"[dim]{st['note']}[/dim]")


# --- compute targets and project settings -----------------------------------------------------------

compute_app = typer.Typer(help="GPU machines runs can be sent to (one worker per machine).", no_args_is_help=True)


@compute_app.command("add")
def compute_add(
    name: str,
    ssh: Annotated[str, typer.Option(help="user@host:port")],
    gpu: Annotated[str, typer.Option(help="A label, e.g. 'RTX 4090 24GB'")] = "",
    hourly_usd: Annotated[float, typer.Option()] = 0.0,
    max_runtime_min: Annotated[int, typer.Option()] = 180,
    max_cost_usd: Annotated[float, typer.Option()] = 5.0,
    python: Annotated[str, typer.Option()] = "/venv/main/bin/python",
    remote_dir: Annotated[str, typer.Option()] = "/workspace/forge",
) -> None:
    """Register a GPU machine reachable with your SSH key. Then start its worker (printed)."""
    user, _, rest = ssh.rpartition("@")
    host, _, port = rest.partition(":")
    body = {
        "name": name,
        "ssh_host": host,
        "ssh_port": int(port or 22),
        "ssh_user": user or "root",
        "gpu": gpu,
        "hourly_usd": hourly_usd,
        "max_runtime_min": max_runtime_min,
        "max_cost_usd": max_cost_usd,
        "python": python,
        "remote_dir": remote_dir,
    }
    c = client.post("/v1/org/compute", body)
    rprint(
        f"Added [bold]{name}[/bold] ({c['ssh']}). Start its worker with:\n  {c['start_worker']}\n"
        f"Send a project's runs there: ancore project settings --compute {name}"
    )


@compute_app.command("list")
def compute_list() -> None:
    r = client.get("/v1/org/compute")
    t = Table("NAME", "SSH", "GPU", "$/H", "STATUS")

    def state(m: dict) -> str:
        if not m.get("healthy"):
            return f"[red]down[/red] {(m.get('problem') or '')[:50]}"
        doing = "serving" if m.get("serving") else ""
        if m.get("busy_run_id"):
            doing = (doing + ", " if doing else "") + f"running {m['busy_run_id'][:8]}"
        return f"[green]up[/green] {doing or 'idle'}"

    dm = r.get("default_machine") or {}
    t.add_row("(default)", r["default"], dm.get("detected_gpu", ""), "", state(dm))
    for c in r["targets"]:
        t.add_row(c["name"], c["ssh"], c["gpu"] or c.get("detected_gpu", ""), f"{c['hourly_usd']:.3f}", state(c))
    console.print(t)
    rprint(f"[dim]Data: {r['storage']['backend']} storage at {r['storage']['where']}[/dim]")


@compute_app.command("remove")
def compute_remove(name: str) -> None:
    client.call("DELETE", f"/v1/org/compute/{name}")
    rprint(f"Removed {name}.")


@project_app.command("settings")
def project_settings_cmd(
    compute: Annotated[str | None, typer.Option(help="GPU machine for this project's runs ('' = default)")] = None,
    harness: Annotated[str | None, typer.Option(help="Where eval code runs: worker, hosted or remote")] = None,
    project: ProjectOpt = None,
) -> None:
    """Show or change where this project's work runs."""
    p = resolve_project(project)
    if compute is None and harness is None:
        s = client.get(f"/v1/projects/{p['id']}/settings")
    else:
        body = {k: v for k, v in (("compute", compute), ("harness", harness)) if v is not None}
        s = client.call("PATCH", f"/v1/projects/{p['id']}/settings", json=body)
    rprint(
        f"{p['name']}: runs on [bold]{s['compute'] or 'the default machine'}[/bold], eval code runs on {s['harness']}"
    )


# --- API keys on request -------------------------------------------------------------------------


@org_app.command("requests")
def org_requests(
    status_: Annotated[str, typer.Option("--status", help="pending, approved or rejected")] = "pending",
) -> None:
    """API key requests from the sign-in page (admins of the main org)."""
    t = Table("ID", "EMAIL", "NAME", "REASON", "STATUS", "ASKED")
    for r in client.get("/v1/org/access-requests", params={"status": status_}):
        t.add_row(r["id"][:8], r["email"], r["name"], (r["reason"] or "")[:60], r["status"], ago(r["created_at"]))
    console.print(t)


def _request_id(prefix: str) -> str:
    found = [
        r["id"]
        for r in client.get("/v1/org/access-requests", params={"status": "pending"})
        if r["id"].startswith(prefix)
    ]
    if len(found) != 1:
        raise fail(f"{'no' if not found else 'more than one'} pending request starts with '{prefix}'")
    return found[0]


@org_app.command("approve")
def org_approve(
    request_id: str,
    join: Annotated[
        str | None,
        typer.Option(help="Join your org with this role (admin, member, viewer) instead of their own workspace"),
    ] = None,
    note: str = "",
) -> None:
    body = {"workspace": "join", "role": join, "note": note} if join else {"workspace": "own", "note": note}
    r = client.post(f"/v1/org/access-requests/{_request_id(request_id)}/approve", body)
    rprint(
        f"Approved {r['email']} ({'joins as ' + r['role'] if join else 'their own workspace'}). "
        "They collect the key on the sign-in page."
    )


@org_app.command("reject")
def org_reject(request_id: str, note: str = "") -> None:
    r = client.post(f"/v1/org/access-requests/{_request_id(request_id)}/reject", {"note": note})
    rprint(f"Rejected {r['email']}.")


@org_app.command("all-keys")
def org_all_keys(revoked: Annotated[bool, typer.Option("--revoked", help="Include removed keys")] = False) -> None:
    """Every API key of your members and of people who got keys through requests (admins)."""
    t = Table("ID", "PERSON", "KEY", "SEES", "STATUS", "LAST USED", "EXPIRES")
    for k in client.get("/v1/org/keys", params={"revoked": revoked}):
        t.add_row(
            k["id"][:8],
            k["email"],
            f"{k['prefix']}… {k['name']}",
            "own" if k["scope"] == "own" else "all",
            k["status"],
            ago(k["last_used_at"]),
            (k["expires_at"] or "never")[:10],
        )
    console.print(t)


def _org_key_id(prefix: str) -> str:
    found = [k["id"] for k in client.get("/v1/org/keys") if k["id"].startswith(prefix) or k["prefix"] == prefix]
    if len(found) != 1:
        raise fail(f"{'no' if not found else 'more than one'} key matches '{prefix}'")
    return found[0]


@org_app.command("give-key")
def org_give_key(
    email: str,
    name: Annotated[str, typer.Option(help="Key name")] = "api key",
    join: Annotated[
        str | None, typer.Option(help="New person joins your org with this role (default: own workspace)")
    ] = None,
    all_projects: Annotated[bool, typer.Option("--all-projects")] = False,
    days: Annotated[int | None, typer.Option()] = None,
) -> None:
    """Generate a key for someone (an existing person, or a new one by email). Shown once."""
    existing = next((k["user_id"] for k in client.get("/v1/org/keys") if k["email"] == email.lower()), None)
    body: dict = {"name": name, "scope": "all" if all_projects else "own", "days": days}
    if existing:
        body["user_id"] = existing
    else:
        body.update(email=email, workspace="join" if join else "own", role=join or "member")
    k = client.post("/v1/org/keys", body)
    rprint(f"Key for {k['email']} (shown once): [bold]{k['key']}[/bold]")


@org_app.command("edit-key")
def org_edit_key(
    key: Annotated[str, typer.Argument(help="Key id or prefix, e.g. ancore_ab12")],
    name: str | None = None,
    scope: Annotated[str | None, typer.Option(help="own or all")] = None,
    days: Annotated[int | None, typer.Option(help="Expire N days from now")] = None,
    no_expiry: Annotated[bool, typer.Option("--no-expiry")] = False,
) -> None:
    body = {"name": name, "scope": scope, "days": days, "no_expiry": no_expiry}
    k = client.call("PATCH", f"/v1/org/keys/{_org_key_id(key)}", json={k: v for k, v in body.items() if v is not None})
    rprint(f"{k['prefix']}… {k['name']}: sees {k['scope']} projects, expires {k['expires_at'] or 'never'}")


@org_app.command("remove-key")
def org_remove_key(key: Annotated[str, typer.Argument(help="Key id or prefix")]) -> None:
    client.call("DELETE", f"/v1/org/keys/{_org_key_id(key)}")
    rprint("Removed.")


# --- credits ------------------------------------------------------------------------------------------

credits_app = typer.Typer(
    help="Your credit balance, buying credit, and (admins) granting it.", invoke_without_command=True
)


@credits_app.callback()
def credits_show(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand:
        return
    c = client.get("/v1/credits")
    if not c["enabled"]:
        rprint("Credits are off on this server; runs aren't charged.")
        return
    bal = "not charged (owner/admin)" if c["exempt"] else f"${c['balance_usd']:.2f}"
    rprint(
        f"Balance: [bold]{bal}[/bold]  "
        f"(training is charged at {c['markup']}x GPU cost; ${c['min_start_usd']:.2f} needed to start)"
    )
    for e in c["entries"][:10]:
        rprint(f"  {ago(e['created_at']):>8}  {e['kind']:<8} {e['usd']:+.2f}  {e['note']}")


@credits_app.command("deposit")
def credits_deposit(
    chain: Annotated[str | None, typer.Option(help="robinhood, ethereum, base or solana (default: all)")] = None,
) -> None:
    """How to add credit: send USDG (Robinhood Chain) or USDC (Ethereum, Base, Solana) from a wallet you linked."""
    c = client.get("/v1/credits")
    shown = [x for x in c.get("chains", []) if not chain or x["key"] == chain]
    if not shown:
        raise fail("deposits aren't set up on this server" if not chain else f"no deposits on '{chain}' here")
    for x in shown:
        tag = "  (default)" if x["key"] == c.get("default_chain") else ""
        settle = "when finalized" if x["kind"] == "solana" else f"after {x['confirmations']} confirmations"
        rprint(f"[bold]{x['symbol']} on {x['name']}[/bold]{tag}: send to {x['deposit_address']}")
        rprint(f"  token {x['token']} · credited {settle} · min ${c['min_deposit_usd']} · 1 {x['symbol']} = $1")
    kinds = {w["kind"] for w in c["wallets"]}
    if c["wallets"]:
        rprint("Linked wallets: " + ", ".join(f"{w['address']} ({w['kind']})" for w in c["wallets"]))
    if not kinds or (any(x["kind"] == "solana" for x in shown) and "solana" not in kinds):
        rprint("[yellow]Link the wallet you send from first[/yellow] (Credits page in the console: sign a message).")
    for d in c["deposits"][:10]:
        rprint(
            f"  {ago(d['created_at']):>8}  {d['amount']:>8} {d['symbol']:<4} {d['chain']:<9} "
            f"{d['status']:<10} {d['url']}"
        )


@credits_app.command("claim")
def credits_claim(
    tx_hash: str,
    chain: Annotated[str | None, typer.Option(help="robinhood, ethereum, base or solana")] = None,
) -> None:
    """Check a deposit now instead of waiting for the watcher."""
    body = {"tx_hash": tx_hash, **({"chain": chain} if chain else {})}
    for d in client.post("/v1/credits/deposits", body):
        rprint(f"{d['amount']} {d['symbol']} on {d['chain_name']}: {d['status']}")


@org_app.command("grant")
def org_grant(email: str, usd: float, note: str = "") -> None:
    """Add credit to someone (negative takes it away)."""
    people = client.get("/v1/org/credits")["people"]
    target = next((p for p in people if p["email"] == email.lower()), None)
    if target is None:
        raise fail(f"no one called {email}")
    r = client.post("/v1/org/credits/grant", {"user_id": target["user_id"], "usd": usd, "note": note})
    rprint(f"{email}: balance ${r['balance_usd']:.2f}")

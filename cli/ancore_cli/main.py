"""Ancore: train, eval and serve open models on rented GPUs."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Annotated, Any

import typer
from rich import print as rprint
from rich.console import Console
from rich.table import Table

from ancore_common.bundle import make_bundle
from ancore_common.jsonl import BadLine, validate
from ancore_sdk import AncoreProject, ProjectError

from . import client, config
from .client import fail
from .evals import eval_app

app = typer.Typer(help=__doc__, no_args_is_help=True, rich_markup_mode="rich")
project_app = typer.Typer(help="Create and pick projects.", no_args_is_help=True)
secrets_app = typer.Typer(help="Store API tokens for your runs (encrypted on the server).", no_args_is_help=True)
datasets_app = typer.Typer(help="Training and eval datasets.", no_args_is_help=True)
train_app = typer.Typer(help="Start, watch and stop training runs.", no_args_is_help=True)
app.add_typer(project_app, name="project")
app.add_typer(secrets_app, name="secrets")
app.add_typer(datasets_app, name="datasets")
app.add_typer(train_app, name="train")
app.add_typer(eval_app, name="eval")
checkpoints_app = typer.Typer(help="Promote checkpoints so they can be deployed.", no_args_is_help=True)
inference_app = typer.Typer(help="Deploy checkpoints behind an OpenAI-compatible endpoint.", no_args_is_help=True)
app.add_typer(checkpoints_app, name="checkpoints")
app.add_typer(inference_app, name="inference")
routers_app = typer.Typer(
    help="Split traffic between deployments, shadow test, and rate-limit keys.", no_args_is_help=True
)
app.add_typer(routers_app, name="routers")

console = Console()
ACTIVE = {"queued", "provisioning", "running"}
STATUS_COLOR = {
    "queued": "white",
    "provisioning": "yellow",
    "running": "blue",
    "succeeded": "green",
    "failed": "red",
    "cancelled": "dim",
    "pending": "yellow",
    "ready": "green",
}
ProjectOpt = Annotated[str | None, typer.Option("--project", "-p", help="Project name (default: ancore project use)")]


def status(s: str) -> str:
    return f"[{STATUS_COLOR.get(s, 'white')}]{s}[/]"


def ago(iso: str | None) -> str:
    if not iso:
        return "—"
    from datetime import UTC, datetime

    s = (datetime.now(UTC) - datetime.fromisoformat(iso)).total_seconds()
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= size:
            return f"{int(s // size)}{unit} ago"
    return f"{int(max(s, 0))}s ago"


def resolve_project(name: str | None) -> dict:
    name = name or config.current_project()
    if not name:
        raise fail("no project chosen. Run [bold]ancore project init <name>[/bold] or pass --project.")
    for p in client.get("/v1/projects"):
        if p["name"] == name:
            return p
    raise fail(f"project '{name}' not found. See [bold]ancore project list[/bold].")


def resolve_run(run_id: str, project: str | None = None) -> dict:
    """Accepts a full run id or its first characters (as shown in tables)."""
    if len(run_id) == 36:
        return client.get(f"/v1/runs/{run_id}")
    p = resolve_project(project)
    matches = [r for r in client.get(f"/v1/projects/{p['id']}/runs") if r["id"].startswith(run_id)]
    if len(matches) != 1:
        raise fail(f"{'no' if not matches else 'more than one'} run in '{p['name']}' starts with '{run_id}'")
    return matches[0]


# --- account -----------------------------------------------------------------


@app.command()
def login(
    api_url: Annotated[str, typer.Option(help="Ancore API address")] = config.DEFAULT_URL,
    key: Annotated[str | None, typer.Option(help="API key (prompted, hidden, if left out)")] = None,
) -> None:
    """Save your API key in ~/.ancore (only readable by you)."""
    key = key or typer.prompt("API key", hide_input=True)
    cfg = config.load()
    old = {k: cfg.get(k) for k in ("api_url", "api_key")}
    cfg.update(api_url=api_url.rstrip("/"), api_key=key.strip())
    config.save(cfg)
    try:
        me = client.get("/v1/me")
    except typer.Exit:
        cfg.update(old)
        config.save(cfg)
        raise
    rprint(f"[green]Logged in[/green] as {me['email']} (org {me['org_name']}). Key saved in {config.config_dir()}")


@app.command()
def logout() -> None:
    """Forget the saved API key."""
    cfg = config.load()
    cfg.pop("api_key", None)
    config.save(cfg)
    rprint("Logged out.")


@app.command()
def whoami() -> None:
    """Show who your API key belongs to."""
    me = client.get("/v1/me")
    proj = config.current_project()
    rprint(f"{me['email']} in org [bold]{me['org_name']}[/bold]" + (f", project [bold]{proj}[/bold]" if proj else ""))


@app.command()
def health() -> None:
    """Check that the Ancore API is up."""
    client.call("GET", "/health", need_key=False)
    rprint(f"[green]ok[/green] {config.api_url()}")


# --- projects ----------------------------------------------------------------


@project_app.command("init")
def project_init(name: str) -> None:
    """Create a project (if needed) and make it the current one."""
    existing = [p for p in client.get("/v1/projects") if p["name"] == name]
    if not existing:
        client.post("/v1/projects", {"name": name})
        rprint(f"Created project [bold]{name}[/bold].")
    cfg = config.load()
    cfg["project"] = name
    config.save(cfg)
    rprint(f"Current project: [bold]{name}[/bold]")


@project_app.command("use")
def project_use(name: str) -> None:
    """Switch the current project."""
    resolve_project(name)
    cfg = config.load()
    cfg["project"] = name
    config.save(cfg)
    rprint(f"Current project: [bold]{name}[/bold]")


@project_app.command("list")
def project_list() -> None:
    """List your projects."""
    current = config.current_project()
    t = Table("", "name", "created")
    for p in client.get("/v1/projects"):
        t.add_row("*" if p["name"] == current else "", p["name"], ago(p["created_at"]))
    console.print(t)


@project_app.command("delete")
def project_delete(name: str, yes: Annotated[bool, typer.Option("--yes", "-y")] = False) -> None:
    """Delete a project and everything in it."""
    p = resolve_project(name)
    if not yes:
        typer.confirm(f"Delete project '{name}' with all its runs, datasets and secrets?", abort=True)
    client.delete(f"/v1/projects/{p['id']}")
    cfg = config.load()
    if cfg.get("project") == name:
        cfg.pop("project")
        config.save(cfg)
    rprint(f"Deleted project {name}.")


# --- secrets -----------------------------------------------------------------


@secrets_app.command("put")
def secrets_put(
    key: Annotated[str, typer.Option("--key", "-k", help="e.g. HF_TOKEN")],
    value: Annotated[str | None, typer.Option("--value", help="Prompted (hidden) if left out")] = None,
    project: ProjectOpt = None,
) -> None:
    """Store or replace a secret. Leave out --value to type it hidden."""
    value = value or typer.prompt(f"Value for {key}", hide_input=True)
    p = resolve_project(project)
    client.put(f"/v1/projects/{p['id']}/secrets/{key}", {"value": value})
    rprint(f"Saved secret [bold]{key}[/bold] in {p['name']}.")


@secrets_app.command("list")
def secrets_list(project: ProjectOpt = None) -> None:
    """List secret names (values are never shown)."""
    p = resolve_project(project)
    t = Table("key", "updated")
    for s in client.get(f"/v1/projects/{p['id']}/secrets"):
        t.add_row(s["key"], ago(s["updated_at"]))
    console.print(t)


@secrets_app.command("delete")
def secrets_delete(key: str, project: ProjectOpt = None) -> None:
    """Delete a secret."""
    p = resolve_project(project)
    client.delete(f"/v1/projects/{p['id']}/secrets/{key}")
    rprint(f"Deleted secret {key}.")


# --- datasets ----------------------------------------------------------------


@datasets_app.command("upload")
def datasets_upload(
    file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
    name: Annotated[str, typer.Option("--name", "-n")],
    kind: Annotated[str, typer.Option("--kind", help="train or eval")] = "train",
    replace: Annotated[bool, typer.Option("--replace", help="Overwrite a ready dataset with this name")] = False,
    project: ProjectOpt = None,
) -> None:
    """Check a JSONL file, upload it, and wait until the server marks it ready."""
    if kind not in ("train", "eval"):
        raise fail("--kind must be train or eval")
    try:
        rows = validate(file, kind)
    except BadLine as e:
        raise fail(f"{file}: {e}") from e
    size = file.stat().st_size
    rprint(f"{file.name}: [green]{rows:,} valid rows[/green], {size / 1e6:.1f} MB")

    p = resolve_project(project)
    existing = [d for d in client.get(f"/v1/projects/{p['id']}/datasets") if d["name"] == name]
    if existing:
        d = existing[0]
        if d["kind"] != kind:
            raise fail(f"dataset '{name}' already exists as a {d['kind']} dataset")
        if d["status"] == "ready" and not replace:
            raise fail(f"dataset '{name}' is already uploaded. Pass --replace to overwrite it.")
    else:
        d = client.post(f"/v1/projects/{p['id']}/datasets", {"name": name, "kind": kind})

    link = client.post(f"/v1/datasets/{d['id']}/upload")
    with console.status("Uploading…"):
        client.upload_file(link["url"], file, size)
    with console.status("Checking on the server…"):
        d = client.post(f"/v1/datasets/{d['id']}/finalize")
    if d["status"] != "ready":
        raise fail(f"server rejected the file: {d['error']}")
    rprint(f"Dataset [bold]{name}[/bold] is {status(d['status'])} with {d['row_count']:,} rows.")


@datasets_app.command("preview")
def datasets_preview(
    name: str, rows: Annotated[int, typer.Option("--rows", "-n")] = 3, project: ProjectOpt = None
) -> None:
    """Show the first rows of a dataset."""
    p = resolve_project(project)
    match = [d for d in client.get(f"/v1/projects/{p['id']}/datasets") if d["name"] == name]
    if not match:
        raise fail(f"dataset '{name}' not found")
    for row in client.get(f"/v1/datasets/{match[0]['id']}/preview", params={"limit": rows}):
        console.print_json(json.dumps(row))


@datasets_app.command("list")
def datasets_list(project: ProjectOpt = None) -> None:
    """List datasets in the project."""
    p = resolve_project(project)
    t = Table("name", "kind", "status", "rows", "created")
    for d in client.get(f"/v1/projects/{p['id']}/datasets"):
        rows = f"{d['row_count']:,}" if d["row_count"] is not None else "—"
        t.add_row(d["name"], d["kind"], status(d["status"]), rows, ago(d["created_at"]))
    console.print(t)


@datasets_app.command("delete")
def datasets_delete(name: str, project: ProjectOpt = None) -> None:
    """Delete a dataset."""
    p = resolve_project(project)
    match = [d for d in client.get(f"/v1/projects/{p['id']}/datasets") if d["name"] == name]
    if not match:
        raise fail(f"dataset '{name}' not found")
    client.delete(f"/v1/datasets/{match[0]['id']}")
    rprint(f"Deleted dataset {name}.")


# --- training ----------------------------------------------------------------


def _parse_set(items: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items:
        k, sep, v = item.partition("=")
        if not sep:
            raise fail(f"--set expects key=value, got '{item}'")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


@train_app.command("run")
def train_run(
    model: Annotated[str, typer.Option(help="e.g. Qwen/Qwen3-0.6B")],
    train_dataset: Annotated[str, typer.Option("--train-dataset", help="Dataset name in this project")],
    method: Annotated[str, typer.Option(help="sft or grpo")] = "sft",
    eval_dataset: Annotated[str | None, typer.Option("--eval-dataset")] = None,
    config_file: Annotated[
        Path | None,
        typer.Option("--config", exists=True, dir_okay=False, help="JSON spec, like trainer/configs/*.json"),
    ] = None,
    set_: Annotated[list[str] | None, typer.Option("--set", help="Override a spec field, key=value")] = None,
    agent: Annotated[str | None, typer.Option(help="With --eval-dataset: eval the result with this agent")] = None,
    env: Annotated[str | None, typer.Option(help="With --eval-dataset: environment")] = None,
    grader: Annotated[str | None, typer.Option(help="With --eval-dataset: grader")] = None,
    harness: Annotated[str | None, typer.Option(help="Harness from ancore.yaml (GRPO reward, and the eval)")] = None,
    project_file: Annotated[Path, typer.Option(help="ancore.yaml that registers agent/env/grader")] = Path(
        "ancore.yaml"
    ),
    teacher_url: Annotated[str | None, typer.Option(help="distill: teacher's OpenAI-compatible base URL")] = None,
    teacher_model: Annotated[str | None, typer.Option(help="distill: teacher model name")] = None,
    teacher_key_secret: Annotated[
        str | None, typer.Option(help="distill: project secret holding the teacher's API key")
    ] = None,
    teacher_system: Annotated[str | None, typer.Option(help="distill: guidance only the teacher sees")] = None,
    mix: Annotated[
        list[str] | None, typer.Option("--mix", help="Add another dataset, name or name:N rows (repeatable)")
    ] = None,
    in_order: Annotated[bool, typer.Option("--in-order", help="Keep dataset order (a curriculum)")] = False,
    from_checkpoint: Annotated[str | None, typer.Option(help="Warm start from this checkpoint's adapter")] = None,
    from_hf: Annotated[str | None, typer.Option(help="Warm start from a Hugging Face LoRA adapter, repo[@rev]")] = None,
    lr_schedule: Annotated[str | None, typer.Option(help="cosine, linear, constant or inverse_sqrt")] = None,
    eval_every: Annotated[int | None, typer.Option(help="Held-out loss every N steps")] = None,
    keep_checkpoints: Annotated[
        int | None, typer.Option(help="Keep N step checkpoints (each is stored and, with an eval, evaluated)")
    ] = None,
    tensorboard: Annotated[bool, typer.Option("--tensorboard", help="Also write TensorBoard logs")] = False,
    secret: Annotated[
        list[str] | None, typer.Option("--secret", help="Project secret for the trainer, e.g. HF_TOKEN")
    ] = None,
    hinter: Annotated[str | None, typer.Option(help="opsd: hinter from ancore.yaml (else each row's 'hint')")] = None,
    opsd_mode: Annotated[
        str,
        typer.Option(help="opsd: online, one_step, offline, or eval (reverse KL of --from-checkpoint, no training)"),
    ] = "online",
    labels: Annotated[str | None, typer.Option(help="decision: comma-separated labels, e.g. yes,no")] = None,
    project: ProjectOpt = None,
) -> None:
    """Queue a training run (sft, grpo, distill, opsd or decision).
    With --eval-dataset and --agent/--env/--grader, the final
    checkpoint is evaluated."""
    if method not in ("sft", "grpo", "distill", "opsd", "decision"):
        raise fail("--method must be sft, grpo, distill, opsd or decision")
    p = resolve_project(project)
    names = {d["name"] for d in client.get(f"/v1/projects/{p['id']}/datasets")}
    for ds in filter(None, (train_dataset, eval_dataset)):
        if ds not in names:
            raise fail(f"dataset '{ds}' is not in project '{p['name']}'. Upload it with ancore datasets upload.")
    spec: dict[str, Any] = json.loads(config_file.read_text()) if config_file else {}
    spec.pop("output_dir", None)  # the platform decides where outputs go
    spec.update(model=model, dataset=train_dataset)
    if method == "distill":
        if not (teacher_url and teacher_model):
            raise fail("distill needs --teacher-url and --teacher-model")
        spec["teacher"] = {
            "base_url": teacher_url,
            "model": teacher_model,
            **({"api_key_secret": teacher_key_secret} if teacher_key_secret else {}),
            **({"system_prompt": teacher_system} if teacher_system else {}),
        }
    if method == "grpo":
        if not ((env and grader) or harness):
            raise fail("GRPO needs --harness, or --env and --grader: your grader's score is the reward")
        reward = eval_spec(
            p,
            project_file,
            agent or "",
            env or "",
            grader or "",
            None,
            train_dataset,
            need_agent=False,
            harness=harness,
        )
        spec.update({k: reward[k] for k in ("env", "grader", "harness", "bundle", "project_file") if k in reward})
    if eval_dataset:
        spec["eval_dataset"] = eval_dataset
        if harness:
            spec["eval"] = eval_spec(p, project_file, "", "", "", None, eval_dataset, harness=harness)
        elif agent and env and grader:
            spec["eval"] = eval_spec(p, project_file, agent, env, grader, None, eval_dataset)
        elif agent or env or grader:
            raise fail("give all of --agent, --env and --grader to evaluate the trained model")
    if method == "opsd":
        spec["mode"] = opsd_mode
        if hinter or (grader and opsd_mode == "offline"):
            try:
                proj = AncoreProject(project_file)
                if hinter:
                    proj.get("hinters", hinter)
                if grader:
                    proj.get("graders", grader)
            except ProjectError as e:
                raise fail(str(e)) from e
            spec.update(bundle=upload_bundle(p, project_file), project_file=project_file.name)
            spec.update({k: v for k, v in (("hinter", hinter), ("grader", grader)) if v})
    if method == "decision":
        if not labels:
            raise fail("decision models need --labels, e.g. --labels yes,no")
        spec["labels"] = [x.strip() for x in labels.split(",") if x.strip()]
    if mix:
        parts = [{"name": train_dataset}]
        for m in mix:
            name, _, n = m.partition(":")
            if name not in names:
                raise fail(f"dataset '{name}' is not in project '{p['name']}'")
            parts.append({"name": name, **({"num_tasks": int(n)} if n else {})})
        spec["datasets"] = parts
    extra = {
        "shuffle": False if in_order else None,
        "from_checkpoint": from_checkpoint,
        "from_hf": from_hf,
        "lr_scheduler": lr_schedule,
        "eval_every": eval_every,
        "keep_checkpoints": keep_checkpoints,
        "tensorboard": True if tensorboard else None,
        "secrets": secret,
    }
    spec.update({k: v for k, v in extra.items() if v is not None})
    spec.update(_parse_set(set_ or []))
    try:
        e = client.post(f"/v1/projects/{p['id']}/runs/estimate", {"kind": method, "spec": spec})
    except Exception:  # noqa: BLE001 - an estimate is a courtesy; the run request below says what's wrong
        e = {}
    if est := e.get("estimate"):
        cost = f"${est['credit_usd']:.2f} of credit" if e.get("charged") else f"${est['gpu_usd']:.3f} GPU cost"
        rprint(f"Estimated: {est['steps']} steps, about {max(1, est['seconds'] // 60)} min, {cost} ({est['basis']}).")
    run = client.post(f"/v1/projects/{p['id']}/runs", {"kind": method, "spec": spec})
    rprint(f"Queued {method} run [bold]{run['id'][:8]}[/bold] on {model} with dataset {train_dataset}.")
    rprint(f"Follow it with: [bold]ancore train logs {run['id'][:8]} -f[/bold]")


@train_app.command("list")
def train_list(project: ProjectOpt = None) -> None:
    """List runs in the project, newest first."""
    p = resolve_project(project)
    t = Table("run", "kind", "model", "status", "created")
    for r in client.get(f"/v1/projects/{p['id']}/runs"):
        t.add_row(r["id"][:8], r["kind"], str(r["spec"].get("model", "—")), status(r["status"]), ago(r["created_at"]))
    console.print(t)


@train_app.command("get")
def train_get(run_id: str, project: ProjectOpt = None) -> None:
    """Show one run, including its full spec."""
    r = resolve_run(run_id, project)
    rprint(f"[bold]{r['id']}[/bold]  {r['kind']}  {status(r['status'])}  created {ago(r['created_at'])}")
    if r["error"]:
        rprint(f"[red]{r['error']}[/red]")
    console.print_json(json.dumps(r["spec"]))


@train_app.command("logs")
def train_logs(
    run_id: str,
    follow: Annotated[bool, typer.Option("--follow", "-f", help="Keep printing until the run ends")] = False,
    project: ProjectOpt = None,
) -> None:
    """Print a run's log events."""
    r = resolve_run(run_id, project)
    last = 0
    while True:
        for e in client.get(f"/v1/runs/{r['id']}/events", params={"after_id": last}):
            last = e["id"]
            color = {"error": "red", "warning": "yellow"}.get(e["level"], "")
            t = e["time"][11:19]
            rprint(f"[dim]{t}[/dim] " + (f"[{color}]{e['message']}[/]" if color else e["message"]))
        if not follow:
            return
        r = client.get(f"/v1/runs/{r['id']}")
        if r["status"] not in ACTIVE:
            rprint(f"Run ended: {status(r['status'])}")
            return
        time.sleep(2)


@train_app.command("checkpoints")
def train_checkpoints(run_id: str, project: ProjectOpt = None) -> None:
    """List a run's checkpoints."""
    r = resolve_run(run_id, project)
    t = Table("step", "metrics", "location", "saved")
    for c in client.get(f"/v1/runs/{r['id']}/checkpoints"):
        metrics = "  ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in c["metrics"].items())
        t.add_row(str(c["step"]) + (" ★" if c["promoted"] else ""), metrics, c["r2_prefix"], ago(c["created_at"]))
    console.print(t)


@train_app.command("stop")
def train_stop(run_id: str, project: ProjectOpt = None) -> None:
    """Cancel a run."""
    r = resolve_run(run_id, project)
    r = client.post(f"/v1/runs/{r['id']}/cancel")
    rprint(f"Run {r['id'][:8]} is now {status(r['status'])}.")


# --- evals on the platform -------------------------------------------------------


def upload_bundle(p: dict, project_file: Path) -> str:
    """Upload the code next to ancore.yaml (once per unique content); returns its storage key."""
    blob, sha, skipped = make_bundle(project_file.resolve().parent)
    for name in skipped:
        rprint(f"[yellow]skipped {name} (over 20 MB; code bundles are for code)[/yellow]")
    b = client.post(f"/v1/projects/{p['id']}/bundles", {"sha256": sha})
    if not b["exists"]:
        with tempfile.NamedTemporaryFile(suffix=".tgz") as f:
            f.write(blob)
            f.flush()
            client.upload_file(b["upload_url"], f.name, len(blob))
        rprint(f"Uploaded code bundle {sha[:12]} ({len(blob) / 1024:.0f} KB)")
    return b["key"]


def eval_spec(
    p: dict,
    project_file: Path,
    agent: str,
    env: str,
    grader: str,
    user: str | None,
    dataset: str,
    need_agent: bool = True,
    need_env: bool = True,
    harness: str | None = None,
) -> dict:
    if not project_file.exists():
        raise fail(f"{project_file} not found. Pass --project-file path/to/ancore.yaml")
    if harness:
        try:
            AncoreProject(project_file).harness(harness)
        except ProjectError as e:
            raise fail(str(e)) from e
        return {
            "harness": harness,
            "dataset": dataset,
            "bundle": upload_bundle(p, project_file),
            "project_file": project_file.name,
        }
    if not (grader and (env or not need_env) and (agent or not need_agent)):
        raise fail("give --harness, or --agent, --env and --grader")
    try:  # catch typos before anything is uploaded
        proj = AncoreProject(project_file)
        if need_agent:
            proj.get("agents", agent)
        if need_env:
            proj.get("environments", env)
        proj.get("graders", grader)
        if user:
            proj.get("users", user)
    except ProjectError as e:
        raise fail(str(e)) from e
    spec = {
        "agent": agent,
        "env": env,
        "grader": grader,
        "dataset": dataset,
        "bundle": upload_bundle(p, project_file),
        "project_file": project_file.name,
    }
    if user:
        spec["user"] = user
    return spec


@eval_app.command("run")
def eval_run(
    dataset: Annotated[str, typer.Option(help="Dataset name in this project")],
    harness: Annotated[str | None, typer.Option(help="Harness from ancore.yaml (agent + env + grader in one)")] = None,
    agent: Annotated[str | None, typer.Option()] = None,
    env: Annotated[str | None, typer.Option()] = None,
    grader: Annotated[str | None, typer.Option()] = None,
    model: Annotated[str | None, typer.Option(help="Base model, e.g. Qwen/Qwen3-0.6B")] = None,
    checkpoint: Annotated[str | None, typer.Option(help="Checkpoint id to evaluate")] = None,
    run: Annotated[str | None, typer.Option("--run", help="Evaluate this training run's final checkpoint")] = None,
    user: Annotated[str | None, typer.Option(help="Simulated user for multi-turn tasks")] = None,
    project_file: Annotated[Path, typer.Option(help="ancore.yaml that registers the classes")] = Path("ancore.yaml"),
    limit: Annotated[int | None, typer.Option(help="Only the first N tasks")] = None,
    concurrency: Annotated[int, typer.Option()] = 4,
    max_tokens: Annotated[int, typer.Option()] = 512,
    pass_threshold: Annotated[float, typer.Option()] = 1.0,
    secret: Annotated[
        list[str] | None, typer.Option("--secret", help="Project secret your code may read (e.g. a judge key)")
    ] = None,
    num_samples: Annotated[int, typer.Option(help="Answers per task (reports pass@k)")] = 1,
    temperature: Annotated[
        float | None, typer.Option(help="Sampling temperature (default 0, or 0.7 with samples)")
    ] = None,
    max_retries: Annotated[int, typer.Option(help="Rerun an episode that errored, up to N times")] = 2,
    on_error: Annotated[str, typer.Option(help="record (keep going) or raise (stop at the first error)")] = "record",
    sets: Annotated[
        Path | None, typer.Option(help="YAML/JSON list of extra eval sets [{name, agent, env, grader, dataset}]")
    ] = None,
    hinter: Annotated[
        str | None, typer.Option(help="Evaluate a hint: run the tasks without and with this hinter's hint")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Queue an eval on the GPU: the model is served there and your code scores every task."""
    if sum(x is not None for x in (model, checkpoint, run)) != 1:
        raise fail("give exactly one of --model, --checkpoint or --run")
    p = resolve_project(project)
    if run:
        r = resolve_run(run, project)
        stored = [c for c in client.get(f"/v1/runs/{r['id']}/checkpoints") if c["r2_prefix"].startswith("runs/")]
        if not stored:
            raise fail(f"run {run} has no finished checkpoint yet")
        checkpoint = stored[-1]["id"]
    spec = eval_spec(p, project_file, agent or "", env or "", grader or "", user, dataset, harness=harness)
    spec.update(concurrency=concurrency, max_tokens=max_tokens, pass_threshold=pass_threshold, secrets=secret or [])
    spec.update(num_samples=num_samples, max_retries=max_retries, on_error=on_error)
    if temperature is not None:
        spec["temperature"] = temperature
    if sets:
        import yaml

        extra = yaml.safe_load(sets.read_text())
        if not isinstance(extra, list):
            raise fail("--sets must be a list of {name, agent, env, grader, dataset}")
        first = {"harness": harness} if harness else {"agent": agent, "env": env, "grader": grader}
        spec["sets"] = [{"name": "main", **first, "dataset": dataset}, *extra]
    if hinter:
        try:
            AncoreProject(project_file).get("hinters", hinter)
        except ProjectError as e:
            raise fail(str(e)) from e
        spec["sets"] = [*(spec.get("sets") or [{"name": "no_hint"}]), {"name": "with_hint", "hinter": hinter}]
    if limit:
        spec["limit"] = limit
    if model:
        spec["model"] = model
    if checkpoint:
        spec["checkpoint_id"] = checkpoint
    r = client.post(f"/v1/projects/{p['id']}/runs", {"kind": "eval", "spec": spec})
    target = f"checkpoint {checkpoint[:8]}" if checkpoint else model
    rprint(f"Queued eval [bold]{r['id'][:8]}[/bold] of {target} on dataset {dataset}.")
    rprint(f"Follow it with: [bold]ancore eval logs {r['id'][:8]} -f[/bold]")


@eval_app.command("list")
def eval_list(project: ProjectOpt = None) -> None:
    """List eval runs with their scores."""
    p = resolve_project(project)
    t = Table("eval", "model / checkpoint", "dataset", "status", "mean", "pass", "created")
    for r in client.get(f"/v1/projects/{p['id']}/runs"):
        if r["kind"] != "eval":
            continue
        res = r.get("result") or {}
        target = f"ckpt {r['spec']['checkpoint_id'][:8]}" if r["spec"].get("checkpoint_id") else r["spec"].get("model")
        t.add_row(
            r["id"][:8],
            str(target),
            r["spec"].get("dataset", ""),
            status(r["status"]),
            f"{res['mean_score']:.3f}" if res else "—",
            f"{res['pass_rate']:.0%}" if res else "—",
            ago(r["created_at"]),
        )
    console.print(t)


@eval_app.command("get")
def eval_get(run_id: str, project: ProjectOpt = None) -> None:
    """Show an eval's result and spec."""
    train_get(run_id, project)
    res = resolve_run(run_id, project).get("result")
    if res:
        rprint(
            f"[bold]mean score {res['mean_score']:.3f}[/bold]  pass rate {res['pass_rate']:.1%}  "
            f"errors {res['errors']}  tasks {res['tasks']}"
        )


@eval_app.command("logs")
def eval_logs(
    run_id: str, follow: Annotated[bool, typer.Option("--follow", "-f")] = False, project: ProjectOpt = None
) -> None:
    """Print an eval's log events."""
    train_logs(run_id, follow, project)


@eval_app.command("scores")
def eval_scores(
    run_id: str, failed: Annotated[bool, typer.Option(help="Only tasks below 1.0")] = False, project: ProjectOpt = None
) -> None:
    """Per-task scores of an eval."""
    r = resolve_run(run_id, project)
    t = Table("task", "score", "why")
    for s_ in client.get(f"/v1/runs/{r['id']}/scores"):
        if failed and s_["score"] >= 1:
            continue
        why = (s_["error"] or "").splitlines()[0] if s_["error"] else s_["explanation"]
        t.add_row(s_["task_id"], f"{s_['score']:.2f}", why[:100])
    console.print(t)


@eval_app.command("trace")
def eval_trace(run_id: str, task: str, project: ProjectOpt = None) -> None:
    """Show one task's full trace: every message, the score and the grader's reason."""
    r = resolve_run(run_id, project)
    rows = client.get(f"/v1/runs/{r['id']}/traces", params={"task_id": task})["traces"]
    if not rows:
        raise fail(f"no trace for task {task}")
    tr = rows[0]
    for m in tr["messages"]:
        rprint(f"[bold]{m['role']}[/bold]: {m['content']}\n")
    rprint(f"score [bold]{tr['score']}[/bold]: {tr['explanation']}")
    if tr.get("error"):
        rprint(f"[red]{tr['error']}[/red]")


@eval_app.command("stop")
def eval_stop(run_id: str, project: ProjectOpt = None) -> None:
    """Cancel an eval."""
    train_stop(run_id, project)


@eval_app.command("resume")
def eval_resume(run_id: str, project: ProjectOpt = None) -> None:
    """Rerun only the tasks of an eval that errored or timed out, as a child eval."""
    r = resolve_run(run_id, project)
    child = client.post(f"/v1/runs/{r['id']}/resume")
    n = len(child["spec"].get("task_ids") or []) or "all"
    rprint(f"Queued eval [bold]{child['id'][:8]}[/bold] rerunning {n} task(s) of {r['id'][:8]}.")


grade_app = typer.Typer(
    help="Rescore saved eval traces with a grader, without calling the model.", no_args_is_help=True
)
app.add_typer(grade_app, name="grade")


@grade_app.command("run")
def grade_run(
    grader: Annotated[str, typer.Option(help="Grader from your ancore.yaml")],
    run: Annotated[str, typer.Option("--run", help="The eval whose traces to regrade")],
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    secret: Annotated[list[str] | None, typer.Option("--secret")] = None,
    pass_threshold: Annotated[float, typer.Option()] = 1.0,
    project: ProjectOpt = None,
) -> None:
    """Regrade an eval's saved traces (a new grader, a fixed grader, or a judge). No GPU needed."""
    p = resolve_project(project)
    src = resolve_run(run, project)
    spec = eval_spec(p, project_file, "", "", grader, None, "", need_agent=False, need_env=False)
    body = {
        "kind": "grade",
        "spec": {
            "source_run": src["id"],
            "grader": grader,
            "bundle": spec["bundle"],
            "project_file": spec["project_file"],
            "secrets": secret or [],
            "pass_threshold": pass_threshold,
            "model": src["spec"].get("model"),
            "dataset": src["spec"].get("dataset"),
            **({"checkpoint_id": src["spec"]["checkpoint_id"]} if src["spec"].get("checkpoint_id") else {}),
        },
    }
    r = client.post(f"/v1/projects/{p['id']}/runs", body)
    rprint(
        f"Queued regrade [bold]{r['id'][:8]}[/bold] of eval {src['id'][:8]} with {grader}. "
        f"Follow it with: ancore eval logs {r['id'][:8]} -f"
    )


# --- checkpoints & inference ---------------------------------------------------------


def final_checkpoint(run_id: str, project: str | None) -> dict:
    r = resolve_run(run_id, project)
    stored = [c for c in client.get(f"/v1/runs/{r['id']}/checkpoints") if c["r2_prefix"].startswith("runs/")]
    if not stored:
        raise fail(f"run {run_id} has no finished checkpoint")
    return stored[-1]


def pick_checkpoint(checkpoint_id: str | None, run: str | None, project: str | None) -> dict:
    if bool(checkpoint_id) == bool(run):
        raise fail("give exactly one of --checkpoint-id or --run")
    return client.get(f"/v1/checkpoints/{checkpoint_id}") if checkpoint_id else final_checkpoint(run, project)


@checkpoints_app.command("promote")
def checkpoints_promote(
    checkpoint_id: Annotated[str | None, typer.Option("--checkpoint-id")] = None,
    run: Annotated[str | None, typer.Option("--run", help="Promote this run's final checkpoint")] = None,
    wait: Annotated[bool, typer.Option(help="Wait until it is available or failed")] = True,
    project: ProjectOpt = None,
) -> None:
    """Copy the adapter to a stable place and test-load it on the GPU (the worker does this)."""
    ck = pick_checkpoint(checkpoint_id, run, project)
    out = client.post(f"/v1/checkpoints/{ck['id']}/promote")
    if out.get("promotion_status") == "available":
        rprint(f"Checkpoint {ck['id'][:8]} is already [green]available[/green].")
        return
    rprint(f"Promotion queued (job {out['id'][:8]}). The worker test-loads it on the GPU.")
    if not wait:
        return
    with console.status("Waiting for the worker…"):
        while True:
            c = client.get(f"/v1/checkpoints/{ck['id']}")
            if c["promotion_status"] in ("available", "failed"):
                break
            time.sleep(3)
    if c["promotion_status"] == "failed":
        raise fail(f"promotion failed: {c['promotion_error']}")
    rprint(
        f"Checkpoint {ck['id'][:8]} is [green]available[/green]. Deploy it with "
        f"[bold]ancore inference deploy --name <name> --checkpoint-id {ck['id']}[/bold]"
    )


@checkpoints_app.command("get")
def checkpoints_get(checkpoint_id: str) -> None:
    """Show a checkpoint and its promotion status."""
    c = client.get(f"/v1/checkpoints/{checkpoint_id}")
    rprint(f"[bold]{c['id']}[/bold] step {c['step']}  promotion {status(c['promotion_status'])}  {c['r2_prefix']}")
    if c.get("promotion_error"):
        rprint(f"[red]{c['promotion_error']}[/red]")


@checkpoints_app.command("attest")
def checkpoints_attest(
    checkpoint_id: str,
    verify: Annotated[bool, typer.Option("--verify", help="Also verify the ML-DSA-65 signature with the API")] = True,
) -> None:
    """Fetch (and optionally verify) an ML-DSA-65 post-quantum provenance attestation for a checkpoint."""
    att = client.get(f"/v1/checkpoints/{checkpoint_id}/attestation")
    rprint(f"[bold]{att['algorithm']}[/bold] ({att['standard']})  key_id={att['key_id']}")
    rprint(f"payload_sha256: {att['payload_sha256']}")
    if verify:
        res = client.post("/v1/pqc/verify", att)
        if not res.get("valid"):
            raise fail(f"attestation verification failed: {res.get('reason')}")
        rprint("[green]Signature verified[/green]")


@checkpoints_app.command("deploy-hf")
def checkpoints_deploy_hf(
    name: Annotated[
        str | None, typer.Option("--name", "-n", help="Model name (pushed under configured HF org)")
    ] = None,
    repo_id: Annotated[str | None, typer.Option("--repo-id", "-r", help="Full HF repo, e.g. org/my-model")] = None,
    checkpoint_id: Annotated[str | None, typer.Option("--checkpoint-id")] = None,
    run: Annotated[str | None, typer.Option("--run", help="Push this run's final checkpoint")] = None,
    public: Annotated[bool, typer.Option("--public", help="Create a public repo (default: private)")] = False,
    secret: Annotated[str, typer.Option("--secret", help="Project secret holding the HF token")] = "HF_TOKEN",
    commit_message: Annotated[str | None, typer.Option("--message", "-m", help="Hub commit message")] = None,
    model_card: Annotated[str | None, typer.Option("--model-card", help="Custom README.md markdown")] = None,
    wait: Annotated[bool, typer.Option(help="Wait until the upload finishes")] = True,
    project: ProjectOpt = None,
) -> None:
    """Push a trained checkpoint's LoRA adapter to Hugging Face Hub."""
    target = repo_id or name
    if not target:
        cfg = client.get("/v1/huggingface/config")
        label = (
            f"Model name (will push to {cfg['org']}/<name>)" if cfg.get("org") else "Hugging Face repo (<org>/<name>)"
        )
        target = typer.prompt(label).strip()
    ck = pick_checkpoint(checkpoint_id, run, project)
    body = {
        "repo_id": target,
        "private": not public,
        "secret": secret,
        **({"commit_message": commit_message} if commit_message else {}),
        **({"model_card": model_card} if model_card else {}),
    }
    job = client.post(f"/v1/checkpoints/{ck['id']}/huggingface", body)
    resolved = (job.get("spec") or {}).get("repo_id") or target
    rprint(f"Queued Hugging Face deploy (job [bold]{job['id'][:8]}[/bold]) -> {resolved}.")
    if not wait:
        return
    with console.status("Uploading adapter to Hugging Face…"):
        while True:
            j = client.get(f"/v1/runs/{job['id']}")
            if j["status"] in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(3)
    if j["status"] != "succeeded":
        raise fail(f"Hugging Face deploy {j['status']}: {j.get('error') or 'unknown error'}")
    url = (j.get("result") or {}).get("url") or f"https://huggingface.co/{resolved}"
    rprint(f"Deployed to [green]{url}[/green]")


def resolve_deployment(name: str, project: str | None) -> dict:
    p = resolve_project(project)
    for d in client.get(f"/v1/projects/{p['id']}/deployments"):
        if d["name"] == name or d["id"].startswith(name):
            return d
    raise fail(f"no deployment '{name}' in project '{p['name']}'")


@inference_app.command("deploy")
def inference_deploy(
    name: Annotated[str, typer.Option()],
    checkpoint_id: Annotated[str | None, typer.Option("--checkpoint-id")] = None,
    run: Annotated[str | None, typer.Option("--run", help="Deploy this run's final checkpoint")] = None,
    model: Annotated[str | None, typer.Option(help="Serve a base model as is, e.g. Qwen/Qwen3-0.6B")] = None,
    project: ProjectOpt = None,
) -> None:
    """Serve a promoted checkpoint (or, with --model, a base model) as model "<project>/<name>"."""
    p = resolve_project(project)
    if model:
        body = {"name": name, "model": model}
    else:
        body = {"name": name, "checkpoint_id": pick_checkpoint(checkpoint_id, run, project)["id"]}
    d = client.post(f"/v1/projects/{p['id']}/deployments", body)
    rprint(
        f"Deployment [bold]{d['model']}[/bold] is {status(d['status'])}. It turns ready once the serving "
        "manager loads it (uv run python -m ancore_worker.serving)."
    )
    _usage_hint(d)


def _usage_hint(d: dict) -> None:
    url = config.api_url()
    rprint(
        f'\nCall it:\n  curl {url}/v1/chat/completions -H "Authorization: Bearer $ANCORE_API_KEY" '
        f'-H \'Content-Type: application/json\' -d \'{{"model": "{d["model"]}", "messages": '
        f'[{{"role": "user", "content": "Hello"}}]}}\''
    )


@inference_app.command("list")
def inference_list(project: ProjectOpt = None) -> None:
    """List deployments."""
    p = resolve_project(project)
    t = Table("model", "status", "checkpoint", "base", "created")
    for d in client.get(f"/v1/projects/{p['id']}/deployments"):
        t.add_row(d["model"], status(d["status"]), d["checkpoint_id"][:8], d["base_model"], ago(d["created_at"]))
    console.print(t)


@inference_app.command("get")
def inference_get(name: str, project: ProjectOpt = None) -> None:
    """Show a deployment, its usage, and how to call it."""
    d = resolve_deployment(name, project)
    rprint(
        f"[bold]{d['model']}[/bold]  {status(d['status'])}  checkpoint {d['checkpoint_id'][:8]}  base {d['base_model']}"
    )
    if d["error"]:
        rprint(f"[red]{d['error']}[/red]")
    use = client.get(f"/v1/deployments/{d['id']}/usage")
    if use:
        t = Table("day", "requests", "tokens in", "tokens out", "errors")
        for u in use:
            t.add_row(
                u["day"], str(u["requests"]), f"{u['prompt_tokens']:,}", f"{u['completion_tokens']:,}", str(u["errors"])
            )
        console.print(t)
    _usage_hint(d)


@inference_app.command("delete")
def inference_delete(name: str, project: ProjectOpt = None) -> None:
    """Take a deployment down."""
    d = resolve_deployment(name, project)
    client.delete(f"/v1/deployments/{d['id']}")
    rprint(f"Deleted {d['model']}. The serving manager unloads it on its next pass.")


# --- conversations & online evals (the Improve loop) --------------------------------------


@inference_app.command("conversations")
def inference_conversations(
    deployment: Annotated[str | None, typer.Option(help="Only this deployment")] = None,
    min_score: Annotated[float | None, typer.Option()] = None,
    limit: Annotated[int, typer.Option()] = 20,
    project: ProjectOpt = None,
) -> None:
    """Recent requests through the gateway (text is hidden for zero-retention deployments)."""
    p = resolve_project(project)
    params = {
        "limit": limit,
        **({"deployment": deployment} if deployment else {}),
        **({"min_score": min_score} if min_score is not None else {}),
    }
    res = client.get(f"/v1/projects/{p['id']}/conversations", params=params)
    t = Table("time", "deployment", "status", "ms", "tok out", "score", "asked → answered")
    for c in res["items"]:
        ask = (c["messages"] or [{}])[-1].get("content", "") if c["messages"] else "(not stored: zero retention)"
        ans = c["response"] or ""
        t.add_row(
            c["created_at"][11:19],
            c["deployment"],
            str(c["status_code"]),
            str(c["latency_ms"]),
            str(c["completion_tokens"]),
            f"{c['score']:.2f}" if c["score"] is not None else "—",
            f"{str(ask)[:40]} → {ans[:40]}".replace("\n", " "),
        )
    console.print(t)
    rprint(f"[dim]{res['total']} conversation(s) in total[/dim]")


@inference_app.command("logs")
def inference_logs(
    name: str,
    tail: Annotated[int, typer.Option("--tail", "-n")] = 50,
    follow: Annotated[bool, typer.Option("--follow", "-f")] = False,
    project: ProjectOpt = None,
) -> None:
    """Request log of a deployment: time, status, latency, first token, tokens, trace id."""
    d = resolve_deployment(name, project)
    p = resolve_project(project)
    seen: set[str] = set()
    first = True
    while True:
        items = client.get(
            f"/v1/projects/{p['id']}/conversations", params={"deployment": d["name"], "limit": tail if first else 50}
        )["items"]
        for c in reversed(items):
            if c["id"] in seen:
                continue
            seen.add(c["id"])
            color = "green" if c["status_code"] == 200 else "red"
            ttft = f" first {c['first_token_ms']}ms" if c["first_token_ms"] is not None else ""
            rprint(
                f"[dim]{c['created_at'][11:19]}[/dim] [{color}]{c['status_code']}[/] {c['latency_ms']:>6}ms{ttft} "
                f"{c['completion_tokens']:>4} tok  {'stream' if c['stream'] else '      '}  "
                f"[dim]trace {c['trace_id'][:12]}{' via ' + c['router'] if c['router'] else ''}[/dim]"
            )
        first = False
        if not follow:
            return
        time.sleep(2)


@inference_app.command("metrics")
def inference_metrics(name: str, minutes: Annotated[int, typer.Option()] = 60, project: ProjectOpt = None) -> None:
    """Requests, errors, latency p50/p95 and time to first token over the last N minutes."""
    d = resolve_deployment(name, project)
    m = client.get(f"/v1/deployments/{d['id']}/metrics", params={"minutes": minutes})
    t = m["total"]
    ms = lambda v: f"{v} ms" if v is not None else "—"  # noqa: E731
    rprint(
        f"[bold]{d['model']}[/bold], last {minutes} min: {t['requests']} requests, {t['errors']} errors, "
        f"latency p50 {ms(t['p50_ms'])} / p95 {ms(t['p95_ms'])}, first token p50 {ms(t['ttft_p50_ms'])}"
    )
    tbl = Table("minute", "requests", "errors", "p50", "p95", "first token", "tok/s")
    for b in m["buckets"][-20:]:
        tbl.add_row(
            b["t"][11:16],
            str(b["requests"]),
            str(b["errors"]),
            ms(b["p50_ms"]),
            ms(b["p95_ms"]),
            ms(b["ttft_p50_ms"]),
            str(b["tokens_per_s"] or "—"),
        )
    console.print(tbl)


@inference_app.command("zdr")
def inference_zdr(
    name: str, on: Annotated[bool, typer.Option("--on/--off")] = True, project: ProjectOpt = None
) -> None:
    """Zero data retention: stop (or resume) storing request and response text for a deployment."""
    d = resolve_deployment(name, project)
    client.call("PATCH", f"/v1/deployments/{d['id']}", json={"zdr": on})
    rprint(f"Zero data retention is [bold]{'on' if on else 'off'}[/bold] for {d['model']}.")


@inference_app.command("defaults")
def inference_defaults(
    name: str,
    repetition_penalty: Annotated[float | None, typer.Option(help="1.0 = off, 1.1-1.3 stops loops")] = None,
    temperature: Annotated[float | None, typer.Option()] = None,
    top_p: Annotated[float | None, typer.Option()] = None,
    max_tokens: Annotated[int | None, typer.Option()] = None,
    clear: Annotated[bool, typer.Option("--clear", help="Remove all defaults")] = False,
    project: ProjectOpt = None,
) -> None:
    """Sampling settings a deployment uses when a request leaves them out. No options: show them."""
    d = resolve_deployment(name, project)
    given = {
        k: v
        for k, v in {
            "repetition_penalty": repetition_penalty,
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": max_tokens,
        }.items()
        if v is not None
    }
    if clear or given:
        merged = {} if clear else {**(d.get("defaults") or {}), **given}
        d["defaults"] = client.call("PATCH", f"/v1/deployments/{d['id']}", json={"defaults": merged})["defaults"]
    cur = d.get("defaults") or {}
    if not cur:
        rprint(f"{d['model']} has no defaults; requests use the server's own settings.")
    else:
        rprint(f"Defaults for {d['model']}: " + ", ".join(f"{k}={v}" for k, v in cur.items()))


@inference_app.command("online-eval")
def inference_online_eval(
    name: str,
    grader: Annotated[str | None, typer.Option(help="Grader from your ancore.yaml")] = None,
    project_file: Annotated[Path, typer.Option()] = Path("ancore.yaml"),
    sample_rate: Annotated[float, typer.Option(help="Share of requests to score, 0..1")] = 1.0,
    secret: Annotated[list[str] | None, typer.Option("--secret", help="Project secret the grader may read")] = None,
    off: Annotated[bool, typer.Option("--off", help="Stop scoring live traffic")] = False,
    project: ProjectOpt = None,
) -> None:
    """Score live traffic of a deployment with your grader (the worker runs it, no GPU needed)."""
    d = resolve_deployment(name, project)
    if off:
        client.call("PATCH", f"/v1/deployments/{d['id']}", json={"clear_online_eval": True})
        rprint(f"Online eval is off for {d['model']}.")
        return
    if not grader:
        raise fail("give --grader (or --off)")
    p = resolve_project(project)
    spec = eval_spec(p, project_file, "", "", grader, None, "", need_agent=False, need_env=False)
    client.call(
        "PATCH",
        f"/v1/deployments/{d['id']}",
        json={
            "online_eval": {
                "bundle": spec["bundle"],
                "grader": grader,
                "project_file": spec["project_file"],
                "sample_rate": sample_rate,
                "secrets": secret or [],
            }
        },
    )
    rprint(f"Online eval on for {d['model']}: grader {grader}, {sample_rate:.0%} of requests.")


@datasets_app.command("from-conversations")
def datasets_from_conversations(
    name: Annotated[str, typer.Option("--name", "-n")],
    deployment: Annotated[str | None, typer.Option()] = None,
    min_score: Annotated[
        float | None, typer.Option(help="Only conversations the online eval scored at least this")
    ] = None,
    kind: Annotated[str, typer.Option()] = "train",
    limit: Annotated[int, typer.Option()] = 1000,
    as_decision: Annotated[
        bool, typer.Option("--as-decision", help="Rows {input, label=deployment}: data for a classifier router")
    ] = False,
    deployments: Annotated[str | None, typer.Option(help="Comma-separated deployments to include")] = None,
    project: ProjectOpt = None,
) -> None:
    """Turn production conversations into a training (or eval) dataset."""
    p = resolve_project(project)
    body = {
        "name": name,
        "kind": kind,
        "limit": limit,
        "as_decision": as_decision,
        **({"deployments": [d.strip() for d in deployments.split(",")]} if deployments else {}),
        **({"deployment": deployment} if deployment else {}),
        **({"min_score": min_score} if min_score is not None else {}),
    }
    r = client.post(f"/v1/projects/{p['id']}/datasets/from-conversations", body)
    rprint(f"Dataset [bold]{r['name']}[/bold] is {status(r['status'])} with {r['rows']} conversations.")


# --- routers ------------------------------------------------------------------------


def _router_body(
    name: str, target: list[str], shadow: str | None, shadow_fraction: float, rate_limit: int | None
) -> dict:
    targets = []
    for t in target:
        dep, sep, w = t.partition("=")
        if not sep or not w.isdigit():
            raise fail(f"--target expects deployment=weight, got '{t}'")
        targets.append({"deployment": dep, "weight": int(w)})
    return {
        "name": name,
        "targets": targets,
        "shadow": shadow,
        "shadow_fraction": shadow_fraction,
        "rate_limit_rpm": rate_limit,
    }


TargetOpt = Annotated[list[str], typer.Option("--target", help="deployment=weight, repeat for each")]
ShadowOpt = Annotated[str | None, typer.Option(help="Deployment that gets copies of requests (answers discarded)")]
FractionOpt = Annotated[float, typer.Option(help="Share of requests copied to --shadow, 0..1")]
LimitOpt = Annotated[int | None, typer.Option("--rate-limit", help="Requests per minute per API key")]


def _show_router(r: dict) -> None:
    split = ", ".join(f"{t['deployment']} {t['weight']}" for t in r["targets"])
    extra = f"; shadow {r['shadow']} at {r['shadow_fraction']:.0%}" if r["shadow"] else ""
    limit = f"; {r['rate_limit_rpm']} req/min per key" if r["rate_limit_rpm"] else ""
    rprint(f"[bold]{r['model']}[/bold] → {split}{extra}{limit}")


@routers_app.command("create")
def routers_create(
    name: Annotated[str, typer.Option()],
    target: TargetOpt,
    shadow: ShadowOpt = None,
    shadow_fraction: FractionOpt = 0.0,
    rate_limit: LimitOpt = None,
    decision_model: Annotated[
        str | None, typer.Option(help="A decision-model deployment that picks the target for each request")
    ] = None,
    label_target: Annotated[
        list[str] | None, typer.Option("--label-target", help="label=deployment, e.g. hard=big-model (repeatable)")
    ] = None,
    project: ProjectOpt = None,
) -> None:
    """Create a router, e.g. --target v1=90 --target v2=10. Clients call it as <project>/<name>.
    With --decision-model and --label-target, a decision model routes each request (weights are the fallback)."""
    p = resolve_project(project)
    body = _router_body(name, target, shadow, shadow_fraction, rate_limit)
    if decision_model:
        pairs = [x.split("=", 1) for x in label_target or []]
        if not pairs or any(len(x) != 2 for x in pairs):
            raise fail("give --label-target label=deployment for each label of the decision model")
        body.update(policy="decision", decision_model=decision_model, label_targets=dict(pairs))
    _show_router(client.post(f"/v1/projects/{p['id']}/routers", body))


@routers_app.command("update")
def routers_update(
    name: str,
    target: TargetOpt,
    shadow: ShadowOpt = None,
    shadow_fraction: FractionOpt = 0.0,
    rate_limit: LimitOpt = None,
    project: ProjectOpt = None,
) -> None:
    """Replace a router's split, shadow and limit (gradual rollout: 90/10, then 50/50, then 0/100)."""
    p = resolve_project(project)
    r = next((x for x in client.get(f"/v1/projects/{p['id']}/routers") if x["name"] == name), None)
    if r is None:
        raise fail(f"no router '{name}'")
    _show_router(
        client.call(
            "PUT", f"/v1/routers/{r['id']}", json=_router_body(name, target, shadow, shadow_fraction, rate_limit)
        )
    )


@routers_app.command("list")
def routers_list(project: ProjectOpt = None) -> None:
    """List routers."""
    p = resolve_project(project)
    for r in client.get(f"/v1/projects/{p['id']}/routers"):
        _show_router(r)


@routers_app.command("delete")
def routers_delete(name: str, project: ProjectOpt = None) -> None:
    """Delete a router."""
    p = resolve_project(project)
    r = next((x for x in client.get(f"/v1/projects/{p['id']}/routers") if x["name"] == name), None)
    if r is None:
        raise fail(f"no router '{name}'")
    client.delete(f"/v1/routers/{r['id']}")
    rprint(f"Deleted router {r['model']}.")


# --- serving switch ---------------------------------------------------------------------

serving_app = typer.Typer(
    help="Switch the GPU model server on or off (the worker does the work).", no_args_is_help=True
)
app.add_typer(serving_app, name="serving")


def _show_serving(st: dict) -> None:
    color = {"serving": "green", "starting": "yellow", "stopping": "yellow", "paused": "yellow", "off": "dim"}.get(
        st["state"], "white"
    )
    rprint(
        f"Serving is [{color}]{st['state']}[/]  ({st['base_model']})"
        + (f": {st['message']}" if st.get("message") else "")
    )
    if st.get("eta_seconds") is not None and st["state"] in ("starting", "stopping"):
        rprint(f"About {max(1, round(st['eta_seconds'] / 60))} min left.")
    elif st["state"] == "off" and st.get("typical_start_seconds"):
        rprint(f"Starting takes about {max(1, round(st['typical_start_seconds'] / 60))} min.")
    busy = st.get("gpu_busy_with")
    if busy:
        rprint(f"The GPU is busy with {busy['kind']}" + (f" run {busy['id'][:8]}." if busy.get("id") else "."))


@serving_app.command("start")
def serving_start(base: Annotated[str | None, typer.Option(help="Base model to serve")] = None) -> None:
    """Keep your deployments served. Pauses while a job uses the GPU and resumes after."""
    _show_serving(client.post("/v1/serving/start", {"base_model": base} if base else {}))


@serving_app.command("stop")
def serving_stop() -> None:
    """Stop serving (deployments answer 503 until you start it again)."""
    _show_serving(client.post("/v1/serving/stop"))


@serving_app.command("status")
def serving_status() -> None:
    """Show whether models are being served."""
    _show_serving(client.get("/v1/serving"))


# --- MCP ------------------------------------------------------------------------------

mcp_app = typer.Typer(help="Read-only MCP server for coding agents.", invoke_without_command=True)
app.add_typer(mcp_app, name="mcp")


@mcp_app.callback()
def mcp_main(ctx: typer.Context) -> None:
    """Run the stdio MCP server (coding agents start this themselves)."""
    if ctx.invoked_subcommand is None:
        from .mcp_server import main as serve

        serve()


@mcp_app.command("install")
def mcp_install(
    run: Annotated[bool, typer.Option("--run", help="Run the command instead of printing it")] = False,
) -> None:
    """Register the Ancore MCP server with Claude Code (user scope)."""
    import shutil
    import subprocess
    import sys

    exe = shutil.which("ancore") or shutil.which("ancore") or f"{sys.executable} -m ancore_cli.main"
    cmd = ["claude", "mcp", "add", "--scope", "user", "ancore", "--", *exe.split(), "mcp"]
    if not run:
        rprint("Run this to add the read-only Ancore MCP server to Claude Code:\n")
        rprint("  " + " ".join(cmd))
        rprint("\nIt reads with the API key from ancore login (or ANCORE_API_KEY). Restart Claude Code afterwards.")
        return
    if shutil.which("claude") is None:
        raise fail("the claude command is not installed")
    raise typer.Exit(subprocess.call(cmd))


@inference_app.command("chat")
def inference_chat(
    model: Annotated[
        str, typer.Argument(help='"<project>/<deployment or router>"; a bare name uses your current project')
    ],
    prompt: Annotated[str, typer.Argument(help="What to send")],
    system: Annotated[str | None, typer.Option(help="System prompt")] = None,
    max_tokens: Annotated[int, typer.Option()] = 256,
    temperature: Annotated[float, typer.Option()] = 0.7,
    stream: Annotated[bool, typer.Option(help="Print the answer as it arrives")] = True,
) -> None:
    """Send one test prompt through the gateway with your Ancore key, like your apps would."""
    import json as _json

    import httpx

    if "/" not in model:
        proj = config.current_project()
        if not proj:
            raise fail("give the model as <project>/<name>, or pick a project with ancore project use")
        model = f"{proj}/{model}"
    key = config.api_key()
    if not key:
        raise fail("not logged in. Run ancore login first.")
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": stream,
    }
    headers = {"Authorization": f"Bearer {key}"}
    t0 = time.time()
    try:
        with (
            httpx.Client(timeout=600) as c,
            c.stream("POST", f"{config.api_url()}/v1/chat/completions", json=body, headers=headers) as r,
        ):
            if r.status_code >= 400:
                r.read()
                try:
                    msg = r.json()["error"]["message"]
                except (ValueError, KeyError, TypeError):
                    msg = r.text
                retry = r.headers.get("retry-after")
                raise fail(f"{r.status_code}: {msg}" + (f" (retry in {retry}s)" if retry else ""))
            routed = r.headers.get("x-ancore-routed-to")
            first, usage = None, None
            if stream:
                for line in r.iter_lines():
                    if line.startswith("data: {"):
                        piece = _json.loads(line[6:])["choices"][0].get("delta", {}).get("content") or ""
                        if piece and first is None:
                            first = time.time() - t0
                        print(piece, end="", flush=True)
                print()
            else:
                r.read()
                data = r.json()
                print(data["choices"][0]["message"]["content"])
                usage = data.get("usage")
    except httpx.HTTPError as e:
        raise fail(f"can't reach the Ancore API at {config.api_url()} ({e.__class__.__name__})") from e
    parts = [f"{time.time() - t0:.2f}s"]
    if first is not None:
        parts.append(f"first token {first:.2f}s")
    if usage:
        parts.append(f"{usage.get('prompt_tokens')} tokens in, {usage.get('completion_tokens')} out")
    if routed:
        parts.append(f"routed to {routed}")
    console.print(f"[dim]{model} · {' · '.join(parts)}[/dim]")


if __name__ == "__main__":  # python -m ancore_cli.main: use the imported module so more.py registers once
    from ancore_cli.main import app as _app

    _app()
else:
    from .more import (  # noqa: E402  (also adds commands to existing groups)
        billing_app,
        blobs_app,
        collections_app,
        compute_app,
        credits_app,
        harnesses_app,
        hints_app,
        judge_app,
        org_app,
        pipelines_app,
        traces_app,
        workflow_app,
    )

    app.add_typer(workflow_app, name="workflow")
    app.add_typer(blobs_app, name="blobs")
    app.add_typer(judge_app, name="judge")
    app.add_typer(traces_app, name="traces")
    app.add_typer(hints_app, name="hints")
    app.add_typer(pipelines_app, name="pipelines")
    app.add_typer(collections_app, name="collections")
    app.add_typer(billing_app, name="billing")
    app.add_typer(harnesses_app, name="harnesses")
    app.add_typer(org_app, name="org")
    app.add_typer(compute_app, name="compute")
    app.add_typer(credits_app, name="credits")

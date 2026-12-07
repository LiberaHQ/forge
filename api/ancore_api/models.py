"""Tables for the control plane. Every resource hangs off an Org, so every
query can be scoped to the caller's org."""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def _enum(cls: type[enum.Enum]) -> Enum:
    # Stored as plain strings (no Postgres ENUM types) so adding a value is a code change, not a migration.
    return Enum(cls, native_enum=False, length=32, values_callable=lambda e: [m.value for m in e])


class DatasetKind(enum.StrEnum):
    train = "train"
    eval = "eval"


class DatasetStatus(enum.StrEnum):
    pending = "pending"  # created, waiting for the upload
    ready = "ready"
    failed = "failed"


class RunKind(enum.StrEnum):
    sft = "sft"
    grpo = "grpo"
    eval = "eval"
    promote = "promote"  # test-load a checkpoint before it can be deployed
    grade = "grade"  # rescore an eval's saved traces with a (new) grader, no model calls
    distill = "distill"  # a teacher model writes the answers, then the student is fine-tuned on them
    opsd = "opsd"  # on-policy self-distillation: the model learns to do without a hinter's hints
    decision = "decision"  # a small yes/no (or label) model, for graders and routers
    pipeline = "pipeline"  # a Python data pipeline that writes a dataset
    judge = "judge"  # structured annotations (labels) for an eval's saved traces
    hf_deploy = "hf_deploy"  # push a trained adapter checkpoint to Hugging Face Hub


class PromotionStatus(enum.StrEnum):
    none = "none"
    pending = "pending"
    available = "available"
    failed = "failed"


class DeploymentStatus(enum.StrEnum):
    provisioning = "provisioning"
    ready = "ready"
    failed = "failed"
    offline = "offline"  # never stored: what the API reports for a loaded deployment while no serving machine is up


class RunStatus(enum.StrEnum):
    queued = "queued"
    provisioning = "provisioning"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL = {RunStatus.succeeded, RunStatus.failed, RunStatus.cancelled}
# Which status a run may move to next. Anything may be cancelled or fail until it's finished.
TRANSITIONS: dict[RunStatus, set[RunStatus]] = {
    RunStatus.queued: {RunStatus.provisioning, RunStatus.cancelled, RunStatus.failed},
    # back to queued: its machine failed before training started, another machine takes it (worker pool)
    RunStatus.provisioning: {RunStatus.running, RunStatus.cancelled, RunStatus.failed, RunStatus.queued},
    RunStatus.running: {RunStatus.succeeded, RunStatus.cancelled, RunStatus.failed},
}


def _uuid() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class Org(Base):
    __tablename__ = "orgs"
    id: Mapped[uuid.UUID] = _uuid()
    name: Mapped[str] = mapped_column(String(200))
    # New deployments start with zero data retention on when this is set.
    zdr_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = _created()


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    # owner/admin: members, invites, org settings and secrets; member: everything else; viewer: read-only
    role: Mapped[str] = mapped_column(String(20), default="member", server_default="member")
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")  # SCIM can switch it off
    external_id: Mapped[str | None] = mapped_column(String(200))  # the identity provider's id (SCIM)
    credit_alert_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last low-credit alert
    created_at: Mapped[datetime] = _created()
    org: Mapped[Org] = relationship()


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="default")
    prefix: Mapped[str] = mapped_column(String(16))  # shown in listings, e.g. "ancore_ab12"
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 hex; the key itself is never stored
    created_at: Mapped[datetime] = _created()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # set for browser sessions
    # "all": every project the account can see in its org. "own": only projects created with this key.
    scope: Mapped[str] = mapped_column(String(10), default="all", server_default="all")
    # Keys made from an "own" key share its projects: they all point at the first key of the family.
    family_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("api_keys.id", ondelete="SET NULL"))
    user: Mapped[User] = relationship()

    @property
    def family(self) -> uuid.UUID:
        return self.family_id or self.id


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    # {"compute": "<target name>" (default: the .env machine), "harness": "worker" | "hosted" | "remote"}
    settings: Mapped[dict | None] = mapped_column(JSON)
    created_by_key_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("api_keys.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _created()


class Secret(Base):
    __tablename__ = "secrets"
    __table_args__ = (UniqueConstraint("project_id", "key"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(100))
    value_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Dataset(Base):
    __tablename__ = "datasets"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[DatasetKind] = mapped_column(_enum(DatasetKind))
    r2_key: Mapped[str | None] = mapped_column(String(500))
    row_count: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[DatasetStatus] = mapped_column(_enum(DatasetStatus), default=DatasetStatus.pending)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[RunKind] = mapped_column(_enum(RunKind))
    spec: Mapped[dict] = mapped_column(JSON)
    status: Mapped[RunStatus] = mapped_column(_enum(RunStatus), default=RunStatus.queued, index=True)
    cost_estimate_usd: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Outcome numbers, e.g. an eval's {"mean_score", "pass_rate", "tasks", "errors"}
    result: Mapped[dict | None] = mapped_column(JSON)
    # The training process on the GPU machine while it may be alive, so a stop always reaches the GPU,
    # even if the worker that started it crashed. Cleared once the process is known to be gone.
    gpu_pid: Mapped[int | None] = mapped_column(Integer)
    tags: Mapped[list | None] = mapped_column(JSON)
    # who started it (pays for it when credits are on); runs the platform makes from it inherit it
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)


class EvalScore(Base):
    """One row per task of an eval run, so scores can be compared across runs in SQL."""

    __tablename__ = "eval_scores"
    __table_args__ = (UniqueConstraint("run_id", "task_id"),)
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[str] = mapped_column(String(200))
    score: Mapped[float] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text, default="")
    seconds: Mapped[float] = mapped_column(Float, default=0.0)
    annotations: Mapped[dict | None] = mapped_column(JSON)  # from a judge run
    # A person's own rating of the answer (0..1), to check whether the grader agrees with people.
    human_score: Mapped[float | None] = mapped_column(Float)
    human_note: Mapped[str | None] = mapped_column(Text)
    rated_by: Mapped[str | None] = mapped_column(String(320))
    rated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Checkpoint(Base):
    __tablename__ = "checkpoints"
    __table_args__ = (UniqueConstraint("run_id", "step"),)
    id: Mapped[uuid.UUID] = _uuid()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    step: Mapped[int] = mapped_column(Integer)
    r2_prefix: Mapped[str] = mapped_column(String(500))
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    promoted: Mapped[bool] = mapped_column(Boolean, default=False)
    promotion_status: Mapped[PromotionStatus] = mapped_column(
        _enum(PromotionStatus), default=PromotionStatus.none, server_default="none"
    )
    promotion_error: Mapped[str | None] = mapped_column(Text)
    promoted_prefix: Mapped[str | None] = mapped_column(String(500))  # stable copy that deployments use
    created_at: Mapped[datetime] = _created()


class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    time: Mapped[datetime] = _created()
    level: Mapped[str] = mapped_column(String(16), default="info")
    message: Mapped[str] = mapped_column(Text)


class Deployment(Base):
    """A promoted checkpoint served behind the gateway as model "<project>/<name>"."""

    __tablename__ = "deployments"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    # None: the base model itself is served (no fine-tuned adapter)
    checkpoint_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("checkpoints.id", ondelete="RESTRICT"))
    base_model: Mapped[str] = mapped_column(String(200))
    status: Mapped[DeploymentStatus] = mapped_column(_enum(DeploymentStatus), default=DeploymentStatus.provisioning)
    error: Mapped[str | None] = mapped_column(Text)
    # Zero data retention: keep only metadata (timing, tokens, status), never request or response text.
    zdr: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Online eval: {"bundle", "project_file", "grader", "sample_rate", "secrets"}; the worker scores live traffic.
    online_eval: Mapped[dict | None] = mapped_column(JSON)
    # Sampling defaults the gateway fills in when a request leaves them out (see SAMPLING_KEYS).
    defaults: Mapped[dict | None] = mapped_column(JSON)
    # Versions: a new checkpoint loads next to the old one; traffic moves once it is loaded (no downtime).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    live_version: Mapped[int | None] = mapped_column(Integer)
    tags: Mapped[list | None] = mapped_column(JSON)
    # which GPU serves it: None = the workspace's default GPU, "shared" = the shared GPU, else a rented GPU's
    # compute target name (back to the default if that GPU is given back)
    gpu: Mapped[str | None] = mapped_column(String(100))
    serving_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Conversation(Base):
    """One request through the gateway: what was asked, what came back, and how it went."""

    __tablename__ = "conversations"
    id: Mapped[uuid.UUID] = _uuid()
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("deployments.id", ondelete="CASCADE"), index=True)
    router_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("routers.id", ondelete="SET NULL"), index=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    messages: Mapped[list | None] = mapped_column(JSON)  # None under zero data retention
    response: Mapped[str | None] = mapped_column(Text)
    status_code: Mapped[int] = mapped_column(Integer)
    stream: Mapped[bool] = mapped_column(Boolean, default=False)
    latency_ms: Mapped[int] = mapped_column(Integer)
    first_token_ms: Mapped[int | None] = mapped_column(Integer)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[float | None] = mapped_column(Float)  # from the deployment's online eval
    score_explanation: Mapped[str | None] = mapped_column(Text)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class DeploymentUsage(Base):
    """Requests and tokens per deployment per day."""

    __tablename__ = "deployment_usage"
    __table_args__ = (UniqueConstraint("deployment_id", "day"),)
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("deployments.id", ondelete="CASCADE"), index=True)
    day: Mapped[date] = mapped_column(Date)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    completion_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)


class ServingNode(Base):
    """The GPU server the gateway forwards to, kept up to date by the serving manager."""

    __tablename__ = "serving_nodes"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    url: Mapped[str | None] = mapped_column(String(300))  # reachable from the API, e.g. through an SSH tunnel
    base_model: Mapped[str] = mapped_column(String(200))
    healthy: Mapped[bool] = mapped_column(Boolean, default=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What the user asked for (the console's Start/Stop) and what the worker is doing about it.
    desired: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    message: Mapped[str | None] = mapped_column(Text)
    # When Start or Stop was last pressed, and how long the last start took (request to answering), so the console
    # can say how long starting or stopping should take.
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    start_seconds: Mapped[float | None] = mapped_column(Float)
    # Which GPU machine serves (MachineStatus.name); the default worker moves it to a healthy one.
    machine: Mapped[str | None] = mapped_column(String(100))
    # Who started serving pays for its uptime (credits); billed_at is how far it has been charged.
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    billed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServingSwitch(Base):
    """One workspace's serving switch for one GPU node."""

    __tablename__ = "serving_switches"
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), primary_key=True)
    node_id: Mapped[str] = mapped_column(String(100), primary_key=True, default="default", server_default="default")
    desired: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # Start or Stop last pressed
    started_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # who pays
    billed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # charged up to here


class Router(Base):
    """A stable model name ("<project>/<name>") that spreads traffic over deployments by weight,
    can copy a share of traffic to a shadow deployment, and rate-limits each API key."""

    __tablename__ = "routers"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    targets: Mapped[list] = mapped_column(JSON)  # [{"deployment": "<name>", "weight": 90}, ...]
    shadow: Mapped[str | None] = mapped_column(String(100))  # deployment name that gets copies
    shadow_fraction: Mapped[float] = mapped_column(Float, default=0.0)
    rate_limit_rpm: Mapped[int | None] = mapped_column(Integer)  # requests per minute per API key
    # policy "weighted" (targets by weight) or "decision": a decision model (a deployment) reads each request
    # and its label picks the target via label_targets {"easy": "small-model", "hard": "big-model"}.
    policy: Mapped[str] = mapped_column(String(20), default="weighted", server_default="weighted")
    decision_model: Mapped[str | None] = mapped_column(String(100))
    label_targets: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class WorkflowStatus(enum.StrEnum):
    running = "running"
    waiting = "waiting"  # an approval step is waiting for a person
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class Workflow(Base):
    """Steps run in order (train -> eval -> gate -> promote -> deploy ...); the worker advances them."""

    __tablename__ = "workflows"
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    spec: Mapped[dict] = mapped_column(JSON)  # {"steps": [...], "hooks": {...}}
    status: Mapped[WorkflowStatus] = mapped_column(_enum(WorkflowStatus), default=WorkflowStatus.running, index=True)
    step_index: Mapped[int] = mapped_column(Integer, default=0)
    # per step name: {"status", "run_id", "checkpoint_id", "result", "message", ...}
    state: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list | None] = mapped_column(JSON)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _created()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def adapter_name(deployment_id: uuid.UUID | str, version: int) -> str:
    """Name of a deployment version's adapter on the model server."""
    return str(deployment_id) if version <= 1 else f"{deployment_id}-v{version}"


class DeploymentVersion(Base):
    __tablename__ = "deployment_versions"
    __table_args__ = (UniqueConstraint("deployment_id", "version"),)
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    deployment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("deployments.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    checkpoint_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("checkpoints.id", ondelete="RESTRICT"))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _created()


class Collection(Base):
    """A named group of runs, deployments, datasets and workflows (an experiment, a release)."""

    __tablename__ = "collections"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    items: Mapped[list] = mapped_column(JSON, default=list)  # [{"kind": "run", "id": "...", "note": ""}]
    created_at: Mapped[datetime] = _created()


class ProjectVersion(Base):
    """A pushed snapshot of the project's code (the folder holding ancore.yaml), numbered per project."""

    __tablename__ = "project_versions"
    __table_args__ = (UniqueConstraint("project_id", "version"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    bundle: Mapped[str] = mapped_column(String(500))  # storage key of the code tarball
    sha256: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text, default="")
    components: Mapped[dict] = mapped_column(JSON, default=dict)  # names from ancore.yaml, by kind
    created_by: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = _created()


class OrgSecret(Base):
    """A secret shared by every project in the org (a project secret with the same name wins)."""

    __tablename__ = "org_secrets"
    __table_args__ = (UniqueConstraint("org_id", "key"),)
    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(100))
    value_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class HostedHarness(Base):
    """Your environment + grader from a code bundle, run by the platform as an HTTP service
    (ancore_sdk.remote protocol), reachable through the API at /v1/harnesses/{id}/h/..."""

    __tablename__ = "hosted_harnesses"
    __table_args__ = (UniqueConstraint("project_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    bundle: Mapped[str] = mapped_column(String(500))
    project_file: Mapped[str] = mapped_column(String(200), default="ancore.yaml")
    env: Mapped[str] = mapped_column(String(100))
    grader: Mapped[str] = mapped_column(String(100))
    secrets: Mapped[list] = mapped_column(JSON, default=list)
    desired: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="starting")  # starting, running, stopped, failed
    port: Mapped[int | None] = mapped_column(Integer)
    internal_key_encrypted: Mapped[bytes] = mapped_column(LargeBinary)  # the worker's server checks it
    error: Mapped[str | None] = mapped_column(Text)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class Invite(Base):
    """Lets an email join the org with a role on first sign-in (Google or SSO)."""

    __tablename__ = "invites"
    __table_args__ = (UniqueConstraint("org_id", "email"),)
    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(20), default="member")
    invited_by: Mapped[str] = mapped_column(String(320), default="")
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class ComputeTarget(Base):
    """A GPU machine runs can be sent to (besides the one in .env). Start one worker per machine:
    uv run python -m ancore_worker --compute <name>."""

    __tablename__ = "compute_targets"
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    ssh_host: Mapped[str] = mapped_column(String(255))
    ssh_port: Mapped[int] = mapped_column(Integer, default=22)
    ssh_user: Mapped[str] = mapped_column(String(100), default="root")
    remote_dir: Mapped[str] = mapped_column(String(500), default="/workspace/forge")
    python: Mapped[str] = mapped_column(String(500), default="/venv/main/bin/python")
    gpu: Mapped[str] = mapped_column(String(100), default="")  # a label, e.g. "RTX 4090 24GB"
    hourly_usd: Mapped[float] = mapped_column(Float, default=0.0)
    max_runtime_min: Mapped[int] = mapped_column(Integer, default=180)
    max_cost_usd: Mapped[float] = mapped_column(Float, default=5.0)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # its worker's last pass
    created_at: Mapped[datetime] = _created()


class MachineStatus(Base):
    """What each worker last saw of its GPU machine ("default" is the .env one, others are compute targets).
    Workers only take jobs while their machine answers; the default worker picks a healthy machine to serve on."""

    __tablename__ = "machine_status"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    healthy: Mapped[bool] = mapped_column(Boolean, default=False)
    gpu: Mapped[str] = mapped_column(String(200), default="")
    message: Mapped[str | None] = mapped_column(Text)
    busy_run_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # the job it's running now
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # last probe (worker alive)


class GpuRental(Base):
    """A GPU rented (on Vast.ai or RunPod, see `provider`) for one workspace. Once it answers it becomes that
    workspace's private machine (compute target `target_name`): its runs and its serving go there, nobody else's.
    Billed per minute while it's theirs, from the credit of whoever rented it; given back when they stop it or their
    credit runs out."""

    __tablename__ = "gpu_rentals"
    id: Mapped[uuid.UUID] = _uuid()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))  # who pays
    provider: Mapped[str] = mapped_column(String(20), default="vast")
    offer_id: Mapped[int] = mapped_column(BigInteger)
    instance_id: Mapped[int | None] = mapped_column(BigInteger)  # Vast's contract id
    external_id: Mapped[str | None] = mapped_column(String(64))  # the machine's id at a source with text ids (RunPod)
    gpu: Mapped[str] = mapped_column(String(100), default="")
    vram_mib: Mapped[int] = mapped_column(Integer, default=0)
    location: Mapped[str] = mapped_column(String(100), default="")
    cost_hourly_usd: Mapped[float] = mapped_column(Float, default=0.0)  # what Vast charges the platform
    price_hourly_usd: Mapped[float] = mapped_column(Float, default=0.0)  # what the person pays (with the fee)
    # starting (Vast is setting it up), ready (connected), stopping (asked to stop), ended, failed
    status: Mapped[str] = mapped_column(String(20), default="starting", index=True)
    message: Mapped[str | None] = mapped_column(Text)
    ssh_host: Mapped[str | None] = mapped_column(String(255))
    ssh_port: Mapped[int | None] = mapped_column(Integer)
    target_name: Mapped[str] = mapped_column(String(100), unique=True)  # the compute target it becomes
    # the workspace's default GPU: runs and deployments that don't name a GPU use it (at most one per workspace;
    # none = the shared GPU)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = _created()
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    billed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccessRequest(Base):
    """Someone asking for an API key. Admins of the default org approve or reject it; the requester then collects
    the key once with the claim code they were given when asking (no email needed)."""

    __tablename__ = "access_requests"
    id: Mapped[uuid.UUID] = _uuid()
    email: Mapped[str] = mapped_column(String(320), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending, approved, rejected
    claim_hash: Mapped[str] = mapped_column(String(64))  # sha256 of the claim code; the code is shown once
    workspace: Mapped[str | None] = mapped_column(String(20))  # "own" (a new org) or "join" (the reviewer's org)
    role: Mapped[str | None] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text, default="")  # the reviewer's message to the requester
    decided_by: Mapped[str | None] = mapped_column(String(320))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class CreditEntry(Base):
    """The credit ledger: one row per change, in USD cents. A person's balance is the sum of their rows."""

    __tablename__ = "credit_entries"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    cents: Mapped[int] = mapped_column(BigInteger)  # + purchase/grant/refund, - charge
    kind: Mapped[str] = mapped_column(String(20))  # purchase, grant, charge, deploy, inference, serving, adjust
    run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"), index=True)
    deposit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("deposits.id", ondelete="SET NULL"))
    # Metered charges (inference tokens, serving seconds) add up in one row per person, thing and day:
    # ref names it ("inference:<deployment>:<day>"), qty is the running amount the cents are computed from.
    ref: Mapped[str | None] = mapped_column(String(160), index=True)
    qty: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = _created()


class Wallet(Base):
    """A wallet someone proved is theirs by signing a message. USDC from it is credited to them."""

    __tablename__ = "wallets"
    id: Mapped[uuid.UUID] = _uuid()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    address: Mapped[str] = mapped_column(String(64), unique=True)  # lower case 0x... (EVM) or base58 (Solana)
    kind: Mapped[str] = mapped_column(String(10), default="evm", server_default="evm")  # evm or solana
    created_at: Mapped[datetime] = _created()


class Deposit(Base):
    """One USDC transfer to the deposit address on Base, read from the chain."""

    __tablename__ = "deposits"
    __table_args__ = (UniqueConstraint("tx_hash", "log_index"),)
    id: Mapped[uuid.UUID] = _uuid()
    tx_hash: Mapped[str] = mapped_column(String(100), index=True)  # 0x... or a Solana signature
    log_index: Mapped[int] = mapped_column(Integer)
    chain: Mapped[str] = mapped_column(String(20), default="base", server_default="base")  # see chains.py
    network: Mapped[str] = mapped_column(String(20))  # mainnet or testnet (sepolia: older Base Sepolia deposits)
    block: Mapped[int] = mapped_column(BigInteger)
    from_address: Mapped[str] = mapped_column(String(64), index=True)
    amount_units: Mapped[int] = mapped_column(BigInteger)  # USDC has 6 decimals
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending, credited, unmatched, too_small
    credited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class ChainCursor(Base):
    """How far the deposit watcher has read the chain."""

    __tablename__ = "chain_cursors"
    name: Mapped[str] = mapped_column(String(120), primary_key=True)
    block: Mapped[int] = mapped_column(BigInteger)

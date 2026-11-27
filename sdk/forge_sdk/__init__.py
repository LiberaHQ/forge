"""forge SDK: subclass Agent, Environment and Grader (and optionally SimulatedUser) to define an eval."""

from .base import Agent, Environment, Grade, Grader, Hinter, Judge, Orchestrator, SimulatedUser
from .model import ChatModel, ModelError
from .project import ForgeProject, ProjectError
from .runner import EvalResult, run_episode, run_eval
from .trace import ModelCall, Trace

__all__ = [
    "Agent",
    "Client",
    "ForgeError",
    "ChatModel",
    "Environment",
    "EvalResult",
    "ForgeProject",
    "Grade",
    "Grader",
    "Hinter",
    "Judge",
    "ModelCall",
    "ModelError",
    "Orchestrator",
    "ProjectError",
    "SimulatedUser",
    "Trace",
    "run_episode",
    "run_eval",
]


def __getattr__(name: str):
    # The platform client needs forge_common, which the GPU machine doesn't have; import it on first use.
    if name in ("Client", "ForgeError"):
        from . import client

        return getattr(client, name)
    raise AttributeError(name)

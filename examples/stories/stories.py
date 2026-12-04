"""Story eval: the model writes a short story for each prompt; graders check loops and quality."""

from __future__ import annotations

from typing import Any

from ancore_sdk import Agent, Environment, Trace

PREFIX = "Write a short story for this writing prompt:\n\n"


class StoryEnvironment(Environment):
    def reset(self, task: dict[str, Any]) -> str:
        return PREFIX + task["prompt"]

    def step(self, action: str, trace: Trace) -> tuple[None, bool]:
        return None, True


class StoryAgent(Agent):
    def act(self, observation: str, trace: Trace) -> str:
        trace.add_message("user", observation)
        reply = self.model.chat(
            trace.messages,
            trace,
            **(
                {"repetition_penalty": self.config["repetition_penalty"]} if "repetition_penalty" in self.config else {}
            ),
        )
        trace.add_message("assistant", reply)
        return reply

"""Worked example: grade-school math word problems.

The agent answers in one turn; the grader checks the final number against the task's answer.
Tasks are JSONL rows like {"id": "1", "prompt": "...", "answer": 42}.
"""

from __future__ import annotations

import re
from typing import Any

from ancore_sdk import Agent, Environment, Grade, Grader, Trace

SYSTEM = (
    "Solve the math problem. Think briefly, then finish with a final line of the form "
    "'Answer: <number>' containing only the number."
)

NUMBER = r"-?\d[\d,]*(?:\.\d+)?"


def final_number(text: str) -> float | None:
    """The number after 'Answer:' (or \\boxed{}), else the last number in the text."""
    for pattern in (rf"Answer:\s*\$?\s*({NUMBER})", rf"\\boxed\{{\s*({NUMBER})\s*\}}"):
        hits = re.findall(pattern, text, flags=re.IGNORECASE)
        if hits:
            return float(hits[-1].replace(",", ""))
    nums = re.findall(NUMBER, text)
    return float(nums[-1].replace(",", "")) if nums else None


class MathEnvironment(Environment):
    """Single turn: shows the problem, accepts one answer, done."""

    def reset(self, task: dict[str, Any]) -> str:
        return task["prompt"]

    def step(self, action: str, trace: Trace) -> tuple[None, bool]:
        return None, True


class MathAgent(Agent):
    def act(self, observation: str, trace: Trace) -> str:
        if not trace.messages:
            trace.add_message("system", self.config.get("system", SYSTEM))
        trace.add_message("user", observation)
        reply = self.model.chat(trace.messages, trace)
        trace.add_message("assistant", reply)
        return reply


class MathGrader(Grader):
    """1.0 for the right final number. With format_weight > 0, part of the score requires the 'Answer:' line."""

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        text = trace.last_assistant
        want = float(str(params["answer"]).replace(",", ""))
        got = final_number(text)
        if got is None:
            return Grade(0.0, "no number in the answer")
        correct = abs(got - want) <= float(self.config.get("tolerance", 1e-6))
        w = float(self.config.get("format_weight", 0.0))
        formatted = bool(re.search(r"Answer:\s*\S", text, re.IGNORECASE))
        score = (1 - w) * correct + w * formatted
        return Grade(
            score,
            f"{'correct' if correct else 'wrong'}: got {got:g}, expected {want:g}"
            + ("" if formatted else " (no 'Answer:' line)"),
        )

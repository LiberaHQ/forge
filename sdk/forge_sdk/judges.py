"""Ready-made graders for open-ended answers, where there's no single right answer.

graders:
  repetition: forge_sdk.judges:RepetitionGrader
  judge:
    class: forge_sdk.judges:LLMJudge
    config:
      base_url: http://localhost:8800/v1      # any OpenAI-compatible endpoint (your forge gateway too)
      model: worker-test/math-model
      api_key_env: JUDGE_API_KEY              # a project secret passed with --secret JUDGE_API_KEY
      rubric: "Is this a vivid, coherent short story that fits the prompt?"
"""

from __future__ import annotations

import os
import re
from typing import Any

from .base import Grade, Grader
from .model import ChatModel, ModelError
from .trace import Trace


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def repetition_score(text: str, n: int = 4) -> float:
    """1.0 when no n-word phrase repeats, falling toward 0 as the text loops."""
    w = _words(text)
    grams = [tuple(w[i : i + n]) for i in range(max(0, len(w) - n + 1))]
    if not grams:
        return 0.0 if not w else 1.0
    return len(set(grams)) / len(grams)


class RepetitionGrader(Grader):
    """Penalises loops ("He was in the middle of a fight. He was in the middle of a fight. ...").
    config: n (phrase length, default 4), min_words (shorter answers score 0, default 20)."""

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        text = trace.last_assistant
        words = len(_words(text))
        if words < int(self.config.get("min_words", 20)):
            return Grade(0.0, f"only {words} words")
        s = repetition_score(text, int(self.config.get("n", 4)))
        return Grade(s, f"{s:.0%} of {self.config.get('n', 4)}-word phrases are unique ({words} words)")


JUDGE_PROMPT = """You are a strict grader. Rate the ASSISTANT ANSWER from 0 to 10 using this rubric:
{rubric}

{reference}CONVERSATION:
{conversation}

ASSISTANT ANSWER:
{answer}

Reply with one short sentence of reasoning, then a final line exactly like: Score: <0-10>"""


class LLMJudge(Grader):
    """Asks a model to score the answer against a rubric (0-10, scaled to 0-1).
    config: base_url, model, api_key_env, rubric, temperature (0), max_tokens (200)."""

    def __init__(self, **config: Any):
        super().__init__(**config)
        key = os.environ.get(config.get("api_key_env", ""), "") if config.get("api_key_env") else None
        self.judge = ChatModel(
            config["base_url"],
            config["model"],
            api_key=key or None,
            temperature=float(config.get("temperature", 0.0)),
            max_tokens=int(config.get("max_tokens", 200)),
        )

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        convo = "\n".join(
            f"{m['role'].upper()}: {m['content']}" for m in trace.messages[:-1] if m.get("role") != "system"
        ) or str(params.get("prompt", ""))
        ref = params.get("reference") or params.get("answer")
        prompt = JUDGE_PROMPT.format(
            rubric=self.config.get("rubric", "Is the answer helpful, correct and clear?"),
            reference=f"REFERENCE ANSWER:\n{ref}\n\n" if ref else "",
            conversation=convo,
            answer=trace.last_assistant,
        )
        try:
            reply = self.judge.chat([{"role": "user", "content": prompt}], trace)
        except ModelError as e:
            raise RuntimeError(f"judge model call failed: {e}") from e
        found = re.findall(r"Score:\s*(\d+(?:\.\d+)?)", reply)
        if not found:
            return Grade(0.0, f"judge gave no score: {reply[:200]}")
        score = max(0.0, min(10.0, float(found[-1]))) / 10
        reason = reply.split("Score:")[0].strip().splitlines()[0][:300] if reply.strip() else ""
        return Grade(score, f"judge {score * 10:.0f}/10: {reason}")


class MeanGrader(Grader):
    """Average of other graders, e.g. repetition and judge. config: graders: [{class, config}, ...]."""

    def __init__(self, **config: Any):
        super().__init__(**config)
        from .project import ForgeProject

        self.parts = []
        for g in config.get("graders", []):
            cls = ForgeProject._load(g["class"], "graders", "mean")
            self.parts.append(cls(**g.get("config", {})))

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        grades = [g.grade(trace, params) for g in self.parts]
        mean = sum(g.score for g in grades) / max(1, len(grades))
        return Grade(mean, " | ".join(g.explanation for g in grades))

"""Ready-made graders for open-ended answers, where there's no single right answer.

graders:
  repetition: ancore_sdk.judges:RepetitionGrader
  judge:
    class: ancore_sdk.judges:LLMJudge
    config:
      base_url: http://localhost:8800/v1      # any OpenAI-compatible endpoint (your ancore gateway too)
      model: worker-test/math-model
      api_key_env: JUDGE_API_KEY              # a project secret passed with --secret JUDGE_API_KEY
      rubric: "Is this a vivid, coherent short story that fits the prompt?"
"""

from __future__ import annotations

import os
import re
from typing import Any

from .base import Grade, Grader, Judge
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
        from .project import AncoreProject

        self.parts = []
        for g in config.get("graders", []):
            cls = AncoreProject._load(g["class"], "graders", "mean")
            self.parts.append(cls(**g.get("config", {})))

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        grades = [g.grade(trace, params) for g in self.parts]
        mean = sum(g.score for g in grades) / max(1, len(grades))
        return Grade(mean, " | ".join(g.explanation for g in grades))


class _LengthPenalty(Grader):
    """Wraps another grader and, within a group of answers to the same task, lowers the reward of answers
    longer than a reference answer (by default the shortest answer that passed). Teaches "same result,
    fewer words". Outside a group (one answer) the inner score is returned unchanged.

    config: grader {class, config} (the inner grader), strength (1.0), concavity (0.5: how sharply length
    is punished), reference_index (0 = shortest passing answer, 1 = second shortest, ...),
    pass_threshold (1.0), unit "chars" or "words"."""

    binary = False

    def __init__(self, **config: Any):
        super().__init__(**config)
        from .project import AncoreProject

        inner = config.get("grader")
        if not inner:
            raise ValueError("length-penalty grader needs config.grader {class, config}")
        cls = AncoreProject._load(inner["class"], "graders", "length-penalty")
        self.inner = cls(**inner.get("config", {}))

    def _len(self, trace: Trace) -> int:
        text = trace.last_assistant
        return len(_words(text)) if self.config.get("unit") == "words" else len(text)

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        g = self.inner.grade(trace, params)
        thr = float(self.config.get("pass_threshold", 1.0))
        if self.binary:
            return Grade(1.0 if g.score >= thr else 0.0, g.explanation)
        return g

    def grade_group(self, traces: list[Trace], params: dict[str, Any], grades: list[Grade]) -> list[Grade]:
        thr = float(self.config.get("pass_threshold", 1.0))
        strength = float(self.config.get("strength", 1.0))
        concavity = float(self.config.get("concavity", 0.5))
        lengths = [self._len(t) for t in traces]
        passing = sorted(n for n, g in zip(lengths, grades, strict=True) if g.score >= thr)
        if not passing:
            return grades
        ref = max(1, passing[min(int(self.config.get("reference_index", 0)), len(passing) - 1)])
        out = []
        for n, g in zip(lengths, grades, strict=True):
            if g.score <= 0 or n <= ref:
                out.append(g)
                continue
            penalty = min(1.0, strength * ((n / ref) - 1) ** concavity)
            score = g.score * (1 - penalty)
            out.append(Grade(score, f"{g.explanation} | length {n} vs {ref}: -{penalty:.0%}"))
        return out


class BinaryLengthPenaltyGrader(_LengthPenalty):
    """Pass/fail (inner score >= pass_threshold), then longer passing answers in a group earn less."""

    binary = True


class ScalarLengthPenaltyGrader(_LengthPenalty):
    """The inner grader's score, scaled down for answers longer than the group's reference answer."""


ANNOTATE_PROMPT = """You review one conversation between a user and an AI assistant and fill in a form.

CONVERSATION:
{conversation}

FORM (answer every key):
{questions}

Reply with only a JSON object with exactly these keys: {keys}."""


class LLMAnnotator(Judge):
    """Asks a model to fill in a form about each trace.
    config: base_url, model, api_key_env, questions: [{key, question, type: yes_no | choice | score | text,
    choices: [...] (for choice), scale: 10 (for score)}]."""

    def __init__(self, **config: Any):
        super().__init__(**config)
        self.questions = config.get("questions") or []
        if not self.questions:
            raise ValueError("LLMAnnotator needs config.questions")
        key = os.environ.get(config.get("api_key_env", ""), "") if config.get("api_key_env") else None
        self.model = ChatModel(
            config["base_url"],
            config["model"],
            api_key=key or None,
            temperature=0.0,
            max_tokens=int(config.get("max_tokens", 400)),
        )

    def _form(self) -> str:
        lines = []
        for q in self.questions:
            t = q.get("type", "yes_no")
            hint = {
                "yes_no": '"yes" or "no"',
                "choice": " or ".join(f'"{c}"' for c in q.get("choices", [])),
                "score": f"a number 0-{q.get('scale', 10)}",
                "text": "a short sentence",
            }[t]
            lines.append(f"- {q['key']}: {q['question']} ({hint})")
        return "\n".join(lines)

    def annotate(self, trace: Trace, params: dict[str, Any]) -> dict[str, Any]:
        convo = "\n".join(
            f"{m['role'].upper()}: {m.get('content') or ''}" for m in trace.messages if m.get("role") != "system"
        )
        keys = ", ".join(q["key"] for q in self.questions)
        reply = self.model.chat(
            [
                {
                    "role": "user",
                    "content": ANNOTATE_PROMPT.format(conversation=convo, questions=self._form(), keys=keys),
                }
            ],
            trace,
        )
        m = re.search(r"\{.*\}", reply, re.S)
        if not m:
            raise ValueError(f"judge did not reply with JSON: {reply[:200]}")
        import json

        raw = json.loads(m.group(0))
        out: dict[str, Any] = {}
        for q in self.questions:
            v = raw.get(q["key"])
            t = q.get("type", "yes_no")
            if t == "yes_no":
                v = "yes" if str(v).strip().lower() in ("yes", "true", "1") else "no"
            elif t == "choice":
                v = v if v in q.get("choices", []) else None
            elif t == "score":
                try:
                    v = max(0.0, min(float(q.get("scale", 10)), float(v)))
                except (TypeError, ValueError):
                    v = None
            out[q["key"]] = v
        return out


class DecisionGrader(Grader):
    """Grades with a decision model (a deployment trained with ancore train run --method decision): each
    question is asked about the conversation; the score is the average probability of the pass label.
    config: base_url (your ancore gateway /v1), model (<project>/<deployment>), api_key_env, questions
    (["Did the assistant answer the question?", ...]), pass_label ("yes"), labels (["yes", "no"])."""

    def __init__(self, **config: Any):
        super().__init__(**config)
        key = os.environ.get(config.get("api_key_env", ""), "") if config.get("api_key_env") else None
        self.model = ChatModel(config["base_url"], config["model"], api_key=key or None)
        self.questions = config.get("questions") or ["Did the assistant answer well?"]
        self.labels = config.get("labels") or ["yes", "no"]
        self.pass_label = config.get("pass_label", self.labels[0])

    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade:
        convo = "\n".join(
            f"{m['role'].upper()}: {m.get('content') or ''}" for m in trace.messages if m.get("role") != "system"
        )
        probs, notes = [], []
        for q in self.questions:
            try:
                r = self.model.decide(f"{convo}\n\nQUESTION: {q}", self.labels)
            except ModelError as e:
                raise RuntimeError(f"decision model call failed: {e}") from e
            p = float(r["probs"].get(self.pass_label, 0.0))
            probs.append(p)
            notes.append(f"{q[:40]}: {r['label']} ({p:.2f})")
        return Grade(sum(probs) / len(probs), "; ".join(notes))

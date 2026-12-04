"""A tool-using agent task: the model answers questions about a CSV file by running Python in a sandbox.

Shows tools (@tool), a sandbox, task files (blob:<sha256>), a harness, a subagent and an orchestrator.
    ancore blobs upload sales.csv                    # -> blob:…, put it in tasks.jsonl as "file"
    ancore eval run --harness analyst --dataset analyst-tasks --model Qwen/Qwen3-0.6B
"""

from __future__ import annotations

import re

from ancore_sdk import Agent, Environment, Grade, Grader, Orchestrator
from ancore_sdk.blobs import blob_path
from ancore_sdk.sandbox import Sandbox
from ancore_sdk.tools import ToolAgent, run_subagent, tool


class Analyst(Environment):
    """The CSV is copied into a sandbox as data.csv; the agent can run Python there."""

    def reset(self, task):
        self.box = Sandbox(backend=self.config.get("backend", "auto"))
        self.box.upload(blob_path(task["file"]), "data.csv")
        self.task = task
        return f"{task['question']}\nThe data is in data.csv (columns: {task.get('columns', 'see header')})."

    @tool
    def python(self, code: str) -> str:
        "Run Python 3 code in the sandbox (data.csv is in the current folder). Print what you need."
        self.box.write_file("snippet.py", code)
        r = self.box.run("python3 snippet.py", timeout=30)
        return (r.stdout + r.stderr)[-4000:] or "(no output)"

    @tool
    def ask_reviewer(self, answer: str) -> str:
        "Ask a second agent to double-check an answer before you give it."
        reviewer = ToolAgent(self.agent_model, system_prompt="Check the answer. Reply OK or explain the mistake.")
        return run_subagent(reviewer, f"Question: {self.task['question']}\nProposed answer: {answer}", self.trace)

    def step(self, action, trace):
        self.box.record(trace)
        self.box.close()
        return None, True


class AnalystAgent(ToolAgent):
    def act(self, observation, trace):
        if self.env is not None:  # the reviewer subagent uses the same model
            self.env.agent_model, self.env.trace = self.model, trace
        return super().act(observation, trace)


class NumberGrader(Grader):
    def grade(self, trace, params):
        nums = re.findall(r"-?\d+(?:\.\d+)?", trace.last_assistant.replace(",", ""))
        want = float(params["answer"])
        ok = bool(nums) and abs(float(nums[-1]) - want) <= float(self.config.get("tolerance", 0.01)) * max(1, abs(want))
        used = len(trace.metadata.get("tool_calls", []))
        return Grade(1.0 if ok else 0.0, f"{'right' if ok else 'wrong'} ({used} tool calls)")


class TwoTries(Orchestrator):
    """Runs the agent; if the grader-free check (a number in the answer) fails, gives it one more try."""

    def run(self, task, agent: Agent, env: Environment, user, trace):
        obs = env.reset(task)
        trace.observations.append(obs)
        answer = agent.act(obs, trace)
        if not re.search(r"\d", str(answer)):
            trace.metadata["second_try"] = True
            answer = agent.act("Give the final answer as a number.", trace)
        env.step(answer, trace)

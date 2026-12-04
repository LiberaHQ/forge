"""Ready-made hinters for OPSD.

hinters:
  reference: {class: ancore_sdk.hinters:FieldHinter, config: {field: answer, template: "The answer is {value}."}}
"""

from __future__ import annotations

from typing import Any

from .base import Hinter


class FieldHinter(Hinter):
    """The hint is a field of the task (e.g. the reference answer), optionally put in a sentence."""

    def hint(self, task: dict[str, Any]) -> str:
        field = self.config.get("field", "answer")
        value = task.get(field, (task.get("grader_params") or {}).get(field, ""))
        return str(self.config.get("template", "{value}")).format(value=value)

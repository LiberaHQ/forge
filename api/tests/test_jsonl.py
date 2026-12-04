import json

import pytest

from ancore_common.jsonl import BadLine, validate


def write(tmp_path, lines):
    p = tmp_path / "d.jsonl"
    p.write_text("\n".join(lines) + "\n")
    return p


def test_counts_chat_and_prompt_rows(tmp_path):
    chat = json.dumps({"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]})
    qa = json.dumps({"prompt": "2+2?", "answer": 4})
    assert validate(write(tmp_path, [chat, "", qa])) == 2


@pytest.mark.parametrize(
    "bad, reason",
    [
        ("{not json", "not valid JSON"),
        ('{"messages": []}', "non-empty"),
        ('{"messages": [{"role": "bot", "content": "x"}]}', "role"),
        ('{"text": "x"}', "needs 'messages'"),
    ],
)
def test_reports_first_bad_line(tmp_path, bad, reason):
    good = json.dumps({"prompt": "a", "completion": "b"})
    with pytest.raises(BadLine) as e:
        validate(write(tmp_path, [good, bad]))
    assert e.value.line == 2 and reason in str(e.value)

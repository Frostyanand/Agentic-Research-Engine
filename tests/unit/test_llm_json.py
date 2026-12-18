import pytest

from research_engine.llm.client import ChatMessage, LLMBadOutput, complete_json
from research_engine.llm.jsonfix import extract_json
from tests.fakes import FakeLLM

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("raw,expected", [
    ('{"a": 1}', {"a": 1}),
    ('<think>hmm {"no": 1}</think>\n{"a": 2}', {"a": 2}),
    ('Sure! ```json\n{"a": [1, 2,],}\n```', {"a": [1, 2]}),
    ("{'a': 'x', 'b': True}", {"a": "x", "b": True}),
    ('Here you go: {"a": {"b": "c"}} hope it helps', {"a": {"b": "c"}}),
    ('{"a": [1, 2, {"b": "c"', {"a": [1, 2, {"b": "c"}]}),
    ('[{"q": "x"}]', [{"q": "x"}]),
])
def test_extract_json(raw, expected):
    assert extract_json(raw) == expected


def test_extract_json_none():
    with pytest.raises(ValueError):
        extract_json("no json at all")


async def test_complete_json_retries_once():
    calls = {"n": 0}

    def reply(_):
        calls["n"] += 1
        return "garbage" if calls["n"] == 1 else '{"ok": true}'

    llm = FakeLLM([(".*", reply)])
    assert await complete_json(llm, [ChatMessage("user", "x")], '{"ok": bool}') == {"ok": True}
    assert calls["n"] == 2


async def test_complete_json_gives_up():
    with pytest.raises(LLMBadOutput):
        await complete_json(FakeLLM([(".*", "never json")]), [ChatMessage("user", "x")], "{}")


def test_truncated_inside_string():
    raw = '{"sub_questions": [{"question": "A?", "queries": ["a"]}], "outline": ["Intro", "Conclusion: Recommendation for Wo'
    data = extract_json(raw)
    assert data["sub_questions"][0]["question"] == "A?" and data["outline"][0] == "Intro"

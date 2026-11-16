"""Provider 'reasoning' text must never reach the gateway's caller."""
from fastapi.testclient import TestClient

from core.sanitize import strip_reasoning
from main import create_app
from tests.conftest import BODY, HEADERS


def test_strips_reasoning_from_every_choice_and_top_level():
    resp = {
        "reasoning": "top-level thoughts",
        "choices": [
            {"message": {"role": "assistant", "content": "hi", "reasoning": "secret"}},
            {"message": {"role": "assistant", "content": "yo", "reasoning": "more"}},
        ],
    }
    out = strip_reasoning(resp)
    assert "reasoning" not in out
    assert [c["message"] for c in out["choices"]] == [
        {"role": "assistant", "content": "hi"}, {"role": "assistant", "content": "yo"}]


def test_leaves_normal_responses_alone_and_tolerates_odd_shapes():
    normal = {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}
    assert strip_reasoning(normal) == normal
    assert strip_reasoning({"choices": None}) == {"choices": None}
    assert strip_reasoning({"choices": ["x", {"message": "y"}]}) == {"choices": ["x", {"message": "y"}]}
    assert strip_reasoning("not a dict") == "not a dict"


class ReasoningProvider:
    name, is_real = "groq", True

    async def chat(self, body):
        return {"choices": [{"message": {"role": "assistant", "content": "hi",
                                         "reasoning": "chain of thought"}}]}


def test_endpoint_response_has_no_reasoning(settings):
    c = TestClient(create_app(settings, providers=[ReasoningProvider()]))
    r = c.post("/v1/chat/completions", json=BODY, headers=HEADERS)
    assert r.status_code == 200
    assert "reasoning" not in r.text
    assert r.json()["choices"][0]["message"]["content"] == "hi"

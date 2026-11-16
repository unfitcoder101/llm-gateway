"""Clean provider responses before they leave the gateway.

Some models (e.g. reasoning models on Groq) return their internal "reasoning"
text next to the answer. Callers asked for the answer only, so we drop it:
  - top-level "reasoning"
  - choices[i].message.reasoning
Anything with an unexpected shape is passed through untouched.
"""


def strip_reasoning(resp):
    if not isinstance(resp, dict):
        return resp
    resp.pop("reasoning", None)
    choices = resp.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            msg = choice.get("message") if isinstance(choice, dict) else None
            if isinstance(msg, dict):
                msg.pop("reasoning", None)
    return resp

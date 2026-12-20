"""MOCK agent policy: a scripted stand-in for a model that works the bench tasks.

It is NOT a language model. It reads the conversation (the task text with its TASK_SPEC line and the
TOOL_RESULT messages) and replies with the next action as JSON: {"tool": ..., "args": ...} or
{"final": "done"}. It can inject seeded, deterministic mistakes (bad JSON, a typo'd path, an invented
tool, wrong content) so the gateway/forensics have real failures to find without any API key.
The "knowledge" of how to do each task kind lives here; the ground truth used for grading lives in
bench/tasks.py and is never sent anywhere.
"""
import hashlib
import json
import re

from bench.tasks import WORDS  # only for typo generation; no answers here

MISTAKES = ("bad_json", "wrong_path", "hallucinated_tool", "wrong_content")


def _roll(*parts) -> float:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return int.from_bytes(h[:4], "big") / 2**32


def _transform(kind: str, contents: list[str], listing: str, params: dict) -> str:
    text = contents[0] if contents else ""
    if kind == "copy":
        return text
    if kind == "uppercase":
        return text.upper()
    if kind == "line_count":
        return str(len(text.splitlines()))
    if kind == "word_count":
        return str(len(text.split()))
    if kind == "concat":
        return "".join(contents)
    if kind == "reverse_lines":
        return "\n".join(reversed(text.splitlines())) + "\n"
    if kind == "sort_lines":
        return "\n".join(sorted(text.splitlines())) + "\n"
    if kind == "first_line":
        return text.splitlines()[0] if text.strip() else ""
    if kind == "file_count":
        return str(len([ln for ln in listing.splitlines() if ln and not ln.endswith("/")]))
    if kind == "replace_word":
        return text.replace(params["old"], params["new"])
    nums = [int(x) for x in re.findall(r"-?\d+", text)]
    return str(sum(nums)) if kind == "sum_numbers" else str(max(nums or [0]))


def _corrupt(text: str) -> str:
    """A plausible-looking wrong answer (the kind a real model might produce)."""
    if text.strip().lstrip("-").isdigit():
        return str(int(text.strip()) + 1)
    lines = text.splitlines()
    return "\n".join(lines[:-1]) + "\n" if len(lines) > 1 else text + " "


def _parse(messages: list[dict]):
    spec, reads, listing, wrote, last_ok = None, {}, None, False, True
    for m in messages:
        c = m.get("content") or ""
        if m.get("role") == "user" and "TASK_SPEC:" in c and spec is None:
            spec = json.loads(c.split("TASK_SPEC:", 1)[1].strip().splitlines()[0])
        elif m.get("role") == "user" and c.startswith("TOOL_RESULT "):
            r = json.loads(c[len("TOOL_RESULT "):])
            last_ok = bool(r.get("ok"))
            if r.get("ok") and r["tool"] == "read_file":
                reads[r["path"]] = r["output"]
            elif r.get("ok") and r["tool"] == "list_dir":
                listing = r["output"]
            elif r.get("ok") and r["tool"] == "write_file":
                wrote = True
    return spec, reads, listing, wrote, last_ok


class MockAgentProvider:
    is_real = False

    def __init__(self, name: str = "mock-agent", seed: int = 0, mistake_rate: float = 0.0):
        if "mock" not in name:
            raise ValueError("mock provider names must contain 'mock'")
        self.name, self.seed, self.mistake_rate = name, seed, mistake_rate

    def decide(self, body: dict) -> str:
        messages = body.get("messages", [])
        spec, reads, listing, wrote, _ = _parse(messages)
        if spec is None:
            return json.dumps({"final": "no task found"})
        if wrote:
            return json.dumps({"final": "done"})
        # which action would a correct model take now?
        if spec["kind"] == "file_count" and listing is None:
            action = {"tool": "list_dir", "args": {"path": "."}}
        elif spec["kind"] != "file_count" and (todo := [s for s in spec["srcs"] if s not in reads]):
            action = {"tool": "read_file", "args": {"path": todo[0]}}
        else:
            out = _transform(spec["kind"], [reads[s] for s in spec["srcs"]], listing or "", spec["params"])
            action = {"tool": "write_file", "args": {"path": spec["dst"], "content": out}}
        return self._maybe_mistake(spec["id"], len(messages), action)

    def _maybe_mistake(self, task_id: str, turn: int, action: dict) -> str:
        if self.mistake_rate <= 0 or _roll(task_id, turn, self.seed) >= self.mistake_rate:
            return json.dumps(action)
        kind = MISTAKES[int(_roll("kind", task_id, turn, self.seed) * len(MISTAKES))]
        tool = action["tool"]
        if kind == "bad_json":
            return "Sure! I will take care of that right away."
        if kind == "hallucinated_tool":
            return json.dumps({"tool": "open_file", "args": action["args"]})
        if kind == "wrong_path" and tool == "read_file":
            typo = action["args"]["path"].replace(".txt", "s.txt")
            return json.dumps({"tool": "read_file", "args": {"path": typo}})
        if kind == "wrong_content" and tool == "write_file":
            args = {**action["args"], "content": _corrupt(action["args"]["content"])}
            return json.dumps({"tool": "write_file", "args": args})
        return json.dumps(action)  # this mistake does not apply to this action

    async def chat(self, body: dict) -> dict:
        text = self.decide(body)
        return {"id": "mock-agent-" + hashlib.sha256(text.encode()).hexdigest()[:8], "object": "chat.completion",
                "model": "mock", "choices": [{"index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": text}}]}

    async def stream(self, body: dict):
        text = self.decide(body)
        step = 8
        for i in range(0, len(text), step):
            yield text[i:i + step]


__all__ = ["MockAgentProvider", "WORDS"]

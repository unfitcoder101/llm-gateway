"""A small tool-using agent loop. It talks ONLY to the gateway (HTTP) and to its own Sandbox.

Protocol (works with any model and with the scripted mock): each turn the model must reply with ONE
JSON object, either {"tool": "<name>", "args": {...}} or {"final": "<text>"}. Tool results are fed back as
a user message "TOOL_RESULT {json}". (If the gateway reply carries OpenAI `tool_calls`, those are used
instead; a trusted caller can pass tools=TOOL_SCHEMAS.)

Every gateway call carries x-run-id and x-step, so the whole run is one trace. Things the gateway
cannot see (a tool error, unparseable model output, giving up) are reported to
POST /runs/{id}/events so forensics can use them.
"""
import json
import time
from dataclasses import dataclass, field

from agent.tools import Sandbox, ToolError

SYSTEM = ("You are a careful assistant with file tools. Reply with ONE JSON object per turn: "
          '{"tool": "read_file|write_file|list_dir", "args": {...}} or {"final": "<text>"}. '
          "No other text.")
REPAIR = "Your last reply was not a single valid JSON object. Reply with JSON only."


@dataclass
class AgentResult:
    run_id: str
    finished: bool = False          # the model said {"final": ...}
    steps: int = 0                  # gateway calls made
    tool_calls: int = 0
    tool_errors: int = 0
    bad_outputs: int = 0
    gateway_errors: list[int] = field(default_factory=list)
    error: str | None = None
    latency_ms: float = 0.0
    tokens: int = 0


def parse_action(message: dict) -> dict | None:
    """Return {"tool","args"} / {"final"} from a chat message, or None if it is not usable."""
    calls = message.get("tool_calls")
    if calls:
        fn = calls[0].get("function", {})
        try:
            return {"tool": fn["name"], "args": json.loads(fn.get("arguments") or "{}")}
        except (KeyError, ValueError):
            return None
    text = (message.get("content") or "").strip()
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    if isinstance(obj, dict) and ("final" in obj or isinstance(obj.get("tool"), str)):
        return obj
    return None


async def _report(client, run_id, headers, step, kind, detail):
    try:
        await client.post(f"/runs/{run_id}/events", json={"kind": kind, "step": step, "detail": detail},
                          headers=headers)
    except Exception:  # reporting is best-effort: it must never break the agent
        pass


async def _ask(client, messages, run_id, step, headers, stream, tools):
    """One gateway call. Returns (status, message_dict_or_None, interrupted_flag)."""
    h = {"x-tenant": "bench", "x-feature": "agent", "x-request-id": f"{run_id}-s{step}",
         "x-run-id": run_id, "x-step": str(step), "x-expect": "json", **headers}
    body: dict = {"messages": messages, "temperature": 0, "max_tokens": 256}
    if tools:
        body["tools"] = tools
    if not stream:
        r = await client.post("/v1/chat/completions", json=body, headers=h)
        if r.status_code == 502 and r.json().get("error", {}).get("type") == "bad_output":
            # Every provider broke the output contract. The reply text is gone, but the agent can still
            # ask again with the repair message, exactly as for a junk reply it received itself.
            return 200, {"role": "assistant", "content": ""}, False
        if r.status_code != 200:
            return r.status_code, None, False
        return 200, r.json()["choices"][0]["message"], False
    text, interrupted = "", False
    async with client.stream("POST", "/v1/chat/completions", json={**body, "stream": True}, headers=h) as r:
        if r.status_code != 200:
            await r.aread()
            return r.status_code, None, False
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            obj = json.loads(line[6:])
            if "error" in obj:
                interrupted = True
            else:
                text += obj["choices"][0]["delta"].get("content") or ""
    return 200, {"role": "assistant", "content": text}, interrupted


async def run_agent(client, task_prompt: str, sandbox: Sandbox, run_id: str, *, max_steps: int = 14,
                    gateway_retries: int = 1, stream: bool = False, headers: dict | None = None,
                    tools: list | None = None) -> AgentResult:
    headers = headers or {}
    res = AgentResult(run_id)
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task_prompt}]
    start, consecutive_gw = time.perf_counter(), 0
    while res.steps < max_steps:
        res.steps += 1
        status, msg, interrupted = await _ask(client, messages, run_id, res.steps, headers, stream, tools)
        if status != 200 or interrupted:
            res.gateway_errors.append(status if status != 200 else 599)
            consecutive_gw += 1
            if consecutive_gw > gateway_retries:     # the same call kept failing: give up
                res.error = f"gateway failed ({res.gateway_errors[-1]}) after {consecutive_gw} tries"
                await _report(client, run_id, headers, res.steps, "agent_error", {"error": res.error})
                break
            continue                                  # retry the same turn (a new step number)
        consecutive_gw = 0
        res.tokens += len(json.dumps(messages)) // 4
        action = parse_action(msg)
        if action is None:
            res.bad_outputs += 1
            await _report(client, run_id, headers, res.steps, "bad_output",
                          {"reply_snippet": (msg.get("content") or "")[:60]})
            messages += [{"role": "assistant", "content": msg.get("content") or ""},
                         {"role": "user", "content": REPAIR}]
            continue
        messages.append({"role": "assistant", "content": json.dumps(action)})
        if "final" in action:
            res.finished = True
            break
        res.tool_calls += 1
        args = action.get("args", {})
        try:
            out = sandbox.call(action["tool"], args)
            payload = {"tool": action["tool"], "ok": True, "output": out, "path": args.get("path")}
        except ToolError as e:
            res.tool_errors += 1
            payload = {"tool": action["tool"], "ok": False, "output": str(e), "path": args.get("path")}
            await _report(client, run_id, headers, res.steps, "tool_error",
                          {"tool": action["tool"], "error": str(e)})
        messages.append({"role": "user", "content": "TOOL_RESULT " + json.dumps(payload)})
    else:
        res.error = f"gave up after {max_steps} steps"
        await _report(client, run_id, headers, res.steps, "agent_error", {"error": res.error})
    res.latency_ms = round((time.perf_counter() - start) * 1000, 1)
    return res

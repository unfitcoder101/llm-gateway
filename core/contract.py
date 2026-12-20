"""Output contracts: what the caller says the answer must look like.

A request declares a contract with `response_format` {"type": "json_object"} or
{"type": "json_schema", "json_schema": {"schema": {...}}}, or with the header `x-expect: json`
(`x-expect-json: true` is accepted as an alias). The gateway then checks each provider's reply
BEFORE returning it; an invalid reply is treated as a failed provider call of kind "bad_output"
and routing moves on to the next provider (core/failover.py, docs/adr/0008-bad-output.md).

Only what is cheap to check is checked: valid JSON, JSON object, and a small subset of JSON Schema
(type, required, properties, items). It does not judge whether the content is CORRECT.
Streaming replies cannot be checked before the first byte is sent; they are not validated.
"""
import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Contract:
    kind: str                      # "json" | "json_object" | "json_schema"
    schema: dict | None = None


def contract_from_request(body: dict, headers) -> Contract | None:
    rf = body.get("response_format")
    if isinstance(rf, dict):
        if rf.get("type") == "json_object":
            return Contract("json_object")
        if rf.get("type") == "json_schema":
            schema = (rf.get("json_schema") or {}).get("schema")
            return Contract("json_schema", schema if isinstance(schema, dict) else None)
    if str(headers.get("x-expect", "")).lower() == "json" or str(headers.get("x-expect-json", "")).lower() == "true":
        return Contract("json")
    return None


def response_text(response: dict | None) -> str | None:
    try:
        content = response["choices"][0]["message"].get("content")      # type: ignore[index]
    except (KeyError, IndexError, TypeError, AttributeError):
        return None
    return content if isinstance(content, str) else None


def _parse(text: str):
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    return json.loads((m.group(1) if m else text).strip())


_TYPES: dict[str, type | tuple] = {"object": dict, "array": list, "string": str, "boolean": bool,
          "integer": int, "number": (int, float), "null": type(None)}


def _schema_errors(value, schema: dict, path: str = "", depth: int = 0) -> list[str]:
    if depth > 8:   # a caller-supplied schema must not make us recurse without bound
        return []
    t = schema.get("type")
    if t in _TYPES:
        py = _TYPES[t]
        wrong_bool = isinstance(value, bool) and t in ("integer", "number")
        if not isinstance(value, py) or wrong_bool:
            return [f"{path or 'value'}: expected {t}"]
    errs: list[str] = []
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errs.append(f"missing required key '{key}'")
        for key, sub in (schema.get("properties") or {}).items():
            if key in value and isinstance(sub, dict):
                errs += _schema_errors(value[key], sub, key if not path else f"{path}.{key}", depth + 1)
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, item in enumerate(value[:50]):
            errs += _schema_errors(item, schema["items"], f"{path}[{i}]", depth + 1)
    return errs


def validate(contract: Contract, response: dict | None) -> tuple[bool, str]:
    """(ok, reason). A reply that is only a tool call has no text to validate and passes."""
    try:
        msg = response["choices"][0]["message"]                         # type: ignore[index]
        if msg.get("tool_calls") and not msg.get("content"):
            return True, ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return False, "no content"
    text = response_text(response)
    if not text or not text.strip():
        return False, "no content"
    try:
        value = _parse(text)
    except ValueError:
        return False, "not valid JSON"
    if contract.kind == "json_object" and not isinstance(value, dict):
        return False, "not a JSON object"
    if contract.kind == "json_schema" and contract.schema:
        errs = _schema_errors(value, contract.schema)
        if errs:
            return False, f"schema: {errs[0]}"
    return True, ""

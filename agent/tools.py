"""Tools for the demo agent: read_file, write_file, list_dir, confined to one temp directory.

!!! THIS IS NOT A PRODUCTION SANDBOX !!!
It is a path check, not isolation. It stops the obvious escapes (`../`, absolute paths, symlinks
pointing outside, NUL bytes) and caps sizes, but it cannot stop: a race between the check and the
use (TOCTOU, e.g. someone swapping a directory for a symlink in between), hard links to outside files,
or anything the process itself is allowed to do. Real isolation needs a container/VM and a
low-privilege user. Use it only on a throwaway directory you created.
"""
import os
from collections.abc import Callable
from pathlib import Path

MAX_READ = 20_000
MAX_WRITE = 20_000
MAX_ENTRIES = 200


class ToolError(Exception):
    """A tool refused or failed. The message is shown to the model, so keep it short and safe."""


class Sandbox:
    def __init__(self, root: str | Path):
        self.root = os.path.realpath(root)  # resolve our own root once, symlinks included
        if not os.path.isdir(self.root):
            raise ValueError(f"sandbox root is not a directory: {root}")

    def _resolve(self, rel: str, must_exist: bool) -> str:
        if not isinstance(rel, str) or not rel or "\x00" in rel:
            raise ToolError("path must be a non-empty string without NUL bytes")
        if os.path.isabs(rel):
            raise ToolError("absolute paths are not allowed; use a path relative to the workspace")
        candidate = os.path.join(self.root, rel)
        # realpath follows every symlink in the path. If the result leaves the root, refuse.
        # For a file that does not exist yet (write), resolve its parent directory instead.
        probe = candidate if must_exist or os.path.lexists(candidate) else os.path.dirname(candidate)
        real = os.path.realpath(probe)
        if os.path.commonpath([real, self.root]) != self.root:
            raise ToolError("path escapes the workspace")
        if not must_exist and not os.path.lexists(candidate):
            return os.path.join(real, os.path.basename(candidate))
        if os.path.islink(candidate) and os.path.realpath(candidate) != real:
            raise ToolError("path escapes the workspace")
        return real

    def read_file(self, path: str) -> str:
        real = self._resolve(path, must_exist=True)
        if not os.path.isfile(real):
            raise ToolError(f"not a file: {path}")
        with open(real, "rb") as f:
            data = f.read(MAX_READ + 1)
        if len(data) > MAX_READ:
            raise ToolError(f"file too large (limit {MAX_READ} bytes)")
        return data.decode("utf-8", errors="replace")

    def write_file(self, path: str, content: str) -> str:
        if not isinstance(content, str) or len(content.encode()) > MAX_WRITE:
            raise ToolError(f"content must be a string up to {MAX_WRITE} bytes")
        real = self._resolve(path, must_exist=False)
        if os.path.isdir(real):
            raise ToolError(f"is a directory: {path}")
        os.makedirs(os.path.dirname(real), exist_ok=True)
        if os.path.commonpath([os.path.realpath(os.path.dirname(real)), self.root]) != self.root:
            raise ToolError("path escapes the workspace")  # re-check after makedirs
        with open(real, "w", encoding="utf-8") as f:
            f.write(content)
        return f"wrote {len(content)} characters to {path}"

    def list_dir(self, path: str = ".") -> str:
        real = self._resolve(path, must_exist=True)
        if not os.path.isdir(real):
            raise ToolError(f"not a directory: {path}")
        names = sorted(os.listdir(real))[:MAX_ENTRIES]
        return "\n".join(n + ("/" if os.path.isdir(os.path.join(real, n)) else "") for n in names)

    def call(self, name: str, args: dict) -> str:
        """Dispatch one tool call by name. Unknown tools and bad arguments are ToolErrors."""
        table: dict[str, Callable[..., str]] = {"read_file": self.read_file, "write_file": self.write_file, "list_dir": self.list_dir}
        if name not in table:
            raise ToolError(f"unknown tool: {name}")
        if not isinstance(args, dict):
            raise ToolError("args must be an object")
        try:
            return table[name](**args)
        except TypeError as e:
            raise ToolError(f"bad arguments for {name}: {e}") from None
        except OSError as e:
            raise ToolError(f"{name} failed: {type(e).__name__}") from None


TOOL_SCHEMAS = [
    {"type": "function", "function": {"name": "read_file", "description": "Read a text file",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Write a text file",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"},
                    "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "list_dir", "description": "List a directory",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}]

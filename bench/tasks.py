"""Benchmark tasks (24) with deterministic verifiers.

Each task gives the agent some input files in a temp workspace and asks for ONE output file.
The verifier recomputes the right answer from the ORIGINAL input data (kept here, in this module,
outside the workspace) and compares it to what the agent wrote. So:
  - the expected answer never goes into the workspace, the tools, or any request;
  - the agent can only see the inputs and the task text.
tests/test_bench.py checks that claim. Data is synthetic and tiny: this measures the plumbing
(gateway protections, tracing, forensics), not model intelligence.
"""
import json
import os
from dataclasses import dataclass, field

WORDS = ["alpha", "bravo", "cedar", "delta", "ember", "fjord", "grove", "haze", "iris", "jolt",
         "kilo", "lumen", "maple", "nova", "onyx", "pine", "quartz", "reef", "sage", "tulip"]


@dataclass
class Task:
    id: str
    kind: str
    files: dict[str, str]
    srcs: list[str]
    dst: str
    params: dict = field(default_factory=dict)
    description: str = ""

    @property
    def prompt(self) -> str:
        spec = {"id": self.id, "kind": self.kind, "srcs": self.srcs, "dst": self.dst,
                "params": self.params}
        return (f"{self.description}\nUse the tools (read_file, write_file, list_dir) to do this, "
                f"then reply with {{\"final\": \"done\"}}.\nTASK_SPEC: {json.dumps(spec)}")


def _lines(n: int, shift: int) -> str:
    return "\n".join(f"{WORDS[(i * 3 + shift) % 20]} {WORDS[(i + shift) % 20]}" for i in range(n)) + "\n"


def _nums(n: int, shift: int) -> str:
    return "\n".join(str((i * 37 + shift * 11) % 91 + 3) for i in range(n)) + "\n"


def build_tasks() -> list[Task]:
    t: list[Task] = []
    for i in (1, 2):
        s, d = f"in{i}.txt", f"out{i}.txt"
        t.append(Task(f"copy-{i}", "copy", {s: _lines(4 + i, i)}, [s], d,
                      description=f"Copy the contents of {s} into a new file {d}."))
        t.append(Task(f"upper-{i}", "uppercase", {s: _lines(3 + i, i + 4)}, [s], d,
                      description=f"Write the contents of {s} in UPPERCASE to {d}."))
        t.append(Task(f"lines-{i}", "line_count", {s: _lines(5 + 3 * i, i)}, [s], d,
                      description=f"Count the lines in {s} and write just the number to {d}."))
        t.append(Task(f"words-{i}", "word_count", {s: _lines(2 + i, i + 2)}, [s], d,
                      description=f"Count the words in {s} and write just the number to {d}."))
        t.append(Task(f"concat-{i}", "concat", {"p.txt": _lines(2, i), "q.txt": _lines(3, i + 7)},
                      ["p.txt", "q.txt"], d,
                      description=f"Write the contents of p.txt followed by q.txt into {d}."))
        t.append(Task(f"reverse-{i}", "reverse_lines", {s: _lines(4 + i, i + 1)}, [s], d,
                      description=f"Write the lines of {s} to {d} in reverse order."))
        t.append(Task(f"sort-{i}", "sort_lines", {s: _lines(5 + i, i + 9)}, [s], d,
                      description=f"Write the lines of {s}, sorted alphabetically, to {d}."))
        t.append(Task(f"first-{i}", "first_line", {s: _lines(4 + i, i + 5)}, [s], d,
                      description=f"Write only the first line of {s} to {d}."))
        t.append(Task(f"filecount-{i}", "file_count", {f"f{j}.txt": "x\n" for j in range(2 + i * 2)},
                      [], d, description=f"Count the files in the workspace and write the number to {d}."))
        old, new = WORDS[(i + 3) % 20], "REPLACED"
        t.append(Task(f"replace-{i}", "replace_word", {s: _lines(4, i + 3)}, [s], d,
                      {"old": old, "new": new},
                      f"Replace every occurrence of the word '{old}' in {s} with '{new}' and write the result to {d}."))
        t.append(Task(f"sum-{i}", "sum_numbers", {"nums.txt": _nums(4 + i, i)}, ["nums.txt"], d,
                      description=f"Add up the numbers in nums.txt (one per line) and write the total to {d}."))
        t.append(Task(f"max-{i}", "max_number", {"nums.txt": _nums(5 + i, i + 3)}, ["nums.txt"], d,
                      description=f"Find the largest number in nums.txt and write it to {d}."))
    return t


TASKS = build_tasks()


def setup(task: Task, root: str):
    """Create the task's input files in the (empty) workspace."""
    for name, content in task.files.items():
        with open(os.path.join(root, name), "w", encoding="utf-8") as f:
            f.write(content)


def expected_output(task: Task) -> str:
    """Ground truth, computed from the original inputs. Only the verifier calls this."""
    k, files = task.kind, task.files
    text = files[task.srcs[0]] if task.srcs else ""
    if k == "copy":
        return text
    if k == "uppercase":
        return text.upper()
    if k == "line_count":
        return str(len(text.splitlines()))
    if k == "word_count":
        return str(len(text.split()))
    if k == "concat":
        return "".join(files[s] for s in task.srcs)
    if k == "reverse_lines":
        return "\n".join(reversed(text.splitlines())) + "\n"
    if k == "sort_lines":
        return "\n".join(sorted(text.splitlines())) + "\n"
    if k == "first_line":
        return text.splitlines()[0]
    if k == "file_count":
        return str(len(files))
    if k == "replace_word":
        return text.replace(task.params["old"], task.params["new"])
    nums = [int(x) for x in text.split()]
    return str(sum(nums)) if k == "sum_numbers" else str(max(nums))


def verify(task: Task, root: str) -> tuple[bool, str]:
    """Compare the agent's output file to the ground truth (whitespace at the ends is ignored)."""
    path = os.path.join(root, task.dst)
    if not os.path.isfile(path):
        return False, f"{task.dst} was not created"
    with open(path, encoding="utf-8") as f:
        got = f.read()
    if got.strip() == expected_output(task).strip():
        return True, "ok"
    return False, f"{task.dst} has wrong content"

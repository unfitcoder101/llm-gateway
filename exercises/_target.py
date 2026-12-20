"""Chooses which implementation an exercise test runs against.

Default: YOUR file (exercises/<name>/my_<name>.py).
EXERCISES_USE_REFERENCE=1: the reference in core/ (used to prove the tests themselves are right).
"""
import importlib
import os


def target(mine: str, reference: str):
    return importlib.import_module(reference if os.environ.get("EXERCISES_USE_REFERENCE") == "1" else mine)

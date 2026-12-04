"""Build-failing hexagonal architecture boundary tests for app/core/."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parents[2] / "app" / "core"

FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "fastapi",
    "starlette",
    "pydantic",
    "sqlalchemy",
    "psycopg",
    "httpx",
    "requests",
    "google",
    "openai",
    "anthropic",
    "opentelemetry",
    "git",
    "kubernetes",
    "simpy",
    "numpy",
    "sklearn",
    "flwr",
    "web3",
    "cryptography",
    "app.adapters",
    "app.api",
    "app.worker",
    "extensions",
)


def _is_forbidden_module(module_name: str) -> bool:
    for prefix in FORBIDDEN_PREFIXES:
        if module_name == prefix or module_name.startswith(f"{prefix}."):
            return True
    top_level = module_name.split(".", 1)[0]
    if top_level == "app":
        return not (module_name == "app.core" or module_name.startswith("app.core."))
    return top_level not in sys.stdlib_module_names


def find_forbidden_imports(source: str, filename: str = "<memory>") -> list[str]:
    """Return a list of boundary violation descriptions in Python source."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_forbidden_module(alias.name):
                    violations.append(f"{filename}:{node.lineno}: forbidden import '{alias.name}'")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                continue
            module = node.module or ""
            if _is_forbidden_module(module):
                violations.append(
                    f"{filename}:{node.lineno}: forbidden from-import '{module}'"
                )

    return violations


def test_core_has_no_forbidden_imports() -> None:
    """Every Python file in app/core/ must only import stdlib or app.core.*."""
    assert CORE_DIR.is_dir(), f"Expected core directory at {CORE_DIR}"
    py_files = sorted(CORE_DIR.rglob("*.py"))
    assert py_files, "Expected at least one .py file under app/core/"

    all_violations: list[str] = []
    for path in py_files:
        source = path.read_text(encoding="utf-8")
        rel = path.relative_to(CORE_DIR.parents[1])
        all_violations.extend(find_forbidden_imports(source, str(rel)))

    assert not all_violations, "Hexagonal boundary violations found:\n" + "\n".join(all_violations)


def test_boundary_guard_catches_injected_forbidden_imports() -> None:
    """Self-test proving the AST guard rejects forbidden framework/adapter imports."""
    bad_samples = [
        "import fastapi\n",
        "from app.adapters.storage import pg\n",
        "import sqlalchemy\n",
        "from pydantic import BaseModel\n",
        "import extensions.twin\n",
    ]
    for sample in bad_samples:
        violations = find_forbidden_imports(sample, "injected_sample.py")
        assert len(violations) == 1, f"Expected 1 violation for {sample!r}, got {violations}"

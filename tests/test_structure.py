"""The repo layout rules from CLAUDE.md that a test can check."""

import ast

import pytest

from modules.config import REPO_ROOT

ROOT_SCRIPTS = ["ocr", "review", "playlist", "score_ocr"]


def imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module.split(".")[0]


@pytest.mark.parametrize("script", ROOT_SCRIPTS)
def test_no_root_script_imports_another(script):
    # Code two scripts share belongs in modules/.
    others = set(ROOT_SCRIPTS) - {script}
    assert not others & set(imported_modules(REPO_ROOT / f"{script}.py"))

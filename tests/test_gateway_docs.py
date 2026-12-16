"""Every public function in gateway.py has a docstring, so a reader never has to open the file to know what it does."""
import ast
from pathlib import Path

GATEWAY = Path(__file__).resolve().parent.parent / "lumacode" / "gateway.py"


def _undocumented(tree):
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name.startswith("_"):
            continue
        doc = node.body[0]
        if not (isinstance(doc, ast.Expr) and isinstance(doc.value, ast.Constant) and isinstance(doc.value.value, str)):
            out.append(f"{node.name} (line {node.lineno})")
    return out


def test_every_public_function_documented():
    missing = _undocumented(ast.parse(GATEWAY.read_text()))
    assert not missing, "gateway.py functions without a docstring: " + ", ".join(missing)
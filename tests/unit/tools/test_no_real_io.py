import ast
from pathlib import Path


def test_tools_sources_do_not_import_or_call_real_io_apis() -> None:
    tools_dir = Path(__file__).parents[3] / "src" / "aeh" / "tools"
    forbidden_imports = {"socket", "subprocess"}
    forbidden_calls = {"open", "eval", "exec"}

    for source_path in tools_dir.glob("*.py"):
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(alias.name.split(".")[0] in forbidden_imports for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or "").split(".")[0] not in forbidden_imports
            elif isinstance(node, ast.Call):
                name = node.func.id if isinstance(node.func, ast.Name) else None
                assert name not in forbidden_calls
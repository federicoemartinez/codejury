import ast
import json
import sys
from pathlib import Path

PACKAGE = Path("src/codejury")
LAYERS = {
    "model": 0,
    "parsers": 1,
    "config": 2,
    "scope": 3,
    "sources": 4,
    "triage": 5,
    "backends": 6,
    "state": 6,
    "report": 7,
    "forge": 7,
    "cli": 8,
}
PROMPT = (
    "Does this import make a module depend on one from the same or a higher layer "
    "(model, parsers, config, scope, sources, triage, backends/state, report/forge, cli)? "
    "Imports under `if TYPE_CHECKING:` create no runtime dependency."
)


def imports(tree: ast.Module) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "codejury":
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("codejury."):
            found.append(((node.module or "").split(".")[1], node.lineno))
        elif isinstance(node, ast.Import):
            found.extend(
                (alias.name.split(".")[1], node.lineno)
                for alias in node.names
                if alias.name.startswith("codejury.")
            )
    return found


def check(path: Path) -> list[dict[str, object]]:
    layer = LAYERS.get(path.stem)
    if layer is None:
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return [
        {
            "rule_id": "layering",
            "path": path.as_posix(),
            "start_line": line,
            "message": f"{path.stem} (layer {layer}) imports {module} (layer {LAYERS[module]})",
            "prompt": PROMPT,
            "severity": "error",
        }
        for module, line in sorted(imports(tree), key=lambda item: item[1])
        if module != path.stem and LAYERS.get(module, -1) >= layer
    ]


if __name__ == "__main__":
    files = [Path(arg) for arg in sys.argv[1:]] or sorted(PACKAGE.glob("*.py"))
    _ = sys.stdout.write(json.dumps([c for f in files for c in check(f)]) + "\n")

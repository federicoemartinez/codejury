import ast
import json
import sys
from pathlib import Path

PACKAGE = Path("src/codejury")
_MIN_REPEATS = 2
PROMPT = (
    "Is this string literal a magic value for a closed set of codejury values that "
    "has, or should have, a StrEnum member, rather than vocabulary of an external "
    "format being parsed (JSON keys, SARIF levels, tool output values, git "
    "arguments) or a value whose repetition here is coincidental?"
)

_BLOCKS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _skip_nodes(tree: ast.Module) -> set[int]:
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, _BLOCKS) and node.body and isinstance(node.body[0], ast.Expr):
            first = node.body[0].value
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                skip.add(id(first))
        elif isinstance(node, ast.JoinedStr):
            # the literal text parts of an f-string, not expressions nested inside {...}
            skip.update(id(part) for part in node.values if isinstance(part, ast.Constant))
    return skip


def literals(path: Path) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    skip = _skip_nodes(tree)
    return [
        (node.value, node.lineno)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skip
        and any(char.isalnum() for char in node.value)
    ]


def check(
    path: Path, found: list[tuple[str, int]], occurrences: dict[str, list[tuple[Path, int]]]
) -> list[dict[str, object]]:
    candidates: list[dict[str, object]] = []
    for text, line in found:
        spots = occurrences[text]
        if len(spots) < _MIN_REPEATS:
            continue
        others = ", ".join(f"{p.as_posix()}:{ln}" for p, ln in spots if (p, ln) != (path, line))
        candidates.append(
            {
                "rule_id": "repeated-string",
                "path": path.as_posix(),
                "start_line": line,
                "message": f"{text!r} also at {others}",
                "prompt": PROMPT,
                "severity": "warning",
            }
        )
    return candidates


if __name__ == "__main__":
    per_file = {path: literals(path) for path in sorted(PACKAGE.glob("*.py"))}
    occurrences: dict[str, list[tuple[Path, int]]] = {}
    for file_path, file_literals in per_file.items():
        for text, line in file_literals:
            occurrences.setdefault(text, []).append((file_path, line))
    targets = [Path(arg) for arg in sys.argv[1:]] or list(per_file)
    results = [
        candidate
        for target in targets
        for candidate in check(target, per_file.get(target, literals(target)), occurrences)
    ]
    _ = sys.stdout.write(json.dumps(results) + "\n")

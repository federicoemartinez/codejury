import argparse
from collections.abc import Sequence
from importlib.metadata import version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hybrid-check",
        description="Static heuristics find candidates; an LLM triages them against project rules.",
    )
    _ = parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('hybrid-check')}"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _ = build_parser().parse_args(argv)
    return 0

<p align="center"><img src="docs/logo-wordmark.svg" alt="codejury" width="360"></p>

Static heuristics find candidates; an LLM triages them against project-specific rules.

Design: [docs/superpowers/specs/2026-12-19-codejury-design.md](docs/superpowers/specs/2026-12-19-codejury-design.md)

## Development

    make check      # format, lint, types, tests (100% branch coverage), audit, secrets, workflows
    make mutation   # mutation score >= 85%
    make dogfood    # runs codejury on itself (downloads pinned opengrep into .tools/)

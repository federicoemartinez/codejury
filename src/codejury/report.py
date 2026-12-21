import json
from collections import Counter
from dataclasses import dataclass

from codejury.model import STATUSES, Finding, TriageLevel


@dataclass(frozen=True)
class Summary:
    findings: list[Finding]
    dropped_without_prompt: Counter[str]
    out_of_scope: int
    skipped_sources: list[str]
    errors: list[str]


def render_text(summary: Summary) -> str:
    by_path: dict[str, list[Finding]] = {}
    for finding in summary.findings:
        by_path.setdefault(finding.candidate.path, []).append(finding)
    lines: list[str] = []
    for path in sorted(by_path, key=lambda p: (min(map(_rank, by_path[p])), p)):
        lines.append(path)
        for finding in sorted(by_path[path], key=lambda f: (_rank(f), f.candidate.start_line)):
            c = finding.candidate
            location = f"{c.start_line}-{c.end_line}"
            rule = f"{c.source}/{c.rule_id}"
            if finding.level != TriageLevel.NONE:
                rule += f" ({finding.level})"
            lines.append(f"  {location}  {finding.status}  {finding.severity}  {rule}  {c.message}")
            lines.append(f"      {finding.reason}")
        lines.append("")
    lines.append(_summary_line(summary))
    return "\n".join(lines) + "\n"


def render_json(summary: Summary) -> str:
    findings = [
        {
            "source": f.candidate.source,
            "rule_id": f.candidate.rule_id,
            "path": f.candidate.path,
            "start_line": f.candidate.start_line,
            "end_line": f.candidate.end_line,
            "message": f.candidate.message,
            "prompt": f.prompt,
            "severity": f.severity,
            "triage": f.level,
            "status": f.status,
            "reason": f.reason,
        }
        for f in summary.findings
    ]
    payload = {"findings": findings, "summary": _summary_object(summary)}
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def render_host(instructions: str, batches: list[dict[str, object]], summary: Summary) -> str:
    payload = {
        "instructions": instructions,
        "batches": batches,
        "summary": _summary_object(summary),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def _summary_object(summary: Summary) -> dict[str, object]:
    return {
        "counts": dict(Counter(f.status for f in summary.findings)),
        "out_of_scope": summary.out_of_scope,
        "dropped_without_prompt": dict(sorted(summary.dropped_without_prompt.items())),
        "skipped_sources": summary.skipped_sources,
        "errors": summary.errors,
    }


def _rank(finding: Finding) -> int:
    return STATUSES.index(finding.status)


def _summary_line(summary: Summary) -> str:
    counts = Counter(f.status for f in summary.findings)
    head = f"{len(summary.findings)} findings"
    if counts:
        head += ": " + ", ".join(f"{counts[s]} {s}" for s in STATUSES if counts[s])
    parts = [head]
    if summary.out_of_scope:
        parts.append(f"{summary.out_of_scope} out of scope")
    if summary.dropped_without_prompt:
        dropped = ", ".join(f"{k} ({v})" for k, v in sorted(summary.dropped_without_prompt.items()))
        parts.append(f"dropped without prompt: {dropped}")
    if summary.skipped_sources:
        parts.append(f"skipped (no files in scope): {', '.join(summary.skipped_sources)}")
    if summary.errors:
        parts.append(f"{len(summary.errors)} source error(s)")
    return "; ".join(parts)

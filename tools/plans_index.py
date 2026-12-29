#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BEGIN = "<!-- plans-index:begin -->"
END = "<!-- plans-index:end -->"
MISSING_STATUS = "상태 없음"

_STATUS_LINE = re.compile(
    r"^\s*(?:>\s*)?(?:-\s*)?(?P<bold>\*\*)?(?:상태|Status)\s*:"
    r"(?P<closed>\*\*)?\s*(?P<status>.*?)\s*$"
)
_STATUS_INLINE = re.compile(
    r"(?:^|·)\s*(?P<bold>\*\*)?(?:상태|Status)\s*:(?P<closed>\*\*)?\s*"
    r"(?P<status>.*?)\s*$"
)
_PARAGRAPH_END = re.compile(r"^\s*$|^\s*(?:[-*+]|#{1,6}|\d+[.)])\s")
_QUOTE_MARK = re.compile(r"^\s*>\s*")


class PlansIndexError(RuntimeError):
    pass


@dataclass(frozen=True)
class PlanRow:
    name: str
    title: str
    status: str


def _status_paragraph(match: re.Match[str], rest: list[str]) -> str:
    """The whole status paragraph: its own line plus the lines that continue it."""
    parts = [match.group("status")]
    for line in rest:
        if _PARAGRAPH_END.match(line):
            break
        parts.append(_QUOTE_MARK.sub("", line).strip())
    status = " ".join(part for part in parts if part)
    if match.group("bold") and not match.group("closed"):
        status = status.replace("**", "", 1)
    return status


def _read_plan(path: Path) -> PlanRow:
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        title_index = next(i for i, line in enumerate(lines) if line.startswith("# "))
    except StopIteration as error:
        raise PlansIndexError(f"{path}: first-level title is missing") from error
    title = lines[title_index][2:].strip()
    status = MISSING_STATUS
    for index in range(title_index + 1, min(title_index + 16, len(lines))):
        line = lines[index]
        match = _STATUS_LINE.match(line) or _STATUS_INLINE.search(line)
        if match is not None:
            status = _status_paragraph(match, lines[index + 1 :]) or MISSING_STATUS
            break
    return PlanRow(path.name, title, status)


def collect_rows(repo_root: Path) -> list[PlanRow]:
    plans = repo_root / "docs" / "plans"
    return [
        _read_plan(path)
        for path in sorted(plans.glob("*.md"), key=lambda path: path.name)
        if path.name != "INDEX.md"
    ]


def _cell(text: str) -> str:
    return text.replace("|", r"\|")


def render_table(rows: list[PlanRow]) -> str:
    lines = ["| Plan | Status |", "|---|---|"]
    lines.extend(f"| [{row.name}]({row.name}) | {_cell(row.status)} |" for row in rows)
    return "\n".join(lines)


def replace_generated(text: str, rows: list[PlanRow]) -> str:
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise PlansIndexError("INDEX.md must contain exactly one begin/end marker pair")
    start = text.index(BEGIN)
    end = text.index(END)
    if end < start:
        raise PlansIndexError("INDEX.md markers are out of order")
    generated = f"{BEGIN}\n{render_table(rows)}\n{END}"
    return text[:start] + generated + text[end + len(END) :]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tools/plans_index.py")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    index_path = repo_root / "docs" / "plans" / "INDEX.md"

    try:
        rows = collect_rows(repo_root)
        original = index_path.read_text(encoding="utf-8")
        updated = replace_generated(original, rows)
    except (OSError, PlansIndexError) as error:
        print(f"plans_index: ERROR — {error}", file=sys.stderr)
        return 2

    missing = sum(row.status == MISSING_STATUS for row in rows)
    if args.write:
        if updated != original:
            try:
                index_path.write_text(updated, encoding="utf-8")
            except OSError as error:
                print(f"plans_index: ERROR — {error}", file=sys.stderr)
                return 2
            print(f"plans_index: wrote {len(rows)} rows")
        else:
            print(f"plans_index: current — {len(rows)} rows")
        print(f"plans_index: {MISSING_STATUS} {missing} documents")
        return 0

    if updated != original:
        print("plans_index: STALE — run tools/plans_index.py --write")
        print(f"plans_index: {MISSING_STATUS} {missing} documents")
        return 1
    print(f"plans_index: OK — {len(rows)} rows")
    print(f"plans_index: {MISSING_STATUS} {missing} documents")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

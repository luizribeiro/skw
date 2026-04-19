from __future__ import annotations

import json
import re
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text


def _verdict_badge(rec: dict) -> str:
    if rec.get("error"):
        return "[white on red] ERROR [/]"
    if rec.get("correct") is True:
        return "[white on green] PASS  [/]"
    if rec.get("correct") is False:
        return "[white on red] FAIL  [/]"
    return "[black on yellow] UNPARSED [/]"


def _header_table(rec: dict) -> Table:
    t = Table.grid(padding=(0, 2))
    t.add_column(style="dim", justify="right")
    t.add_column()
    t.add_row("model", f"[bold]{rec['model']}[/]")
    t.add_row("problem", f"[cyan]{rec['problem_id']}[/]")
    t.add_row("equation1", f"[magenta]{rec.get('equation1', '?')}[/]")
    t.add_row("equation2", f"[magenta]{rec.get('equation2', '?')}[/]")
    t.add_row("expected", "TRUE" if rec.get("expected") else "FALSE")
    t.add_row("verdict reason", rec.get("reason", ""))
    meta = (
        f"tokens_out={rec.get('tokens_out')}  "
        f"latency={rec.get('latency_s')}s  "
        f"provider={rec.get('actual_provider')}  "
        f"finish={rec.get('finish_reason')}"
    )
    t.add_row("meta", f"[dim]{meta}[/]")
    if rec.get("error"):
        t.add_row("error", f"[red]{rec['error']}[/]")
    return t


def _response_panel(rec: dict) -> Panel:
    text = rec.get("response_text") or "[dim](no response captured)[/]"
    return Panel(
        Text(text, no_wrap=False),
        title="model response",
        title_align="left",
        border_style="dim",
        padding=(0, 1),
    )


def inspect_file(
    console: Console,
    path: Path,
    filter_mode: str = "failures",
    model: str | None = None,
    problem_id: str | None = None,
    limit: int | None = None,
    grep: str | None = None,
    ids_only: bool = False,
) -> int:
    if not path.exists():
        console.print(f"[red]no such file: {path}[/]")
        return 2

    records: list[dict] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    grep_re = re.compile(grep, re.IGNORECASE) if grep else None

    def keep(r: dict) -> bool:
        if model and r.get("model") != model:
            return False
        if problem_id and r.get("problem_id") != problem_id:
            return False
        if grep_re is not None:
            haystack = " ".join(str(r.get(k, "")) for k in ("reason", "response_text", "equation1", "equation2"))
            if not grep_re.search(haystack):
                return False
        if filter_mode == "all":
            return True
        if filter_mode == "errors":
            return bool(r.get("error"))
        if filter_mode == "passes":
            return r.get("correct") is True
        return r.get("correct") is not True  # failures

    filtered = [r for r in records if keep(r)]
    total = len(records)
    shown_records = filtered[:limit] if limit else filtered

    if ids_only:
        seen: set[str] = set()
        for rec in shown_records:
            pid = rec.get("problem_id")
            if pid and pid not in seen:
                seen.add(pid)
                print(pid)
        return 0

    console.print(
        f"[bold]inspect[/] [dim]{path}[/]  "
        f"[dim]filter=[/]{filter_mode}  "
        f"[dim]matched=[/]{len(filtered)}/{total}  "
        f"[dim]showing=[/]{len(shown_records)}"
    )
    console.print()

    for i, rec in enumerate(shown_records, start=1):
        header = Text.from_markup(
            f"{_verdict_badge(rec)}  [bold]{i}[/] / {len(shown_records)}"
        )
        console.print(Rule(header, style="dim"))
        console.print(_header_table(rec))
        console.print(_response_panel(rec))
        console.print()

    return 0

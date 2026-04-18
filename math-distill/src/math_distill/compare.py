from __future__ import annotations

import json
from pathlib import Path

from rich.console import Console
from rich.table import Table


def _load(path: Path) -> dict[tuple[str, str], dict]:
    out: dict[tuple[str, str], dict] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            out[(d["model"], d["problem_id"])] = d
    return out


def compare_files(
    console: Console,
    a_path: Path,
    b_path: Path,
    detail: bool = False,
    limit: int = 15,
) -> int:
    if not a_path.exists():
        console.print(f"[red]no such file: {a_path}[/]")
        return 2
    if not b_path.exists():
        console.print(f"[red]no such file: {b_path}[/]")
        return 2

    a = _load(a_path)
    b = _load(b_path)
    keys = sorted(set(a) & set(b))
    only_a = set(a) - set(b)
    only_b = set(b) - set(a)

    a_correct = sum(a[k]["correct"] is True for k in keys)
    b_correct = sum(b[k]["correct"] is True for k in keys)

    a_sha = next((d.get("prompt_sha") for d in a.values() if d.get("prompt_sha")), "?")
    b_sha = next((d.get("prompt_sha") for d in b.values() if d.get("prompt_sha")), "?")

    console.print(
        f"[bold]compare[/]  "
        f"A=[cyan]{a_path.name}[/] (sha={a_sha}, n={len(a)})  "
        f"B=[cyan]{b_path.name}[/] (sha={b_sha}, n={len(b)})  "
        f"shared={len(keys)}"
    )

    gained: list[tuple[str, str, dict, dict]] = []
    lost: list[tuple[str, str, dict, dict]] = []
    shared_wrong: list[tuple[str, str, dict, dict]] = []
    both_right = 0
    for model, pid in keys:
        ra, rb = a[(model, pid)], b[(model, pid)]
        oa = ra["correct"] is True
        ob = rb["correct"] is True
        if oa and ob:
            both_right += 1
        elif not oa and ob:
            gained.append((model, pid, ra, rb))
        elif oa and not ob:
            lost.append((model, pid, ra, rb))
        else:
            shared_wrong.append((model, pid, ra, rb))

    table = Table(header_style="bold cyan", title="A vs B")
    table.add_column("Bucket")
    table.add_column("Count", justify="right")
    table.add_column("Pct", justify="right")
    n = len(keys)
    table.add_row("both right", str(both_right), f"{both_right/n*100:5.1f}%" if n else "—")
    table.add_row("[green]B gained (A wrong → B right)[/]", str(len(gained)), f"{len(gained)/n*100:5.1f}%" if n else "—")
    table.add_row("[red]B lost (A right → B wrong)[/]", str(len(lost)), f"{len(lost)/n*100:5.1f}%" if n else "—")
    table.add_row("both wrong", str(len(shared_wrong)), f"{len(shared_wrong)/n*100:5.1f}%" if n else "—")
    console.print()
    console.print(table)
    console.print(
        f"\nA acc on shared: [bold]{a_correct/n*100:5.1f}%[/]   "
        f"B acc on shared: [bold]{b_correct/n*100:5.1f}%[/]   "
        f"Δ: [bold]{(b_correct - a_correct)/n*100:+5.1f}pp[/]"
    )
    if only_a or only_b:
        console.print(f"[dim](only in A: {len(only_a)}, only in B: {len(only_b)})[/]")

    if detail:
        for label, items in (("[green]gained[/]", gained), ("[red]lost[/]", lost)):
            if not items:
                continue
            console.print(f"\n[bold]{label}[/] (showing up to {limit}):")
            for model, pid, ra, rb in items[:limit]:
                exp = "T" if ra.get("expected") else "F"
                console.print(
                    f"  [cyan]{pid}[/] exp={exp}  "
                    f"E1=[magenta]{ra.get('equation1', '')}[/]  "
                    f"E2=[magenta]{ra.get('equation2', '')}[/]"
                )
                console.print(
                    f"      A: {(ra.get('reason') or '')[:100]}"
                )
                console.print(
                    f"      B: {(rb.get('reason') or '')[:100]}"
                )

    return 0

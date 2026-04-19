from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

RUNNING_MTIME_WINDOW_SECS = 60

from rich.console import Console
from rich.table import Table


@dataclass
class RunStats:
    path: Path
    problem_set: str
    prompt_name: str
    prompt_sha: str | None
    n: int
    correct: int
    expected_true: int
    correct_true: int
    expected_false: int
    correct_false: int
    errors: int
    avg_tokens_out: float
    median_latency: float
    mtime: float
    aborted_reason: str | None = None

    @property
    def acc(self) -> float:
        return self.correct / self.n if self.n else 0.0

    @property
    def t_recall(self) -> float:
        return self.correct_true / self.expected_true if self.expected_true else 0.0

    @property
    def f_recall(self) -> float:
        return self.correct_false / self.expected_false if self.expected_false else 0.0


_FILENAME_RE = re.compile(r"^(?P<problems>.+?)_(?P<prompt>[^_]+)(?:_\d+)?$")


def _parse_run_filename(stem: str, known_prompts: set[str]) -> tuple[str, str]:
    """Best-effort split of '<problems_stem>_<prompt_stem>' (with optional _N suffix).

    Strategy: try matching the longest known prompt name as a suffix; if no
    match, fall back to the last underscore-separated token.
    """
    base = re.sub(r"_(\d+)$", "", stem)
    for name in sorted(known_prompts, key=len, reverse=True):
        suffix = f"_{name}"
        if base.endswith(suffix):
            return base[: -len(suffix)], name
    if "_" in base:
        problems, prompt = base.rsplit("_", 1)
        return problems, prompt
    return base, "?"


def _file_prompt_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _scan_run(path: Path, prompts_dir: Path, known_prompts: set[str]) -> RunStats | None:
    try:
        records = [json.loads(line) for line in path.open() if line.strip()]
    except (OSError, json.JSONDecodeError):
        return None
    if not records:
        return None
    problem_set, prompt_name = _parse_run_filename(path.stem, known_prompts)

    aborted_reason: str | None = None
    meta_path = path.with_suffix(".meta.json")
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            aborted_reason = meta.get("aborted_reason")
        except (OSError, json.JSONDecodeError):
            pass

    recorded_sha: str | None = None
    for r in records:
        if r.get("prompt_sha"):
            recorded_sha = r["prompt_sha"]
            break

    n = len(records)
    correct = sum(r.get("correct") is True for r in records)
    expected_true = sum(bool(r.get("expected")) for r in records)
    correct_true = sum(r.get("correct") is True and r.get("expected") for r in records)
    expected_false = n - expected_true
    correct_false = correct - correct_true
    errors = sum(r.get("error") is not None for r in records)
    tokens = [r["tokens_out"] for r in records if r.get("tokens_out") is not None]
    lats = sorted(r["latency_s"] for r in records if r.get("latency_s") is not None)

    return RunStats(
        path=path,
        problem_set=problem_set,
        prompt_name=prompt_name,
        prompt_sha=recorded_sha,
        n=n,
        correct=correct,
        expected_true=expected_true,
        correct_true=correct_true,
        expected_false=expected_false,
        correct_false=correct_false,
        errors=errors,
        avg_tokens_out=(sum(tokens) / len(tokens)) if tokens else 0.0,
        median_latency=(lats[len(lats) // 2]) if lats else 0.0,
        mtime=path.stat().st_mtime,
        aborted_reason=aborted_reason,
    )


def render_leaderboard(
    console: Console,
    runs_dir: Path,
    prompts_dir: Path,
    problem_filter: str | None = None,
    prompt_filter: str | None = None,
    top: int | None = None,
    show_partial: bool = False,
) -> int:
    if not runs_dir.exists():
        console.print(f"[red]no runs dir: {runs_dir}[/]")
        return 2
    known_prompts = {p.stem for p in prompts_dir.rglob("*.txt")} if prompts_dir.exists() else set()

    current_prompt_shas = {p.stem: _file_prompt_hash(p) for p in prompts_dir.rglob("*.txt")} if prompts_dir.exists() else {}

    runs: list[RunStats] = []
    for path in sorted(runs_dir.glob("*.jsonl")):
        s = _scan_run(path, prompts_dir, known_prompts)
        if s is None:
            continue
        if problem_filter and not fnmatch.fnmatch(s.problem_set, problem_filter):
            continue
        if prompt_filter and not fnmatch.fnmatch(s.prompt_name, prompt_filter):
            continue
        runs.append(s)

    if not runs:
        console.print(f"[dim]no runs matched in {runs_dir}[/]")
        return 0

    grouped: dict[str, list[RunStats]] = defaultdict(list)
    for s in runs:
        grouped[s.problem_set].append(s)

    for problem_set in sorted(grouped):
        all_items = grouped[problem_set]
        full_n = max(s.n for s in all_items)
        complete = sorted((s for s in all_items if s.n == full_n), key=lambda x: -x.acc)
        partial = sorted((s for s in all_items if s.n < full_n), key=lambda x: -x.acc)

        _render_table(
            console, current_prompt_shas, f"{problem_set}  [dim](n={full_n})[/]", complete, top,
        )
        if show_partial and partial:
            _render_table(
                console,
                current_prompt_shas,
                f"{problem_set} partial  [dim](n<{full_n})[/]",
                partial,
                top,
                dim=True,
                show_reason=True,
            )
        elif partial:
            console.print(
                f"[dim]{problem_set}: {len(partial)} partial run(s) hidden (--partial to show)[/]"
            )
            console.print()
    return 0


def _render_table(
    console: Console,
    current_prompt_shas: dict[str, str],
    title: str,
    items: list[RunStats],
    top: int | None,
    dim: bool = False,
    show_reason: bool = False,
) -> None:
    if not items:
        return
    if top:
        items = items[:top]
    table = Table(
        title=title,
        title_style="bold dim" if dim else "bold",
        header_style="dim" if dim else "bold cyan",
    )
    table.add_column("Prompt", style="dim" if dim else "bold")
    table.add_column("Acc", justify="right")
    table.add_column("Correct", justify="right")
    table.add_column("T-rec", justify="right")
    table.add_column("F-rec", justify="right")
    table.add_column("Errors", justify="right", style="red")
    table.add_column("Tokens/out", justify="right", style="dim")
    table.add_column("Median", justify="right", style="dim")
    table.add_column("sha", justify="right", style="dim")
    if show_reason:
        table.add_column("status", style="yellow")
    table.add_column("file", justify="right", style="dim")
    for s in items:
        current = current_prompt_shas.get(s.prompt_name)
        sha_display = s.prompt_sha or "?"
        if current and s.prompt_sha and current != s.prompt_sha:
            sha_display = f"[red]{sha_display}≠cur[/]"
        if dim:
            acc_style = "dim"
        else:
            acc_style = "bold green" if s.acc >= 0.6 else ("yellow" if s.acc >= 0.5 else "red")
        row = [
            s.prompt_name,
            f"[{acc_style}]{s.acc * 100:5.1f}%[/]",
            f"{s.correct}/{s.n}",
            f"{s.t_recall * 100:5.1f}%",
            f"{s.f_recall * 100:5.1f}%",
            str(s.errors),
            f"{s.avg_tokens_out:6.0f}",
            f"{s.median_latency:5.1f}s",
            sha_display,
        ]
        if show_reason:
            if s.aborted_reason:
                status = s.aborted_reason[:60]
            elif time.time() - s.mtime < RUNNING_MTIME_WINDOW_SECS:
                status = "[bold green]running[/]"
            else:
                status = "partial (pre-meta)"
            row.append(status)
        row.append(s.path.name)
        table.add_row(*row)
    console.print(table)
    console.print()

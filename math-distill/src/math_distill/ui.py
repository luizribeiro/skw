from __future__ import annotations

from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.table import Table

from .baseline import Baseline, BaselineTracker
from .runner import ModelSummary, ProblemResult


def make_progress(console: Console) -> Progress:
    return Progress(
        SpinnerColumn(),
        TextColumn("[bold blue]{task.description}"),
        BarColumn(bar_width=None),
        MofNCompleteColumn(),
        TextColumn("[green]{task.fields[correct]}✓[/] [red]{task.fields[wrong]}✗[/] [yellow]{task.fields[err]}![/]"),
        TextColumn("acc=[bold]{task.fields[acc]}[/]"),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
        transient=False,
    )


def update_task_fields(summary: ModelSummary) -> dict[str, str]:
    wrong = summary.parsed - summary.correct
    return {
        "correct": str(summary.correct),
        "wrong": str(wrong),
        "err": str(summary.errors),
        "acc": f"{summary.accuracy * 100:5.1f}%",
    }


def format_result_line(r: ProblemResult) -> str:
    if r.error:
        badge = "[red]ERR[/]"
    elif r.correct is True:
        badge = "[green]PASS[/]"
    elif r.correct is False:
        badge = "[red]FAIL[/]"
    else:
        badge = "[yellow]?   [/]"
    tokens = f"{r.tokens_out or 0:>4}t"
    exp = "T" if r.expected else "F"
    return (
        f"{badge} [dim]{r.model:<22}[/] [cyan]{r.problem_id}[/] "
        f"exp={exp} [dim]{tokens} {r.latency_s:5.1f}s[/] "
        + (f"[dim]{r.reason}[/]" if not r.error else f"[red]{r.error}[/]")
    )


def render_summary_table(summaries: dict[str, ModelSummary]) -> Table:
    table = Table(
        title="Evaluation Results",
        title_style="bold",
        header_style="bold cyan",
        show_lines=False,
    )
    table.add_column("Model", style="bold")
    table.add_column("Acc", justify="right")
    table.add_column("Correct", justify="right")
    table.add_column("T-rec", justify="right")
    table.add_column("F-rec", justify="right")
    table.add_column("Errors", justify="right", style="red")
    table.add_column("Tokens/out", justify="right", style="dim")
    table.add_column("Median", justify="right", style="dim")
    table.add_column("p95", justify="right", style="dim")

    for s in summaries.values():
        acc_style = "bold green" if s.accuracy >= 0.6 else ("yellow" if s.accuracy >= 0.5 else "red")
        table.add_row(
            s.model,
            f"[{acc_style}]{s.accuracy * 100:5.1f}%[/]",
            f"{s.correct}/{s.total}",
            f"{s.true_recall * 100:5.1f}%",
            f"{s.false_recall * 100:5.1f}%",
            str(s.errors),
            f"{s.avg_tokens_out:6.0f}",
            f"{s.median_latency:5.1f}s",
            f"{s.p95_latency:5.1f}s",
        )
    return table


def render_baseline_table(
    summaries: dict[str, ModelSummary],
    baseline: Baseline,
    tracker: BaselineTracker,
) -> Table:
    table = Table(
        title=f"Δ vs baseline ({baseline.path.name})",
        title_style="bold",
        header_style="bold cyan",
    )
    table.add_column("Model", style="bold")
    table.add_column("Base", justify="right")
    table.add_column("Now", justify="right")
    table.add_column("Δ", justify="right")
    table.add_column("Gained", justify="right", style="green")
    table.add_column("Lost", justify="right", style="red")
    table.add_column("New (no baseline)", justify="right", style="dim")

    for alias, s in summaries.items():
        base = baseline.summary(alias)
        delta = tracker.deltas.get(alias)
        base_acc = base.accuracy if base else 0.0
        diff = s.accuracy - base_acc
        diff_style = "bold green" if diff > 0 else ("red" if diff < 0 else "dim")
        sign = "+" if diff >= 0 else ""
        table.add_row(
            alias,
            f"{base_acc * 100:5.1f}%" if base else "—",
            f"{s.accuracy * 100:5.1f}%",
            f"[{diff_style}]{sign}{diff * 100:5.1f}pp[/]" if base else "—",
            str(len(delta.newly_passing)) if delta else "—",
            str(len(delta.newly_failing)) if delta else "—",
            str(delta.not_in_baseline) if delta else "—",
        )
    return table


def render_regressions(tracker: BaselineTracker, per_model_limit: int = 15) -> str:
    parts: list[str] = []
    for alias, d in tracker.deltas.items():
        if not d.newly_failing:
            continue
        shown = d.newly_failing[:per_model_limit]
        more = len(d.newly_failing) - len(shown)
        parts.append(
            f"[bold]{alias}[/] [red]lost {len(d.newly_failing)}[/]: "
            + ", ".join(f"[cyan]{p}[/]" for p in shown)
            + (f" [dim](+{more} more)[/]" if more else "")
        )
    return "\n".join(parts)

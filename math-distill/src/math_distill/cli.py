from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from rich.console import Console

from .baseline import BaselineTracker, load_baseline
from .config import load_config
from .inspect import inspect_file
from .runner import ModelSummary, ProblemResult, load_problems, run_eval, select_models
from .ui import (
    format_result_line,
    make_progress,
    render_baseline_table,
    render_regressions,
    render_summary_table,
    update_task_fields,
)


def _result_dict(r: ProblemResult) -> dict:
    return {
        "model": r.model,
        "problem_id": r.problem_id,
        "equation1": r.equation1,
        "equation2": r.equation2,
        "expected": r.expected,
        "correct": r.correct,
        "reason": r.reason,
        "finish_reason": r.finish_reason,
        "tokens_in": r.tokens_in,
        "tokens_out": r.tokens_out,
        "actual_provider": r.actual_provider,
        "latency_s": round(r.latency_s, 3),
        "error": r.error,
        "response_text": r.response_text,
    }


async def _cmd_run_pretty(cfg, console: Console, args) -> int:
    problems = load_problems(cfg.problems.path, cfg.problems.limit)
    models = select_models(cfg)
    total_per_model = len(problems)

    save_fh = args.save.open("w", encoding="utf-8") if args.save else None
    tracker: BaselineTracker | None = None
    if args.baseline is not None:
        baseline = load_baseline(args.baseline)
        tracker = BaselineTracker(baseline)

    with make_progress(console) as progress:
        summaries_view: dict[str, ModelSummary] = {a: ModelSummary(model=a) for a in models}
        task_ids = {
            alias: progress.add_task(
                alias, total=total_per_model,
                **update_task_fields(summaries_view[alias]),
            )
            for alias in models
        }

        def on_result(r: ProblemResult) -> None:
            s = summaries_view[r.model]
            s.total += 1
            if r.error:
                s.errors += 1
            if r.correct is not None:
                s.parsed += 1
            if r.correct is True:
                s.correct += 1
            if r.tokens_out is not None:
                s.tokens_out.append(r.tokens_out)
            s.latencies.append(r.latency_s)
            progress.update(task_ids[r.model], advance=1, **update_task_fields(s))
            if tracker is not None:
                tracker.record(r.model, r.problem_id, r.correct)
            if args.verbose:
                progress.console.print(format_result_line(r))
            if save_fh:
                save_fh.write(json.dumps(_result_dict(r), ensure_ascii=False) + "\n")
                save_fh.flush()

        summaries = await run_eval(cfg, on_result=on_result)

    if save_fh:
        save_fh.close()

    console.print()
    console.print(render_summary_table(summaries))
    if tracker is not None:
        console.print()
        console.print(render_baseline_table(summaries, tracker.baseline, tracker))
        regressions = render_regressions(tracker)
        if regressions:
            console.print()
            console.print("[bold]Regressions[/] [dim](problems baseline got right but we now get wrong)[/]")
            console.print(regressions)
    total_correct = sum(s.correct for s in summaries.values())
    total = sum(s.total for s in summaries.values())
    console.print(
        f"\n[bold]{total_correct}/{total}[/] correct overall "
        f"([bold]{(total_correct / total * 100) if total else 0:5.1f}%[/])"
    )
    if args.save:
        console.print(f"[dim]saved: {args.save}[/]")
    return 0


async def _cmd_run_jsonl(cfg, args) -> int:
    def on_result(r: ProblemResult) -> None:
        print(json.dumps(_result_dict(r), ensure_ascii=False), flush=True)

    summaries = await run_eval(cfg, on_result=on_result)
    print(json.dumps({
        "summary": {
            alias: {
                "total": s.total,
                "correct": s.correct,
                "parsed": s.parsed,
                "errors": s.errors,
                "accuracy": s.accuracy,
            }
            for alias, s in summaries.items()
        }
    }, ensure_ascii=False))
    return 0


def _cmd_run(args) -> int:
    cfg = load_config(args.config)
    if args.limit is not None:
        cfg.problems.limit = args.limit
    if args.models:
        cfg.provider.models = args.models
    if args.concurrency is not None:
        cfg.run.concurrency = args.concurrency
    if args.prompt is not None:
        cfg.prompt.template = args.prompt.resolve()
    if args.problems is not None:
        cfg.problems.path = args.problems.resolve()

    console = Console()
    console.print(
        f"[bold]math-distill[/] "
        f"[dim]prompt=[/]{cfg.prompt.template.name} "
        f"[dim]problems=[/]{cfg.problems.path.name} "
        f"[dim]limit=[/]{cfg.problems.limit or 'all'} "
        f"[dim]models=[/]{','.join(cfg.provider.models) or 'all'} "
        f"[dim]concurrency=[/]{cfg.run.concurrency}"
    )
    try:
        if args.jsonl:
            return asyncio.run(_cmd_run_jsonl(cfg, args))
        return asyncio.run(_cmd_run_pretty(cfg, console, args))
    except KeyboardInterrupt:
        console.print("[red]interrupted[/]")
        return 130


def _cmd_inspect(args) -> int:
    console = Console()
    return inspect_file(
        console,
        path=args.run_file,
        filter_mode=args.filter,
        model=args.model,
        problem_id=args.problem,
        limit=args.limit,
    )


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="math-distill",
        description="Prompt iteration + evaluation harness for Equational Theories Stage 1.",
    )
    sub = p.add_subparsers(dest="cmd")

    run = sub.add_parser("run", help="Run evaluation (default)")
    run.add_argument("--config", "-c", type=Path, default=Path("configs/default.toml"))
    run.add_argument("--limit", "-n", type=int, default=None)
    run.add_argument("--models", "-m", nargs="*")
    run.add_argument("--concurrency", "-j", type=int, default=None)
    run.add_argument("--prompt", "-p", type=Path, default=None)
    run.add_argument("--problems", type=Path, default=None,
                     help="Override problems JSONL path from config")
    run.add_argument("--jsonl", action="store_true",
                     help="Emit per-result JSON lines to stdout instead of a pretty UI")
    run.add_argument("--save", type=Path, default=None,
                     help="Also write per-result JSON lines to this file")
    run.add_argument("--baseline", "-b", type=Path, default=None,
                     help="Path to a prior --save JSONL; show delta vs this run")
    run.add_argument("--verbose", "-v", action="store_true")
    run.set_defaults(func=_cmd_run)

    insp = sub.add_parser("inspect", help="Pretty-print results from a saved run")
    insp.add_argument("run_file", type=Path,
                      help="Path to the JSONL file written by `run --save`")
    insp.add_argument("--filter", "-f", choices=["failures", "errors", "passes", "all"],
                      default="failures",
                      help="Which results to show (default: failures)")
    insp.add_argument("--model", "-m", default=None,
                      help="Filter by model alias")
    insp.add_argument("--problem", "-p", default=None,
                      help="Show just one problem id")
    insp.add_argument("--limit", "-n", type=int, default=None,
                      help="Max results to show")
    insp.set_defaults(func=_cmd_inspect)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    argv_list = list(argv) if argv is not None else sys.argv[1:]
    # Default to `run` when no subcommand is given (preserves old invocation).
    if not argv_list or argv_list[0] not in {"run", "inspect", "-h", "--help"}:
        argv_list = ["run", *argv_list]
    args = parser.parse_args(argv_list)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

from rich.console import Console

from .baseline import BaselineTracker, load_baseline
from .compare import compare_files
from .config import load_config
from .inspect import inspect_file
from .leaderboard import render_leaderboard
from .runner import (
    ModelSummary,
    ProblemResult,
    load_problems,
    run_eval,
    select_models,
    summarize_results,
)
from .ui import (
    format_result_line,
    make_progress,
    render_baseline_table,
    render_regressions,
    render_summary_table,
    update_task_fields,
)


def _prompt_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _result_dict(r: ProblemResult, prompt_sha: str | None) -> dict:
    d = {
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
    if prompt_sha is not None:
        d["prompt_sha"] = prompt_sha
    return d


def _auto_save_path(cfg, runs_dir: Path) -> Path:
    """Default save path: runs/{problems_stem}_{prompt_stem}.jsonl, with collision suffix."""
    stem = f"{cfg.problems.path.stem}_{cfg.prompt.template.stem}"
    runs_dir.mkdir(exist_ok=True)
    candidate = runs_dir / f"{stem}.jsonl"
    n = 2
    while candidate.exists():
        candidate = runs_dir / f"{stem}_{n}.jsonl"
        n += 1
    return candidate


def _snapshot_prompt(save_path: Path, prompt_text: str) -> None:
    save_path.with_suffix(".prompt.txt").write_text(prompt_text, encoding="utf-8")


def _write_meta(save_path: Path, meta: dict) -> None:
    save_path.with_suffix(".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8",
    )


async def _cmd_run_pretty(cfg, console: Console, args, save_path: Path | None) -> int:
    problems = load_problems(cfg.problems.path, cfg.problems.limit, cfg.problems.ids)
    models = select_models(cfg)
    total_per_model = len(problems)
    prompt_text = cfg.prompt.template.read_text(encoding="utf-8")
    prompt_sha = _prompt_sha(prompt_text)

    save_fh = save_path.open("w", encoding="utf-8") if save_path else None
    if save_path:
        _snapshot_prompt(save_path, prompt_text)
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
            s.add(bool(r.expected), r.correct)
            if r.error:
                s.errors += 1
            if r.tokens_out is not None:
                s.tokens_out.append(r.tokens_out)
            s.latencies.append(r.latency_s)
            progress.update(task_ids[r.model], advance=1, **update_task_fields(s))
            if tracker is not None:
                tracker.record(r.model, r.problem_id, r.correct)
            if args.verbose:
                progress.console.print(format_result_line(r))
            if save_fh:
                save_fh.write(json.dumps(_result_dict(r, prompt_sha), ensure_ascii=False) + "\n")
                save_fh.flush()

        summaries, aborted = await run_eval(
            cfg, on_result=on_result, max_errors=args.max_errors,
            cutoff=args.cutoff, cutoff_margin=args.cutoff_margin,
        )

    if save_fh:
        save_fh.close()

    if save_path and aborted:
        n_completed = sum(s.total for s in summaries.values()) // max(len(summaries), 1)
        _write_meta(save_path, {
            "aborted_reason": aborted,
            "n_completed": n_completed,
            "n_total": len(load_problems(cfg.problems.path, cfg.problems.limit, cfg.problems.ids)),
            "prompt_sha": prompt_sha,
        })

    if aborted:
        console.print(f"\n[red bold]aborted:[/] {aborted}")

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
        f"([bold]{(total_correct / total * 100) if total else 0:5.1f}%[/])  "
        f"[dim]prompt={cfg.prompt.template.name} sha={prompt_sha}[/]"
    )
    if save_path:
        console.print(f"[dim]saved: {save_path}[/]")
    return 0 if not aborted else 2


async def _cmd_run_jsonl(cfg, args, save_path: Path | None) -> int:
    prompt_text = cfg.prompt.template.read_text(encoding="utf-8")
    prompt_sha = _prompt_sha(prompt_text)
    save_fh = save_path.open("w", encoding="utf-8") if save_path else None
    if save_path:
        _snapshot_prompt(save_path, prompt_text)

    def on_result(r: ProblemResult) -> None:
        d = _result_dict(r, prompt_sha)
        line = json.dumps(d, ensure_ascii=False)
        print(line, flush=True)
        if save_fh:
            save_fh.write(line + "\n")
            save_fh.flush()

    summaries, aborted = await run_eval(
        cfg, on_result=on_result, max_errors=args.max_errors,
        cutoff=args.cutoff, cutoff_margin=args.cutoff_margin,
    )
    if save_fh:
        save_fh.close()
    if save_path and aborted:
        n_completed = sum(s.total for s in summaries.values()) // max(len(summaries), 1)
        _write_meta(save_path, {
            "aborted_reason": aborted,
            "n_completed": n_completed,
            "n_total": len(load_problems(cfg.problems.path, cfg.problems.limit, cfg.problems.ids)),
            "prompt_sha": prompt_sha,
        })
    print(json.dumps({
        "summary": {
            alias: {
                "total": s.total,
                "correct": s.correct,
                "parsed": s.parsed,
                "errors": s.errors,
                "accuracy": s.accuracy,
                "true_recall": s.true_recall,
                "false_recall": s.false_recall,
            }
            for alias, s in summaries.items()
        },
        "aborted": aborted,
        "prompt_sha": prompt_sha,
    }, ensure_ascii=False))
    return 0 if not aborted else 2


def _cmd_run(args) -> int:
    cfg = load_config(args.config)
    if args.limit is not None:
        cfg.problems.limit = args.limit
    if args.id:
        cfg.problems.ids = args.id
    if args.models:
        cfg.provider.models = args.models
    if args.concurrency is not None:
        cfg.run.concurrency = args.concurrency
    if args.prompt is not None:
        cfg.prompt.template = args.prompt.resolve()
    if args.problems is not None:
        cfg.problems.path = args.problems.resolve()

    if args.no_save:
        save_path: Path | None = None
    elif args.save:
        save_path = args.save
    else:
        save_path = _auto_save_path(cfg, Path("runs"))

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
            return asyncio.run(_cmd_run_jsonl(cfg, args, save_path))
        return asyncio.run(_cmd_run_pretty(cfg, console, args, save_path))
    except KeyboardInterrupt:
        console.print("[red]interrupted[/]")
        if save_path and save_path.exists():
            try:
                prompt_text = cfg.prompt.template.read_text(encoding="utf-8")
                n_completed = sum(1 for line in save_path.open() if line.strip())
                _write_meta(save_path, {
                    "aborted_reason": "interrupted by user (KeyboardInterrupt)",
                    "n_completed": n_completed,
                    "n_total": len(load_problems(cfg.problems.path, cfg.problems.limit, cfg.problems.ids)),
                    "prompt_sha": _prompt_sha(prompt_text),
                })
            except Exception:
                pass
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
        grep=args.grep,
        ids_only=args.ids_only,
    )


def _cmd_score(args) -> int:
    console = Console()
    if not args.run_file.exists():
        console.print(f"[red]no such file: {args.run_file}[/]")
        return 2
    records = []
    sha_seen = set()
    with args.run_file.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            records.append(d)
            if d.get("prompt_sha"):
                sha_seen.add(d["prompt_sha"])
    summaries = summarize_results(records)
    console.print(
        f"[bold]score[/] [dim]{args.run_file}[/]  "
        f"[dim]n={len(records)}  prompt_sha={','.join(sha_seen) or '?'}[/]"
    )
    console.print()
    console.print(render_summary_table(summaries))
    return 0


def _cmd_compare(args) -> int:
    console = Console()
    return compare_files(console, args.a, args.b, detail=args.detail, limit=args.limit)


def _cmd_leaderboard(args) -> int:
    console = Console()
    return render_leaderboard(
        console,
        runs_dir=args.runs_dir,
        prompts_dir=args.prompts_dir,
        problem_filter=args.problems,
        prompt_filter=args.prompt,
        top=args.top,
        show_partial=args.partial,
    )


def _cmd_mix(args) -> int:
    import random

    console = Console()
    records: list[dict] = []
    seen_ids: set[str] = set()
    per_source_kept: dict[str, int] = {}
    for src in args.sources:
        kept = 0
        for line in src.open(encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            rid = rec.get("id")
            if rid and rid in seen_ids:
                continue
            if rid:
                seen_ids.add(rid)
            records.append(rec)
            kept += 1
        per_source_kept[str(src)] = kept

    rng = random.Random(args.seed)
    rng.shuffle(records)

    if args.limit:
        records = records[:args.limit]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    console.print(f"[bold]mix:[/] wrote {len(records)} problems to [cyan]{args.out}[/] (seed={args.seed})")
    for src, kept in per_source_kept.items():
        console.print(f"  [dim]{src}: +{kept} new unique[/]")
    return 0


def _cmd_cleanup(args) -> int:
    import fnmatch
    import time
    from collections import defaultdict
    from .leaderboard import RUNNING_MTIME_WINDOW_SECS

    console = Console()
    runs_dir: Path = args.runs_dir
    if not runs_dir.exists():
        console.print(f"[red]no runs dir: {runs_dir}[/]")
        return 2

    by_set: dict[str, list[tuple[Path, int]]] = defaultdict(list)
    for path in sorted(runs_dir.glob("*.jsonl")):
        n = sum(1 for line in path.open() if line.strip())
        if n == 0:
            continue
        stem_no_suffix = re.sub(r"_(\d+)$", "", path.stem)
        problems_key = stem_no_suffix.rsplit("_", 1)[0] if "_" in stem_no_suffix else stem_no_suffix
        by_set[problems_key].append((path, n))

    now = time.time()
    to_delete: list[Path] = []
    skipped_running: list[Path] = []
    for key, entries in by_set.items():
        if args.problems and not fnmatch.fnmatch(key, args.problems):
            continue
        max_n = max(n for _, n in entries)
        for path, n in entries:
            if n >= max_n:
                continue
            if now - path.stat().st_mtime < RUNNING_MTIME_WINDOW_SECS:
                skipped_running.append(path)
                continue
            to_delete.append(path)

    if skipped_running:
        console.print(
            f"[dim]skipped {len(skipped_running)} still-running run(s) "
            f"(mtime < {RUNNING_MTIME_WINDOW_SECS}s ago)[/]"
        )
        for path in skipped_running:
            console.print(f"  [dim]{path.name}[/]")
        console.print()

    if not to_delete:
        console.print("[dim]nothing to clean up[/]")
        return 0

    total_bytes = 0
    for jsonl_path in sorted(to_delete):
        siblings = [
            jsonl_path,
            jsonl_path.with_suffix(".prompt.txt"),
            jsonl_path.with_suffix(".meta.json"),
        ]
        for p in siblings:
            if p.exists():
                total_bytes += p.stat().st_size

    verb = "would delete" if args.dry_run else "deleting"
    console.print(
        f"[bold]{verb}[/] {len(to_delete)} partial run(s) "
        f"([dim]~{total_bytes / 1024:.0f} KB incl. .prompt.txt + .meta.json[/])"
    )
    for jsonl_path in sorted(to_delete):
        console.print(f"  [dim]{jsonl_path.name}[/]")
        if not args.dry_run:
            for p in [jsonl_path, jsonl_path.with_suffix(".prompt.txt"), jsonl_path.with_suffix(".meta.json")]:
                if p.exists():
                    p.unlink()
    if args.dry_run:
        console.print("\n[dim]re-run with --execute to actually delete[/]")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="math-distill",
        description="Prompt iteration + evaluation harness for Equational Theories Stage 1.",
    )
    sub = p.add_subparsers(dest="cmd")

    run = sub.add_parser("run", help="Run evaluation")
    run.add_argument("--config", "-c", type=Path, default=Path("configs/default.toml"))
    run.add_argument("--limit", "-n", type=int, default=None)
    run.add_argument("--id", nargs="+", default=None,
                     help="Run only these specific problem IDs (e.g. --id hard3_0042 hard3_0107)")
    run.add_argument("--models", "-m", nargs="*")
    run.add_argument("--concurrency", "-j", type=int, default=None)
    run.add_argument("--prompt", "-p", type=Path, default=None)
    run.add_argument("--problems", type=Path, default=None,
                     help="Override problems JSONL path from config")
    run.add_argument("--jsonl", action="store_true",
                     help="Emit per-result JSON lines to stdout instead of a pretty UI")
    run.add_argument("--save", type=Path, default=None,
                     help="Explicit save path (default: auto-named runs/{problems}_{prompt}.jsonl)")
    run.add_argument("--no-save", action="store_true",
                     help="Don't save per-result JSONL at all")
    run.add_argument("--baseline", "-b", type=Path, default=None,
                     help="Path to a prior --save JSONL; show delta vs this run")
    run.add_argument("--max-errors", type=int, default=0,
                     help="Abort run if non-transient error count crosses this (default: 0 = disabled). "
                          "Prefer --cutoff for aborting losing runs; this flag only helps for "
                          "catastrophic provider-side failures that aren't caught by per-call retries.")
    run.add_argument("--cutoff", type=int, default=None,
                     help="Abort when the run can no longer reach N correct answers even if every "
                          "remaining problem is right (e.g. pass the baseline's correct count to "
                          "kill losing runs early)")
    run.add_argument("--cutoff-margin", type=int, default=5,
                     help="Slack on --cutoff: abort only when best-case drops below (cutoff - margin). "
                          "Default 5 lets near-miss runs still finish.")
    run.add_argument("--verbose", "-v", action="store_true")
    run.set_defaults(func=_cmd_run)

    insp = sub.add_parser("inspect", help="Pretty-print results from a saved run")
    insp.add_argument("run_file", type=Path)
    insp.add_argument("--filter", "-f", choices=["failures", "errors", "passes", "all"],
                      default="failures")
    insp.add_argument("--model", "-m", default=None)
    insp.add_argument("--problem", "-p", default=None)
    insp.add_argument("--limit", "-n", type=int, default=None)
    insp.add_argument("--grep", "-g", default=None,
                      help="Only show results whose reason or response_text matches this regex")
    insp.add_argument("--ids-only", action="store_true",
                      help="Print only problem IDs, one per line (pipe into 'run --id')")
    insp.set_defaults(func=_cmd_inspect)

    score = sub.add_parser("score", help="Compute summary stats from a saved JSONL (no re-run)")
    score.add_argument("run_file", type=Path)
    score.set_defaults(func=_cmd_score)

    cmp = sub.add_parser("compare", help="Compare two saved runs (gained/lost/shared-wrong)")
    cmp.add_argument("a", type=Path)
    cmp.add_argument("b", type=Path)
    cmp.add_argument("--detail", "-d", action="store_true",
                     help="Show problem details for differences")
    cmp.add_argument("--limit", "-n", type=int, default=15,
                     help="Max problems per category in detail view")
    cmp.set_defaults(func=_cmd_compare)

    lb = sub.add_parser("leaderboard", help="Show ranked scores across all saved runs")
    lb.add_argument("--runs-dir", type=Path, default=Path("runs"))
    lb.add_argument("--prompts-dir", type=Path, default=Path("prompts"))
    lb.add_argument("--problems", default=None,
                    help="Filter to problem-set glob (e.g. 'hard3*')")
    lb.add_argument("--prompt", default=None,
                    help="Filter to prompt glob (e.g. 'fs*')")
    lb.add_argument("--top", type=int, default=None,
                    help="Show only top N per problem set")
    lb.add_argument("--partial", action="store_true",
                    help="Also show runs that didn't cover all problems (hidden by default)")
    lb.set_defaults(func=_cmd_leaderboard)

    cu = sub.add_parser("cleanup", help="Delete partial runs (n < max(n) per problem-set) and their siblings")
    cu.add_argument("--runs-dir", type=Path, default=Path("runs"))
    cu.add_argument("--problems", default=None, help="Filter to problem-set glob (e.g. 'hard3*')")
    cu.add_argument("--execute", dest="dry_run", action="store_false",
                    help="Actually delete (default is dry-run)")
    cu.set_defaults(func=_cmd_cleanup, dry_run=True)

    mx = sub.add_parser("mix",
        help="Concat + dedup-by-id + deterministic-shuffle + trim problem JSONLs into a new mix file")
    mx.add_argument("--sources", nargs="+", type=Path, required=True,
                    help="Input problem JSONLs to merge (e.g. data/hard1.jsonl data/hard2.jsonl data/hard3.jsonl)")
    mx.add_argument("--out", type=Path, required=True,
                    help="Output JSONL path (e.g. data/mix_hard_200.jsonl)")
    mx.add_argument("--seed", type=int, default=42,
                    help="Shuffle seed (keep fixed across candidates for comparable scores). Default 42.")
    mx.add_argument("--limit", type=int, default=None,
                    help="Keep only the first N problems after shuffling. Default: keep all.")
    mx.set_defaults(func=_cmd_mix)

    return p


_KNOWN_CMDS = {"run", "inspect", "score", "compare", "leaderboard", "cleanup", "mix", "-h", "--help"}


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    argv_list = list(argv) if argv is not None else sys.argv[1:]
    if not argv_list or argv_list[0] not in _KNOWN_CMDS:
        argv_list = ["run", *argv_list]
    args = parser.parse_args(argv_list)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

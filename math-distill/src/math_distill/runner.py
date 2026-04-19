from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
from judge import judge_response
from llm import LlmError, call_llm
from models import ModelConfig, load_models, resolve
from prompt import render_prompt

from .config import Config


async def _rewrite_non_openrouter_request(request: httpx.Request) -> None:
    """Rewrite Chat Completions bodies for non-OpenRouter endpoints.

    Upstream llm.py targets OpenRouter and emits ``provider: {...}`` and
    ``reasoning: {effort: X}``. Direct providers (e.g. Groq) reject both.
    We strip ``provider`` and rewrite ``reasoning`` to top-level
    ``reasoning_effort`` to match the OpenAI-compatible convention.
    """
    if "openrouter.ai" in request.url.host:
        return
    content = bytes(request.content)
    if not content:
        return
    try:
        data = json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return
    changed = False
    if data.pop("provider", None) is not None:
        changed = True
    reasoning = data.pop("reasoning", None)
    if isinstance(reasoning, dict):
        effort = reasoning.get("effort")
        if effort and effort != "none":
            data["reasoning_effort"] = effort
        changed = True
    if not changed:
        return
    new_body = json.dumps(data).encode("utf-8")
    request.stream = httpx.ByteStream(new_body)
    request._content = new_body  # noqa: SLF001 — keep in sync with stream
    request.headers["content-length"] = str(len(new_body))


@dataclass
class ProblemResult:
    model: str
    problem_id: str
    equation1: str
    equation2: str
    expected: bool
    correct: bool | None
    reason: str
    finish_reason: str | None
    tokens_in: int | None
    tokens_out: int | None
    actual_provider: str | None
    latency_s: float
    response_text: str | None = None
    error: str | None = None


@dataclass
class ModelSummary:
    model: str
    total: int = 0
    parsed: int = 0
    correct: int = 0
    errors: int = 0
    expected_true: int = 0
    correct_true: int = 0       # tp
    expected_false: int = 0
    correct_false: int = 0      # tn
    latencies: list[float] = field(default_factory=list)
    tokens_out: list[int] = field(default_factory=list)

    def add(self, expected: bool, correct: bool | None) -> None:
        self.total += 1
        if expected:
            self.expected_true += 1
        else:
            self.expected_false += 1
        if correct is True:
            self.correct += 1
            if expected:
                self.correct_true += 1
            else:
                self.correct_false += 1
        if correct is not None:
            self.parsed += 1

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    @property
    def parse_rate(self) -> float:
        return self.parsed / self.total if self.total else 0.0

    @property
    def true_recall(self) -> float:
        return self.correct_true / self.expected_true if self.expected_true else 0.0

    @property
    def false_recall(self) -> float:
        return self.correct_false / self.expected_false if self.expected_false else 0.0

    @property
    def predicted_true(self) -> int:
        # We said TRUE iff (correct & expected) or (incorrect & !expected)
        wrong_on_false = (self.expected_false - self.correct_false - self._false_errors())
        return self.correct_true + wrong_on_false

    def _false_errors(self) -> int:
        # errors counted within expected_false; we don't track this granularly,
        # but errors are excluded from predicted_true via parsed/correct logic
        return 0  # over-approximated; fine for display

    @property
    def median_latency(self) -> float:
        if not self.latencies:
            return 0.0
        xs = sorted(self.latencies)
        return xs[len(xs) // 2]

    @property
    def p95_latency(self) -> float:
        if not self.latencies:
            return 0.0
        xs = sorted(self.latencies)
        return xs[min(len(xs) - 1, int(len(xs) * 0.95))]

    @property
    def avg_tokens_out(self) -> float:
        return sum(self.tokens_out) / len(self.tokens_out) if self.tokens_out else 0.0


def summarize_results(results: list[dict[str, Any]] | list[ProblemResult]) -> dict[str, ModelSummary]:
    """Build per-model summaries from either ProblemResult or saved JSONL dicts."""
    summaries: dict[str, ModelSummary] = {}
    for r in results:
        if isinstance(r, ProblemResult):
            d = {
                "model": r.model, "expected": r.expected, "correct": r.correct,
                "tokens_out": r.tokens_out, "latency_s": r.latency_s, "error": r.error,
            }
        else:
            d = r
        s = summaries.setdefault(d["model"], ModelSummary(model=d["model"]))
        s.add(bool(d["expected"]), d.get("correct"))
        if d.get("error"):
            s.errors += 1
        if d.get("tokens_out") is not None:
            s.tokens_out.append(d["tokens_out"])
        if d.get("latency_s") is not None:
            s.latencies.append(d["latency_s"])
    return summaries


def load_problems(
    path: Path,
    limit: int | None,
    ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    problems: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                problems.append(json.loads(line))
    if ids:
        wanted = set(ids)
        problems = [p for p in problems if p.get("id") in wanted]
    return problems[:limit] if limit else problems


def select_models(cfg: Config) -> dict[str, ModelConfig]:
    all_models = load_models(cfg.provider.models_file)
    if not cfg.provider.models:
        return all_models
    unknown = [m for m in cfg.provider.models if m not in all_models]
    if unknown:
        raise RuntimeError(
            f"Unknown model alias(es): {', '.join(unknown)}. "
            f"Available: {', '.join(all_models)}"
        )
    return {m: all_models[m] for m in cfg.provider.models}


async def _run_one(
    client: httpx.AsyncClient,
    alias: str,
    model_id: str,
    provider_name: str,
    provider_config: Any,
    kwargs: Any,
    problem: dict[str, Any],
    template: str,
    call_timeout: float | None,
) -> ProblemResult:
    prompt_text = render_prompt(template, problem["equation1"], problem["equation2"])
    started = time.perf_counter()
    try:
        coro = call_llm(
            client,
            provider_name=provider_name,
            provider_config=provider_config,
            model_id=model_id,
            prompt=prompt_text,
            kwargs=kwargs,
        )
        if call_timeout:
            response = await asyncio.wait_for(coro, timeout=call_timeout)
        else:
            response = await coro
        latency = time.perf_counter() - started
        correct, reason = judge_response(response.text, expected_answer=problem["answer"])
        return ProblemResult(
            model=alias,
            problem_id=problem["id"],
            equation1=problem["equation1"],
            equation2=problem["equation2"],
            expected=problem["answer"],
            correct=correct,
            reason=reason,
            finish_reason=response.finish_reason,
            tokens_in=response.tokens_in,
            tokens_out=response.tokens_out,
            actual_provider=response.actual_provider,
            latency_s=latency,
            response_text=response.text,
        )
    except asyncio.TimeoutError:
        return ProblemResult(
            model=alias, problem_id=problem["id"],
            equation1=problem["equation1"], equation2=problem["equation2"],
            expected=problem["answer"],
            correct=None, reason="timeout", finish_reason=None,
            tokens_in=None, tokens_out=None, actual_provider=None,
            latency_s=time.perf_counter() - started, error="TimeoutError",
        )
    except LlmError as exc:
        return ProblemResult(
            model=alias, problem_id=problem["id"],
            equation1=problem["equation1"], equation2=problem["equation2"],
            expected=problem["answer"],
            correct=None, reason=str(exc), finish_reason=None,
            tokens_in=None, tokens_out=None, actual_provider=None,
            latency_s=time.perf_counter() - started, error=type(exc).__name__,
        )


_TRANSIENT_ERROR_NAMES = {"TimeoutError", "_Transient", "ApiError"}


async def run_eval(
    cfg: Config,
    on_result: Callable[[ProblemResult], Awaitable[None] | None] | None = None,
    max_errors: int | None = None,
    cutoff: int | None = None,
    cutoff_margin: int = 0,
) -> tuple[dict[str, ModelSummary], str | None]:
    template = cfg.prompt.template.read_text(encoding="utf-8")
    problems = load_problems(cfg.problems.path, cfg.problems.limit, cfg.problems.ids)
    models = select_models(cfg)

    summaries: dict[str, ModelSummary] = {a: ModelSummary(model=a) for a in models}
    sem = asyncio.Semaphore(cfg.run.concurrency)
    persistent_errors = 0
    aborted_reason: str | None = None

    async with httpx.AsyncClient(
        timeout=cfg.run.call_timeout_secs or 300,
        event_hooks={"request": [_rewrite_non_openrouter_request]},
    ) as client:
        tasks: list[asyncio.Task[ProblemResult]] = []

        for alias, entry in models.items():
            override = cfg.provider.overrides.get(alias)
            api_key = cfg.api_key_for(alias)
            provider_name, provider_config, kwargs = resolve(entry, api_keys=[api_key])

            base_url = (override.base_url if override and override.base_url else cfg.provider.base_url)
            if base_url:
                provider_config.base_url = base_url

            if override and override.preferred_providers is not None:
                provider_config.preferred_providers = list(override.preferred_providers)
            elif cfg.provider.preferred_providers:
                provider_config.preferred_providers = list(cfg.provider.preferred_providers)

            if override and override.base_url:
                provider_config.preferred_providers = []
                provider_config.quantizations = []

            allow_fb = (override.allow_fallbacks if override and override.allow_fallbacks is not None
                        else cfg.provider.allow_fallbacks)
            if allow_fb is not None:
                provider_config.allow_fallbacks = allow_fb

            model_id = (override.model_id if override and override.model_id else entry.model_id)

            if override and override.max_tokens is not None:
                kwargs.max_tokens = override.max_tokens

            for problem in problems:
                async def bound(
                    a=alias, mid=model_id, pn=provider_name,
                    pc=provider_config, kw=kwargs, pr=problem,
                ) -> ProblemResult:
                    async with sem:
                        return await _run_one(
                            client, a, mid, pn, pc, kw, pr,
                            template, cfg.run.call_timeout_secs,
                        )

                tasks.append(asyncio.create_task(bound()))

        for fut in asyncio.as_completed(tasks):
            result = await fut
            s = summaries[result.model]
            s.add(bool(result.expected), result.correct)
            if result.error:
                s.errors += 1
                if result.error not in _TRANSIENT_ERROR_NAMES:
                    persistent_errors += 1
            if result.tokens_out is not None:
                s.tokens_out.append(result.tokens_out)
            s.latencies.append(result.latency_s)
            if on_result is not None:
                out = on_result(result)
                if asyncio.iscoroutine(out):
                    await out
            if max_errors and persistent_errors >= max_errors and aborted_reason is None:
                aborted_reason = f"persistent error count reached --max-errors={max_errors}"
                for t in tasks:
                    if not t.done():
                        t.cancel()
                break
            if cutoff is not None and aborted_reason is None:
                total = len(problems)
                best_case = s.correct + (total - s.total)
                if best_case < cutoff - cutoff_margin:
                    aborted_reason = (
                        f"best-case {best_case}/{total} for {result.model} "
                        f"below --cutoff={cutoff} (margin={cutoff_margin})"
                    )
                    for t in tasks:
                        if not t.done():
                            t.cancel()
                    break

    return summaries, aborted_reason

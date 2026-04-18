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
    latencies: list[float] = field(default_factory=list)
    tokens_out: list[int] = field(default_factory=list)

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0

    @property
    def parse_rate(self) -> float:
        return self.parsed / self.total if self.total else 0.0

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


def load_problems(path: Path, limit: int | None) -> list[dict[str, Any]]:
    problems: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                problems.append(json.loads(line))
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


async def run_eval(
    cfg: Config,
    on_result: Callable[[ProblemResult], Awaitable[None] | None] | None = None,
) -> dict[str, ModelSummary]:
    template = cfg.prompt.template.read_text(encoding="utf-8")
    problems = load_problems(cfg.problems.path, cfg.problems.limit)
    models = select_models(cfg)

    summaries: dict[str, ModelSummary] = {a: ModelSummary(model=a) for a in models}
    sem = asyncio.Semaphore(cfg.run.concurrency)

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
            s.total += 1
            if result.error:
                s.errors += 1
            if result.correct is not None:
                s.parsed += 1
            if result.correct is True:
                s.correct += 1
            if result.tokens_out is not None:
                s.tokens_out.append(result.tokens_out)
            s.latencies.append(result.latency_s)
            if on_result is not None:
                out = on_result(result)
                if asyncio.iscoroutine(out):
                    await out

    return summaries

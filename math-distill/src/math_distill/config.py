from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ProblemsCfg:
    path: Path
    limit: int | None = None
    ids: list[str] | None = None


@dataclass
class PromptCfg:
    template: Path


@dataclass
class RunCfg:
    concurrency: int = 8
    call_timeout_secs: float | None = 240.0


@dataclass
class ModelOverride:
    """Per-model overrides applied on top of the global [provider] defaults."""
    api_key_env: str | None = None
    base_url: str | None = None
    preferred_providers: list[str] | None = None
    allow_fallbacks: bool | None = None
    model_id: str | None = None
    max_tokens: int | None = None


@dataclass
class ProviderCfg:
    api_key_env: str = "OPENROUTER_API_KEY"
    base_url: str | None = None
    preferred_providers: list[str] = field(default_factory=list)
    allow_fallbacks: bool | None = None
    models_file: Path = Path("upstream-judge/evaluation_models.json")
    models: list[str] = field(default_factory=list)
    overrides: dict[str, ModelOverride] = field(default_factory=dict)


@dataclass
class Config:
    problems: ProblemsCfg
    prompt: PromptCfg
    run: RunCfg
    provider: ProviderCfg

    def api_key_env_for(self, alias: str) -> str:
        override = self.provider.overrides.get(alias)
        if override and override.api_key_env:
            return override.api_key_env
        return self.provider.api_key_env

    def api_key_for(self, alias: str) -> str:
        env = self.api_key_env_for(alias)
        key = os.environ.get(env)
        if not key:
            raise RuntimeError(f"API key not set: ${env} is empty or unset")
        return key


def load_config(path: Path) -> Config:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    root = path.parent

    def rel(p: str | Path) -> Path:
        p = Path(p)
        return p if p.is_absolute() else (root / p).resolve()

    problems = ProblemsCfg(
        path=rel(data["problems"]["path"]),
        limit=data["problems"].get("limit"),
    )
    prompt = PromptCfg(template=rel(data["prompt"]["template"]))
    run_d = data.get("run", {})
    run = RunCfg(
        concurrency=run_d.get("concurrency", 8),
        call_timeout_secs=run_d.get("call_timeout_secs", 240.0),
    )
    p = data.get("provider", {})
    raw_overrides = p.get("overrides", {}) or {}
    overrides: dict[str, ModelOverride] = {}
    for alias, raw in raw_overrides.items():
        pp = raw.get("preferred_providers")
        overrides[alias] = ModelOverride(
            api_key_env=raw.get("api_key_env"),
            base_url=raw.get("base_url"),
            preferred_providers=list(pp) if pp is not None else None,
            allow_fallbacks=raw.get("allow_fallbacks"),
            model_id=raw.get("model_id"),
            max_tokens=raw.get("max_tokens"),
        )
    provider = ProviderCfg(
        api_key_env=p.get("api_key_env", "OPENROUTER_API_KEY"),
        base_url=p.get("base_url"),
        preferred_providers=list(p.get("preferred_providers", [])),
        allow_fallbacks=p.get("allow_fallbacks"),
        models_file=rel(p.get("models_file", "upstream-judge/evaluation_models.json")),
        models=list(p.get("models", [])),
        overrides=overrides,
    )
    return Config(problems=problems, prompt=prompt, run=run, provider=provider)

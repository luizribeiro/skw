from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class BaselineEntry:
    correct: bool | None
    accuracy_in_file: float  # just for summary-row display


@dataclass
class BaselineSummary:
    total: int = 0
    correct: int = 0

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0


@dataclass
class Baseline:
    """Per-(model, problem_id) lookup + per-model accuracy of a prior run."""
    path: Path
    by_key: dict[tuple[str, str], bool | None] = field(default_factory=dict)
    per_model: dict[str, BaselineSummary] = field(default_factory=dict)

    def lookup(self, model: str, problem_id: str) -> bool | None:
        return self.by_key.get((model, problem_id))

    def summary(self, model: str) -> BaselineSummary | None:
        return self.per_model.get(model)


def load_baseline(path: Path) -> Baseline:
    b = Baseline(path=path)
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            model = rec.get("model")
            pid = rec.get("problem_id")
            if not model or not pid:
                continue
            correct = rec.get("correct")
            b.by_key[(model, pid)] = correct
            s = b.per_model.setdefault(model, BaselineSummary())
            s.total += 1
            if correct is True:
                s.correct += 1
    return b


@dataclass
class ModelDelta:
    model: str
    newly_passing: list[str] = field(default_factory=list)   # was wrong, now right
    newly_failing: list[str] = field(default_factory=list)   # was right, now wrong
    unchanged_pass: int = 0
    unchanged_fail: int = 0
    not_in_baseline: int = 0


class BaselineTracker:
    """Accumulates per-model deltas as results stream in."""

    def __init__(self, baseline: Baseline) -> None:
        self.baseline = baseline
        self.deltas: dict[str, ModelDelta] = {}

    def record(self, model: str, problem_id: str, now_correct: bool | None) -> None:
        d = self.deltas.setdefault(model, ModelDelta(model=model))
        prior = self.baseline.lookup(model, problem_id)
        if prior is None and (model, problem_id) not in self.baseline.by_key:
            d.not_in_baseline += 1
            return
        now_ok = now_correct is True
        prev_ok = prior is True
        if prev_ok and now_ok:
            d.unchanged_pass += 1
        elif not prev_ok and not now_ok:
            d.unchanged_fail += 1
        elif not prev_ok and now_ok:
            d.newly_passing.append(problem_id)
        else:  # prev_ok and not now_ok
            d.newly_failing.append(problem_id)

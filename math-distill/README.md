# math-distill

Prompt iteration + evaluation harness for the [SAIR Mathematics Distillation Challenge — Equational Theories, Stage 1](https://competition.sair.foundation/competitions/mathematics-distillation-challenge-equational-theories-stage1/overview).

Stage 1 asks you to design a ≤10 KB cheatsheet that boosts the accuracy of small "weak" LLMs on universal-algebra true/false questions ("does equation X imply equation Y over all magmas?"). Your cheatsheet **is** the full prompt sent to the model; `{{equation1}}` and `{{equation2}}` placeholders are substituted per-problem. The model emits `VERDICT: TRUE` / `VERDICT: FALSE`, and scoring is per-problem accuracy.

This harness wraps the [official judge](https://github.com/SAIRcompetition/equational-theories-stage1-judge) (vendored under `upstream-judge/`) with:

- TOML-driven configuration (secrets by env-var name, never in-file).
- Async concurrent model calls across problems × models.
- Per-model provider overrides so you can route one model through a fast host (e.g. Cerebras) for iteration while keeping others on the pinned OpenRouter/DeepInfra path for score-parity.
- Rich CLI output — progress bar with live correct/wrong/errors/accuracy, final results table with accuracy / median+p95 latency / avg output tokens.
- A `--save` dump of every result (including the full model response) and an `inspect` subcommand to pretty-print failures for debugging.

## Quick start

Inside `devenv shell` (sets up Rust toolchain, Python, and `uv`):

```bash
cd math-distill
uv sync
export OPENROUTER_API_KEY=...        # required for the pinned (official) config
uv run math-distill run --limit 3 --verbose
```

For fast iteration against Cerebras:

```bash
export CEREBRAS_API_KEY=...
uv run math-distill run -c configs/fast.toml --limit 20 --verbose
```

## Layout

```
math-distill/
├── configs/
│   ├── default.toml        # pinned providers, 20-problem smoke set — score-parity with the leaderboard
│   ├── fast.toml           # Cerebras override for gpt-oss-120b, 20-problem smoke set
│   ├── hard3.toml          # Cerebras + full 400-problem hard3 split (real iteration target)
│   └── hard3_or.toml       # OpenRouter (pinned providers) + full hard3 — leaderboard-faithful eval
├── data/                   # public problem subsets from HF (1,869 total)
│   ├── normal.jsonl        # 1,000 easier problems
│   ├── hard.jsonl          # 200 hard problems
│   ├── hard1.jsonl         # 69 problems
│   ├── hard2.jsonl         # 200 problems
│   └── hard3.jsonl         # 400 problems
├── prompts/
│   ├── default.txt         # minimal upstream template — 56.0% on hard3 (400)
│   ├── iter6.txt           # 4.8 KB handcrafted — 56.0% on hard3 (was the round-1 winner on a misleading 20-problem subset)
│   ├── best.txt            # 9.8 KB few-shot + anti-fallacy exemplars + F9 rule — 70.5% on hard3 (current best, gen2 b_v3 winner)
│   ├── archive/            # prior candidates (pre-gen1 best 65.8%, gen1_a 68.0%, gen2/ variants)
│   └── gen3/               # per-track gen3 iterations live here (a_v1.txt, a_v2.txt, ...)
├── runs/                   # (gitignored) JSONL dumps written by `--save`
├── src/math_distill/
│   ├── cli.py              # argparse entry: `run`, `inspect`
│   ├── config.py           # TOML loader with env-var indirection for secrets
│   ├── runner.py           # async eval loop + per-model overrides + httpx body rewrite for non-OpenRouter hosts
│   ├── inspect.py          # pretty-print saved runs by filter/model/problem
│   └── ui.py               # rich progress bar + results table
├── pyproject.toml          # uv project; depends on upstream-judge as a path dep
└── upstream-judge/         # vendored https://github.com/SAIRcompetition/equational-theories-stage1-judge
```

## Workflow

1. **Pick or edit a cheatsheet** in `prompts/`. `default.txt` is the minimal upstream template, `iter6.txt` a moderate handcrafted version, `best.txt` the current top scorer (70.5% on hard3). Copy one of these to a new versioned file under a per-generation subdirectory (e.g. `prompts/gen3/a_v1.txt`) and iterate. Keep it ≤10 KB. Any `{{equation1}}` / `{{equation2}}` (with or without surrounding spaces) is substituted per-problem. Pass a non-default prompt via `--prompt prompts/...` or by editing `template = ...` in your config.
2. **Run on a fast host first.** `uv run math-distill run -c configs/fast.toml --limit 20 --save runs/v1.jsonl --verbose`. On Cerebras this takes ~1 s/problem vs ~30 s on DeepInfra. Scores on `fast.toml` are **not** leaderboard-equivalent; use them only for relative comparison between prompt variants.
3. **Inspect failures** — `uv run math-distill inspect runs/v1.jsonl` shows each failing problem with equations, expected verdict, and the full model response in a framed panel.
4. **Tight debug loop** — for a specific failure, re-run just that problem with a prompt variant: `uv run math-distill run --id hard3_0042 --prompt prompts/gen3/a_v2.txt --no-save`. On Cerebras this is sub-second feedback per problem — invaluable for dialing in a Cayley counterexample or a fallacy rule before paying for a full 400-problem run.
5. **Iterate** — tweak the cheatsheet, rerun on full hard3, compare results tables.
6. **Score-parity check** — once happy, run against the pinned providers for a true leaderboard-comparable number: `uv run math-distill run --limit 200 --save runs/pinned.jsonl`.
7. **Submit** — upload the winning cheatsheet to the competition platform.

## CLI reference

### `math-distill run`

Evaluate a prompt against selected models.

| Flag | Default | Purpose |
|---|---|---|
| `-c / --config PATH` | `configs/default.toml` | TOML config (see schema below) |
| `-p / --prompt PATH` | from config | Override the cheatsheet file |
| `--problems PATH` | from config | Override the problems JSONL (e.g. `data/normal.jsonl`) |
| `-n / --limit N` | from config | Cap problem count |
| `--id ID1 ID2 ...` | — | Run only these specific problem IDs (e.g. `--id hard3_0042 hard3_0107`). Useful for debug-loop iteration on a handful of specific failures. |
| `-m / --models A B ...` | from config | Subset of model aliases to run |
| `-j / --concurrency N` | from config (8) | Max in-flight calls |
| `--save PATH` | auto: `runs/{problems}_{prompt}.jsonl` | Explicit save path (collisions auto-suffix `_2`, `_3`, …). A sibling `.prompt.txt` snapshot of the exact cheatsheet used is written next to the JSONL. |
| `--no-save` | off | Skip saving entirely |
| `-b / --baseline PATH` | — | Compare against a prior `--save` JSONL; adds delta table + regression list |
| `--cutoff N` | — | Abort when best-case (everything remaining correct) still can't reach N correct. Primary mechanism for killing losing runs. Pair with `--cutoff-margin` to allow slack. |
| `--cutoff-margin N` | 5 | Problems of slack under `--cutoff` before aborting — keeps near-miss runs alive. |
| `--max-errors N` | 0 (disabled) | Safety net for catastrophic provider failures; only counts non-transient errors. `TimeoutError` and `ApiError` (incl. Cerebras 429) are classified transient. Leave off unless needed. |
| `--jsonl` | off | Stream JSONL to stdout instead of pretty UI |
| `-v / --verbose` | off | Print one line per result as they complete |

Saved JSONL records include `prompt_sha` (16-char SHA-256 prefix of the cheatsheet text), so the leaderboard can detect when a prompt file was modified after its run was saved. The full prompt text is also snapshotted to a `.prompt.txt` sibling file so the exact cheatsheet that produced a given run is always recoverable even if the source prompt was later edited or deleted.

Typical iteration loop:

```bash
# first run is auto-saved to runs/hard3_iter6.jsonl
uv run math-distill run -c configs/hard3.toml -p prompts/iter6.txt

# tweak prompts/iter6.txt, then re-run; baseline against the prior save
uv run math-distill run -c configs/hard3.toml -p prompts/iter6.txt -b runs/hard3_iter6.jsonl
# saves to runs/hard3_iter6_2.jsonl (collision suffix)
```

### `math-distill inspect`

Pretty-print results from a saved run.

```bash
uv run math-distill inspect runs/hard3_iter6.jsonl                          # failures (default)
uv run math-distill inspect runs/hard3_iter6.jsonl --filter all --limit 5
uv run math-distill inspect runs/hard3_iter6.jsonl --filter errors
uv run math-distill inspect runs/hard3_iter6.jsonl --problem hard3_0007
uv run math-distill inspect runs/hard3_iter6.jsonl --model gpt-oss-120b
uv run math-distill inspect runs/hard3_iter6.jsonl --grep "forces.*projection"
```

Shows model id, problem id, the two equations, expected verdict, latency/tokens/provider metadata, and the model's raw response in a framed panel. `--grep PATTERN` filters by case-insensitive regex over the verdict reason, response text, and equations. `--ids-only` emits only the problem IDs one per line — pipes directly into `run --id $(…)` for tight debug loops.

### `math-distill score`

Recompute the summary stats from a saved JSONL without re-running the model. Same table as a fresh run produces.

```bash
uv run math-distill score runs/hard3_v8.jsonl
```

### `math-distill compare`

Diff two runs: per-problem buckets (both right / B gained / B lost / both wrong) plus shared-set delta accuracy.

```bash
uv run math-distill compare runs/hard3_iter6.jsonl runs/hard3_v8.jsonl
uv run math-distill compare runs/hard3_iter6.jsonl runs/hard3_v8.jsonl --detail --limit 5
```

`--detail` lists the gained / lost problem ids with their equations and the per-prompt verdict reasons.

### `math-distill mix`

Build a deterministically-shuffled subset of one or more problem JSONLs for faster iteration. Deduplicates by `id`, shuffles with a fixed seed, trims to `--limit`.

```bash
uv run math-distill mix \
  --sources data/hard1.jsonl data/hard2.jsonl data/hard3.jsonl data/hard.jsonl \
  --seed 42 --limit 200 \
  --out data/mix_hard_200.jsonl
```

Keep the seed stable when comparing candidates — the whole point is that every prompt sees the same shuffled sample.

### `math-distill leaderboard`

Scan `runs/` and emit ranked tables grouped by problem set. Detects when a saved run's prompt SHA no longer matches the current `prompts/<name>.txt` content (highlighted in red) so stale entries are obvious. Recurses into `prompts/` subdirectories, so nested layouts like `prompts/gen2/a_v1.txt` resolve correctly.

Partial runs (fewer problems than the largest run on the same set) are hidden by default to keep small-sample noise off the main table; pass `--partial` to show them in a dimmed secondary table.

```bash
uv run math-distill leaderboard
uv run math-distill leaderboard --problems 'hard3*' --top 10
uv run math-distill leaderboard --prompt 'fs*'
uv run math-distill leaderboard --partial           # include partial runs
```

## Config schema

All paths are resolved relative to the config file.

```toml
[problems]
path  = "../upstream-judge/examples/problems_hard3_20.jsonl"
limit = 20                                     # optional

[prompt]
template = "../prompts/default.txt"            # your cheatsheet

[run]
concurrency       = 16
call_timeout_secs = 120

[provider]
# API key is read from this env var — NEVER put keys in this file.
api_key_env = "OPENROUTER_API_KEY"
models_file = "../upstream-judge/evaluation_models.json"
models      = ["gpt-oss-120b"]                 # subset; omit / [] for all
# Optional global routing overrides (leave unset to match leaderboard exactly):
# base_url            = "https://openrouter.ai/api/v1"
# preferred_providers = ["Groq"]
# allow_fallbacks     = true

# Per-model overrides. Anything omitted inherits from [provider] above.
[provider.overrides.gpt-oss-120b]
api_key_env         = "CEREBRAS_API_KEY"
base_url            = "https://api.cerebras.ai/v1"
model_id            = "gpt-oss-120b"
preferred_providers = []
allow_fallbacks     = true
# max_tokens = 6000                            # handy for hosts with tight TPM limits
```

### Score-parity caveat

`configs/default.toml` matches the pinned providers/seeds in `upstream-judge/evaluation_models.json` so scores should agree with the competition leaderboard. Any override (`base_url`, `preferred_providers`, `model_id`, `max_tokens`, a non-pinned host) breaks that parity — use override configs for **relative** comparison between prompts only, then validate against the default config before submitting.

When a `base_url` override points at a non-OpenRouter host, the harness automatically (a) strips the OpenRouter-only `provider` routing object from outgoing request bodies and (b) rewrites `reasoning: {effort: X}` to the OpenAI-standard top-level `reasoning_effort: X`, since direct providers (Groq, Cerebras, Fireworks, …) reject the OpenRouter shape.

## Fast provider notes

Of the three competition-pinned models, alternative fast hosts:

| Model | Pinned (leaderboard) | Fast alternative(s) |
|---|---|---|
| `gpt-oss-120b` | OpenRouter / DeepInfra bf16 | **Cerebras** (~3000 tok/s, used in `fast.toml`); SambaNova; Fireworks |
| `llama-3-3-70b-instruct` | OpenRouter / DeepInfra fp8 | Groq; SambaNova |
| `gemma-4-31b-it` | OpenRouter / Novita bf16 | Limited — often only on OpenRouter |

Add more `[provider.overrides.<alias>]` blocks as you experiment.

## Competition reference

- Task: determine whether equation X implies equation Y over all magmas. Binary TRUE/FALSE per problem.
- Public test set: 1,200 problems (1,000 easier + 200 harder). Private test set used for final scoring.
- Cheatsheet size cap: 10 KB.
- Submission deadline: 2026-04-20.
- Problem data:
  - 20-problem smoke set (`upstream-judge/examples/problems_hard3_20.jsonl`) — fast iteration.
  - Full public splits in `data/` (1,869 problems total: normal=1000, hard=200, hard1=69, hard2=200, hard3=400). Source: https://huggingface.co/datasets/SAIRfoundation/equational-theories-selected-problems. To refresh: `for s in normal hard hard1 hard2 hard3; do curl -sL -o "data/$s.jsonl" "https://huggingface.co/datasets/SAIRfoundation/equational-theories-selected-problems/resolve/main/data/$s.jsonl"; done`.
- Related reading: [Terence Tao — The Equational Theories Project](https://teorth.github.io/equational_theories/), [Tao's announcement post](https://terrytao.wordpress.com/2026/03/13/mathematics-distillation-challenge-equational-theories/).

# CLAUDE.md — guide for iterating on this project

You are working on the [SAIR Mathematics Distillation Challenge — Equational Theories, Stage 1](https://competition.sair.foundation/competitions/mathematics-distillation-challenge-equational-theories-stage1/overview). Goal: design a ≤10 KB cheatsheet (the entire prompt sent to the model) that maximizes accuracy of `gpt-oss-120b` on TRUE/FALSE implication questions about magmas.

Read these in order before doing anything substantive:

1. `README.md` — harness usage, CLI surface, config schema
2. `PROBLEM.md` — math background (magmas, equational implication, landmark equations, links to upstream materials)
3. `prompts/best.txt` — current top scorer (8.1 KB, **65.8% on hard3**)
4. `prompts/iter6.txt` — moderate handcrafted baseline (4.8 KB, 56.0% on hard3)
5. `prompts/default.txt` — minimal upstream template (also ~56% on hard3)

## Workflow at a glance

```bash
# 1. copy a starting point
cp prompts/best.txt prompts/v9.txt
edit prompts/v9.txt

# 2. run on the full hard3 split (~15s on Cerebras)
uv run math-distill run -c configs/hard3.toml -p prompts/v9.txt -b runs/hard3_best.jsonl
# auto-saves to runs/hard3_v9.jsonl, shows Δ vs best, lists regressions

# 3. inspect what changed
uv run math-distill inspect runs/hard3_v9.jsonl --filter failures --limit 10
uv run math-distill inspect runs/hard3_v9.jsonl --grep "forces.*projection" --limit 5
uv run math-distill compare runs/hard3_best.jsonl runs/hard3_v9.jsonl --detail

# 4. when iterating, see all recorded scores
uv run math-distill leaderboard --problems 'hard3*'
```

Do **NOT** trust the 20-problem `problems_hard3_20.jsonl` smoke set for accuracy — it's misleading (round-1 winner scored 80% on it but only 56% on the real 400-problem hard3 split). Use the 20-problem set only to sanity-check that an output format change still parses.

## Score parity caveat

`configs/hard3.toml` routes through Cerebras for speed. The competition leaderboard uses pinned providers per `upstream-judge/evaluation_models.json` (DeepInfra/bf16 etc.). For final score-parity validation use:

```bash
uv run math-distill run -c configs/hard3_or.toml -p prompts/best.txt
```

## What the model is and isn't good at

I probed `gpt-oss-120b` directly and watched its responses on hundreds of problems. Hard-won findings (don't re-investigate):

### Things it does reasonably well
- Knows abstract concepts: magma definition, projection magmas, Knuth–Bendix, semantic implication.
- Pattern-matches sophisticated structural cues (left-anchored vs migrating variables, absorption shapes).
- Follows few-shot exemplars closely when the format is tight.

### Things it FAILS at, predictably
- **Hallucinates specific facts.** Asks for "Equation IDs of commutativity" → returns `eq-2, eq-3, eq-4` (real: 43, 4512, …). Asks about "Asterix and Obelix equations" → confidently writes paragraphs about racks, quandles, knot theory, all fabricated. Never reference equation numbers, named equations, or specific upstream Hasse-diagram facts in the prompt — they will be hallucinated.
- **Fakes proofs in both directions.** Given a TRUE problem, will sometimes produce an elaborate "non-derivability" argument. Given a FALSE problem, will fabricate a 6-step rewrite chain. The model is happy to confidently emit nonsense.
- **Cannot reliably execute small-magma counterexample search.** It will write a 2-element Cayley table and claim E1 holds — but the table breaks E1. Forcing the model to write the verification step doesn't help.
- **Cannot reliably execute multi-step rewriting.** It loses track of substitutions past 2-3 steps.
- **Default bias is ~71% TRUE** (vs ~49% ground truth). Naive prompts inherit this bias and over-confidently assert implications.

### Implications for prompt design

- **Pattern recognition >> stepwise reasoning.** Teach the model to recognize TRUE-leaning shapes and FALSE-leaning shapes by exemplar, then commit. Don't ask it to derive.
- **Tight collapse rules with whitelisted preconditions.** The single biggest source of FPs in our handcrafted prompts was the model writing "E1 forces left-projection" without the precondition holding. Whitelist exactly which E1 shapes license that conclusion.
- **A small number of carefully chosen worked examples beats a long heuristic essay.** `prompts/best.txt` has 4 exemplars (2 TRUE via substitution chains, 2 FALSE via Cayley tables); they do most of the work.
- **Strong TRUE bias is OK if T-precision is also high.** `best.txt` says TRUE 91% of the time but its T-precision is good enough to win. Don't try to "balance" T-rec/F-rec at the cost of accuracy.
- **Over-correcting toward FALSE collapses the model.** Multiple attempts (`v1`, `gemini1`, the LLM-distilled `dist1`/`dist2`) saw the model output FALSE >95% of the time. A 100% FALSE prompt scores 51.2% — barely above coin-flip.

## Eval harness ergonomics — what I built and why

The CLI was built up specifically because we kept doing the same operations. Use these:

| Command | When to use |
|---|---|
| `run -c CONFIG -p PROMPT -b BASELINE` | Standard iteration. Auto-saves; shows delta vs baseline; lists regressions. |
| `inspect FILE --filter failures` | Read raw model responses on failures. |
| `inspect FILE --grep PATTERN` | Find failures whose reasoning matches a regex (e.g. `--grep "forces.*projection"` to count F3 fallacies). |
| `score FILE` | Recompute the summary stats from a saved JSONL without re-running. |
| `compare A B [--detail]` | Bucket two runs into both-right / B-gained / B-lost / both-wrong. |
| `leaderboard [--problems GLOB] [--prompt GLOB]` | See all saved runs ranked. SHA column shows `≠cur` if a prompt was edited after its run was saved. |

Saved JSONL records carry a `prompt_sha` so leaderboard / compare can detect when a prompt file changed. A sibling `.prompt.txt` snapshot of the exact cheatsheet used is written next to every saved JSONL, so you can recover the prompt even if the source file was later overwritten. Run `score`/`compare`/`leaderboard` instead of writing one-off Python — they're already parameterized.

`leaderboard` hides partial runs (n less than the largest run on the same set) by default; add `--partial` to see them dimmed in a secondary table. It also recurses into `prompts/` subdirectories, so per-track layouts like `prompts/gen2/a_v1.txt` work transparently.

`run --max-errors N` (default 10) aborts when too many non-transient errors land in a row. Use this so a 402 quota or 401 auth doesn't burn 400 problems.

`run --cutoff N [--cutoff-margin M]` kills a losing run early when the best possible final score can no longer reach `N` correct (margin `M` default 5 leaves some slack for near-misses). For prompt iteration against a known baseline, pass `--cutoff` equal to the baseline's correct count (e.g. 263 for the current best on hard3) — runs that stack up losses early are aborted before burning the rest of the budget.

## Iteration recipe that works

1. **Diagnose first**: `inspect --grep` for the failure mode you want to fix. Count: `wc -l <(grep -l whatever ...)`.
2. **Make ONE narrow change** to the prompt — adding a single rule, tightening a precondition, swapping an exemplar.
3. **Run on full hard3** (not the 20-problem set).
4. **Look at the bias breakdown** in the result table. If T-rec moved 20pp, you over-corrected.
5. **Compare against your best**: `compare runs/hard3_best.jsonl runs/hard3_v9.jsonl --detail`. Look at what you LOST, not just what you gained.
6. **Rule of thumb**: a prompt that gains 50 problems and loses 45 is usually noise (or two opposite biases). A prompt that gains 30 and loses 5 is signal.

## Ideas to push past 65.8%

These are the most promising unexplored directions, ranked by potential payoff and feasibility.

### High-leverage, untried

- **Embed a Hasse-diagram lookup table.** The JSONL provides `eq1_id` and `eq2_id` for every problem. If the cheatsheet contains a compact table of known TRUE/FALSE implications between landmark equation pairs (top-degree nodes in the implication graph: 1, 2, 4, 43, 46, 65, 168, 1485, 1491, 1516, 1571, 1729, 4512, plus their immediate neighbors), the model can look up by ID first and only fall back to reasoning. The full implication dataset is at <https://teorth.github.io/equational_theories/implications/>; subsetting it to ~200-500 high-frequency pairs fits the 10 KB budget and gives free wins where it hits. Caveat: the prompt template currently exposes only `{{equation1}}`/`{{equation2}}`, not the IDs — a small upstream-judge change (or a wrapper that re-renders the prompt with IDs) would be needed.

- **Multi-shot self-consistency.** For each problem, ask the model 3 times with `temperature > 0` and take majority vote. Empirically on similar tasks this is worth 5-10pp. Would require modifying the runner to support a `--samples N` flag and judge-aggregation. Triples wall time but Cerebras is fast enough to absorb it.

- **Structured few-shot retrieval.** Currently `best.txt` has 4 fixed exemplars chosen by hand. Instead, precompute a small library of 20-50 exemplars covering distinct problem shapes; at runtime pick the 3-4 nearest neighbors by some structural similarity (variable counts, depth, leftmost/rightmost variable identity). Requires a small Python helper that rewrites the prompt per problem before sending; would fit cleanly into `runner.py` as a hook.

- **Per-shape prompt routing.** For obvious cases (E2 has variable not in E1; E1 is `x=x`; E1 is the singleton law), pick a deterministic answer in code without calling the model at all. ~10-20% of hard3 likely qualifies. Cheap to implement; clear win on F-recall.

- **Distillation with a much stronger meta-prompt.** Our LLM-distilled attempts (`dist1`, `dist2`) used naive meta-prompts and scored 49-51%. The paper recipe (https://arxiv.org/abs/2509.20820) is sound; what we did wrong was let the distiller see only failure modes (which over-anchors to FALSE bias). Try: (a) feed it BOTH labeled TRUEs and FALSEs in roughly ground-truth proportion, (b) require it to produce decision rules with worked examples, not just rules, (c) iteratively refine — distill, eval, feed the new failures back, distill again.

### Medium-leverage

- **Cross-validation across splits**. Train the cheatsheet against `data/hard1.jsonl + data/hard2.jsonl` (269 problems), validate on `data/hard3.jsonl` (400). This avoids overfitting to hard3 specifically, which we've been doing. The leaderboard will show whether a prompt generalizes.

- **Try `data/normal.jsonl` (1000 easier problems)** as a tuning corpus. Larger sample → more stable bias estimates → lower variance per iteration.

- **Decompose into sub-tasks the model is reliable on**. Instead of "answer TRUE/FALSE," ask: "evaluate E1 in left-projection: does it hold?" then "evaluate E2 in left-projection: does it hold?" then combine in code. Three weak signals with low individual error can outperform one direct answer. This is a runner change, not a prompt change.

- **Mirror duality augmentation**. For every problem, also ask the mirror (swap `a*b` for `b*a` everywhere) and require both verdicts to agree. Disagreement → flag as low-confidence, default to FALSE.

### Lower priority but interesting

- **Probe-based calibration**: for each candidate verdict, ask a separate "are you sure?" call. Combine with logprobs if Cerebras exposes them.
- **Train a small meta-classifier** on the JSONL responses (input = serialized E1/E2 + model raw response, output = correct/wrong). Use it to flag low-confidence predictions to flip. This requires real training, not just prompting.
- **Different model entirely**: `llama-3-3-70b-instruct` and `gemma-4-31b-it` are also competition-pinned. They may have different biases that a different cheatsheet can exploit. We've only optimized for `gpt-oss-120b`.

## Drive-agents pattern (when iterating with another Claude)

The `drive-agents` skill in `~/.claude/skills/drive-agents/` documents the tmux + tmux-wait pattern. Key points for this project specifically:

- Spawn a session with `cd /home/luiz/skw/math-distill && exec zsh -i` so direnv loads (16s startup); wait 22s before sending commands.
- Start with `claude --dangerously-skip-permissions`; once the TUI is up, send `/effort high` then Enter on its own line to set max thinking before sending the brief.
- The brief should:
  - List the files to read in order
  - State the current best score and bias profile (don't make the agent rediscover this)
  - State the eval command verbatim
  - State the budget (e.g. "6 iterations, stop at 65% or after 3 non-gains")
  - List a couple of failure-mode hypotheses (don't make the agent enumerate from scratch)
- For long-running waits, use `tmux-wait SESSION "esc to interrupt"` with `run_in_background: true`. Schedule periodic check-ins.
- Cerebras quotas can drain in a long session — provide an OpenRouter fallback config (`hard3_or.toml`) so the agent can switch.

## Things to NOT do

- **Don't tune to the 20-problem set.** It's not representative.
- **Don't trust scores until you see them on the full 400 problems.** Partial JSONLs are very noisy.
- **Don't reference specific equation IDs or named equations** in the cheatsheet — `gpt-oss-120b` will hallucinate.
- **Don't write long aspirational warning blocks** like "be careful about X." The model will ignore them. Replace with a concrete decision rule.
- **Don't add tests in the cheatsheet that the model can't actually execute** (LP/RP/constant-magma evaluations on novel laws). It will pretend it ran them and emit a fabricated result.
- **Don't optimize for "balanced" T-rec/F-rec** as a goal. Optimize for accuracy. The bias profile of `best.txt` (T-rec 88, F-rec 44) is fine because TRUE-precision is high enough.
- **Don't rewrite the harness for one-off needs.** The CLI has `score`/`compare`/`inspect`/`leaderboard` for a reason — write a one-liner over those instead of a 50-line Python script.

## Repository conventions

- All prompts live in `prompts/`. Name them by experiment: `prompts/v9.txt`, `prompts/distill_self_v1.txt`, etc. Update `prompts/best.txt` only when you've beaten the current best on full hard3 with a stable score (run twice).
- All saved runs live in `runs/`. Auto-named as `runs/{problems_stem}_{prompt_stem}.jsonl`. Don't commit `runs/` (gitignored).
- Configs in `configs/`. New providers / problem subsets each get a config file.
- Commit prompts and configs (and `prompts/best.txt`) but not run JSONLs.
- Use `git -c commit.gpgsign=false commit` — the user's GPG key is expired.

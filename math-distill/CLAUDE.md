# CLAUDE.md — guide for iterating on this project

You are working on the [SAIR Mathematics Distillation Challenge — Equational Theories, Stage 1](https://competition.sair.foundation/competitions/mathematics-distillation-challenge-equational-theories-stage1/overview). Goal: design a ≤10 KB cheatsheet (the entire prompt sent to the model) that maximizes accuracy of `gpt-oss-120b` on TRUE/FALSE implication questions about magmas.

Read these in order before doing anything substantive:

1. `README.md` — harness usage, CLI surface, config schema
2. `PROBLEM.md` — math background (magmas, equational implication, landmark equations, links to upstream materials)
3. `prompts/best.txt` — current top scorer (9.8 KB, **70.5% on hard3** — verified ~70.0% on a second run, gen2 b_v3 winner)
4. `prompts/iter6.txt` — moderate handcrafted baseline (4.8 KB, 56.0% on hard3)
5. `prompts/default.txt` — minimal upstream template (also ~56% on hard3)
6. `prompts/archive/` — prior candidates (pre-gen1 best 65.8%, gen1_a winner 68.0%, gen2/ tracks including a/c/d non-winners and b's v1/v2/v4)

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
- **Strong TRUE bias is OK if T-precision is also high.** `best.txt` says TRUE 80–90% of the time but its T-precision is good enough to win. Don't try to "balance" T-rec/F-rec at the cost of accuracy.
- **Over-correcting toward FALSE collapses the model.** Multiple attempts (`v1`, `gemini1`, the LLM-distilled `dist1`/`dist2`, gen1_b's FALSE-leaning variants) saw the model output FALSE >95% of the time. A 100% FALSE prompt scores 51.2% — barely above coin-flip.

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

`run --cutoff N [--cutoff-margin M]` is the primary mechanism for killing losing runs early. Aborts when the best possible final score can no longer reach `N` correct (margin `M` default 5 leaves slack for near-misses). Errors that don't produce a verdict naturally count against best-case, so a totally-broken provider trips the cutoff after `total − N + margin` failures. For prompt iteration against a known baseline, pass `--cutoff` equal to the baseline's correct count (e.g. 263 for the current best on hard3).

`--max-errors N` (default 0 = disabled) is a secondary safety net for catastrophic provider-side failures. It only counts *persistent* errors — `TimeoutError` and API-layer retryable failures including `ApiError` (which covers Cerebras 429 quota) are classified transient and never trip the abort. Leave it off unless you have a specific need.

## Iteration recipe that works

1. **Diagnose first**: `inspect --grep` for the failure mode you want to fix. Count: `wc -l <(grep -l whatever ...)`.
2. **Make ONE narrow change** to the prompt — adding a single rule, tightening a precondition, swapping an exemplar.
3. **Run on full hard3** (not the 20-problem set).
4. **Look at the bias breakdown** in the result table. If T-rec moved 20pp, you over-corrected.
5. **Compare against your best**: `compare runs/hard3_best.jsonl runs/hard3_v9.jsonl --detail`. Look at what you LOST, not just what you gained.
6. **Rule of thumb**: a prompt that gains 50 problems and loses 45 is usually noise (or two opposite biases). A prompt that gains 30 and loses 5 is signal.

## Gen2 findings (April 2026)

Four parallel tracks were run against the 68.0% gen1_a baseline. `prompts/best.txt` today is the gen2 b_v3 winner at **70.5% (+2.5pp)**, verified at 70.0% on a second run. Key learnings:

### Signal — what worked
- **Anti-fallacy exemplar (b_v3, +1.5pp on top of F9)**: a 3-element Cayley table BRUTE-FORCE VERIFIED against 11 of the 87 FPs in the current best, targeting the pseudo-projection cluster. Use a computational tool to verify the table; do NOT write exemplars the model will just copy without the table actually refuting them.
- **F9 rule (pseudo-projection, +1.0pp alone)**: "E1 with x on BOTH sides (e.g. `x=x*T` or `x=(T)*x`, T depth ≥ 2) is NOT R2; do NOT conclude `a*b=a` or `a*b=b`." Tight, single-pattern rule paired with an exemplar.
- **Failure clustering first**: read `runs/hard3_best.jsonl --filter failures`, count the recurring fallacy patterns, pick the largest cluster to target — then verify any counterexample empirically before adding.

### Confirmed dead ends
- **Porting rules from losing prompts**: gen1_b's three "survivors" (extra-var gate, row-swap Cayley, F2) all regress when grafted onto `best.txt`. Extra-var gate −4.6pp; row-swap exemplar −6.9pp (redundant with existing EXAMPLE D); F2 noise. `best.txt` is a tight local optimum; single additions from elsewhere don't compose.
- **Cross-validation on hard1+hard2 (gen2-c)**: best.txt scores 52.8% on hard12 vs 68.0% on hard3 — a 15pp generalization gap. We may be overfitting. Private-test performance is uncertain. No prompt beat baseline on hard12.
- **Ultra-tight rebuild (gen2-d)**: 4.4 KB from scratch reaches 66.2% (−1.8pp, half the size). The core 66pp is carried by task statement + output format + core collapse rule + 2–3 exemplars; the last 2pp is the *ecosystem* (shape hints + fallacy list + mutually reinforcing exemplars calibrating F-rec). Alternate local optimum with more headroom, but no direct gain.

### Process lessons
- **Fix your harness before spawning agents.** `--max-errors=10` was killing gen2 runs mid-flight on Cerebras 429s (a transient failure). Reclassifying `ApiError` as transient + defaulting `--max-errors=0` let b_v3's full run complete; before the fix, it was aborting at n=129.
- **"Don't stack" is real**: v1 added an exemplar with "do NOT" warning language → −3pp (leaked into unrelated cases). v4 added an F10 rule on top of the v3 winner → −0.8pp (rule stacking interference).
- **Run twice at the same sha before trusting a winner.** b_v3 scored 70.5% and 70.0% on two runs.

## Gen1 findings (earlier)

Four parallel tracks were run against the 65.8% baseline. Gen1_a winner reached **68.0% (+2.2pp)**. Learnings:

### Signal — things that worked
- **Anti-fallacy exemplar (gen1_a, +~2pp)**: a 20-line FALSE worked example that *names the fallacy* ("y occurs only inside a subterm — do NOT claim that subterm is y-independent") and refutes it with a concrete 3-cycle magma. Anti-fallacy exemplars with concrete counterexamples are the dominant win mechanism.
- **Lean-TRUE final tiebreaker**: changing the unresolved-case default from FALSE → TRUE is worth ~5pp in the presence of a high-T-precision prompt (confirmed by both gen1_a and gen1_c).
- **Hard extra-variable gate (gen1_b G1)**: "E2 has a free variable not in E1 → FALSE" is clean, absolute, and model-executable. Not yet ported to `best.txt`.
- **Row-swap Cayley exemplar (gen1_b EX3)**: M={0,1}, a·b := f(a), f involution — defeats the "(x*y)*z = x forces left-projection" fallacy. Stealable.
- **Anti-iterated-self-rewrite rule (gen1_b F2)**: when E1 is `x = x * T(...)`, model treats it as an infinite rewrite rule; explicit ban helps.

### Dead ends — ruled out
- **Mirror-duality cross-check (gen1_d)**: 60.5%. Model can't reliably execute the swap; adds complexity without signal.
- **Classical text-keyed landmark table (gen1_c)**: `x = x`, `x = y`, `x*y = y*x`, `x*y = z*w`, associativity, etc. appear in only ~1.3% of hard3 problems. Essentially a no-op. (A structural *anchor-shape* classification of single-variable laws has real base-rate signal, but the model over-applies it as a rule.)
- **M1–M6 "sweep" procedures (gen1_b v1)**: model skips the procedure and concludes "all pass → TRUE."
- **Additive TRUE exemplars on balanced prompts (gen1_b v6)**: dropped T-rec 14pp for no obvious reason. Small prompts are fragile — don't add speculatively.

### Process — what the good iteration loop looked like
- The winner found its signal on iter 5 of 6. It regressed on iter 4 before improving. Budget at least 5 iterations per track.
- Snapshots saved per-run via the harness are essential; gen1_a's intermediate wins were all recoverable from `runs/hard3_gen1_a_*.prompt.txt`.
- A cutoff (`--cutoff 263 --cutoff-margin 5`) lets obviously-losing runs die early without aborting near-miss contenders.

## Ideas to push past 70.5%

These are the most promising directions, ranked by potential payoff and feasibility.

### High-leverage, prompt-only (no harness change)

- **Port gen1_b's survivors onto `best.txt`.** One at a time, measure each:
  - The hard extra-variable gate ("E2 has free var not in E1 → FALSE").
  - The row-swap Cayley exemplar defeating (x*y)*z = x left-projection.
  - The F2 anti-iterated-self-rewrite rule.
- **More anti-fallacy exemplars in gen1_a's style.** The +2pp from one exemplar suggests there are more frequent failure shapes worth naming and refuting with a concrete tiny magma. Start by running `inspect --filter failures` on `runs/hard3_best.jsonl`, cluster failures by pattern, write a new exemplar for the largest cluster.
- **Cross-validation across splits.** Train on `data/hard1.jsonl + data/hard2.jsonl` (269 problems), validate on `hard3`. Counters overfitting to hard3 specifically.
- **normal.jsonl (1000 easier problems) as tuning corpus.** Larger sample → lower bias-estimate variance per iteration.

### High-leverage, requires harness change

- **Multi-shot self-consistency.** Ask the model 3× at `temperature > 0`, take majority vote. Empirically worth 5–10pp on similar tasks. Needs a `--samples N` flag + aggregation. Triples wall time but Cerebras is fast enough.
- **Embed a Hasse-diagram lookup table BY ID.** gen1_c ruled out text-keyed landmarks (~1.3% coverage). An ID-keyed table could cover more pairs if the prompt template were extended to expose `{{eq1_id}}` / `{{eq2_id}}`. The full implication dataset is at <https://teorth.github.io/equational_theories/implications/>; a ~200–500-pair subset fits in 10 KB.
- **Structured few-shot retrieval.** Precompute 20–50 exemplars; at runtime pick 3–4 by structural similarity. Fits as a runner hook.
- **Per-shape prompt routing in code.** Hard extra-variable mismatch, `E1 = x=x`, singleton law etc. should never reach the model — deterministic verdict. ~10–20% of hard3 likely qualifies.

### Medium-leverage

- **Decompose into sub-tasks the model is reliable on.** Instead of "answer TRUE/FALSE," ask "does E1 hold in left-projection?", "does E2 hold in left-projection?", "...right-projection?", combine in code. Runner change.
- **Distillation with a corrected meta-prompt.** Prior `dist1`/`dist2` at 49–51% used naive meta-prompts. The paper recipe (https://arxiv.org/abs/2509.20820): feed both TRUEs and FALSEs in ground-truth proportion, require worked examples not just rules, iteratively refine.

### Ruled out (don't re-investigate)

- Mirror-duality dual-verdict (gen1_d, 60.5%): model can't execute the swap reliably.
- Classical text-keyed landmark table (gen1_c): ~1.3% coverage on hard3.
- Multi-step "sweep" procedures (gen1_b v1): model skips them.
- Over-correcting toward FALSE (multiple runs): collapses accuracy.

### Lower priority but interesting

- **Probe-based calibration**: for each candidate verdict, ask a separate "are you sure?" call. Combine with logprobs if Cerebras exposes them.
- **Meta-classifier** over JSONL responses flagging low-confidence predictions to flip. Requires training, not just prompting.
- **Different model entirely**: `llama-3-3-70b-instruct` and `gemma-4-31b-it` have different biases; different cheatsheet could exploit. We've only optimized for `gpt-oss-120b`.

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
- **Don't optimize for "balanced" T-rec/F-rec** as a goal. Optimize for accuracy. The bias profile of current `best.txt` (T-rec ~80, F-rec ~55) is fine because TRUE-precision is high enough.
- **Don't rewrite the harness for one-off needs.** The CLI has `score`/`compare`/`inspect`/`leaderboard` for a reason — write a one-liner over those instead of a 50-line Python script.

## Repository conventions

- Working prompts live in `prompts/`. Per-generation experiments go under a subdirectory, e.g. `prompts/gen2/a_v1.txt`, `prompts/gen2/a_v2.txt`. **Never overwrite a prior `vN`** — always copy-and-edit into `vN+1` so the iteration history is preserved on disk (the harness also snapshots the prompt text next to each saved run, belt-and-suspenders).
- `prompts/archive/` holds prior candidates that are no longer driving iteration but are worth keeping for reference (the pre-gen1 best, gen1_{b,c,d}, etc.).
- Update `prompts/best.txt` only when you've beaten the current best on full hard3 with a stable score (run twice at the same sha).
- All saved runs live in `runs/`. Auto-named as `runs/{problems_stem}_{prompt_stem}.jsonl`. Don't commit `runs/` (gitignored).
- Configs in `configs/`. New providers / problem subsets each get a config file.
- Commit prompts and configs (and `prompts/best.txt`) but not run JSONLs.
- Use `git -c commit.gpgsign=false commit` — the user's GPG key is expired.

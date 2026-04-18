# The Problem: Equational Theories of Magmas

Background notes for the Stage 1 Mathematics Distillation Challenge, pulled from the [Equational Theories Project](https://teorth.github.io/equational_theories/), its [blueprint](https://teorth.github.io/equational_theories/blueprint/), its [paper](https://teorth.github.io/equational_theories/paper.pdf), and Tao's [tour post](https://terrytao.wordpress.com/2024/10/12/the-equational-theories-project-a-brief-tour/). The goal is to give our cheatsheets enough shared vocabulary and standard tricks that weak models can answer the implication questions correctly.

## TL;DR

- A **magma** is a set `M` together with a single binary operation `◇ : M × M → M`. Nothing else — no associativity, no identity, no inverses.
- An **equational law** is a universally-quantified identity built from variables and `◇`, e.g. `x ◇ y = y ◇ x` (commutativity).
- The project studies all **4,694 equational laws** using at most four instances of `◇` (canonicalized up to variable relabeling and the `L ↔ R` mirror symmetry).
- The implication question: given laws `E1` and `E2`, does **every magma satisfying `E1` also satisfy `E2`**? I.e. `E1 ⊨ E2`.
- Across all 4,694 laws there are **22,028,942 ordered pairs** to decide. The project has resolved **all of them** — roughly 37% are TRUE, 63% are FALSE.
- Stage 1 asks a small LLM to answer this TRUE/FALSE question on a held-out subset, using a cheatsheet (≤10 KB) we design as the full system+user prompt.

## Formal setup

### Magma

- Carrier set `M`. Binary operation `◇ : M × M → M` (total, no other constraints).
- **Left** and **right multiplication operators**: `L_a(x) := a ◇ x`, `R_a(x) := x ◇ a`.
- **Squaring operator**: `S(x) := x ◇ x`.
- Common shorthand in the project: `L_y R_y L_{Sy} x` means `L_y(R_y(L_{Sy}(x))) = y ◇ ((y ◇ y) ◇ x) ◇ y)` (up to the intended parenthesization).

### Equational law

- A term is either a variable or `(t1 ◇ t2)` where `t1, t2` are terms.
- A law is `s = t` with implicit universal quantification over all free variables, over all magmas.
- "At most four operations" means at most four `◇` nodes across both sides.

### Implication (`⊨`)

- `E1 ⊨ E2` iff **every magma** `M = (M, ◇)` that satisfies `E1` (for all assignments) also satisfies `E2`.
- **Semantic**, not syntactic. The model asking for TRUE/FALSE is asking for semantic entailment over magmas.

### Equivalence

- `E1 ≡ E2` iff `E1 ⊨ E2` and `E2 ⊨ E1`. Equivalent laws define exactly the same class of magmas.
- After grouping, there are substantially fewer **equivalence classes** than 4,694 laws.

### Canonical landmarks (useful as anchors in a cheatsheet)

| # | Law | Meaning |
|---|---|---|
| 1 | `x = x` | Trivial (satisfied by every magma) |
| 2 | `x = y` | Singleton law (only one-element magmas satisfy it) |
| 43 | `x ◇ y = y ◇ x` | Commutativity |
| 46 | `x ◇ y = z ◇ w` | "Constant" law — all products are equal |
| 168 | Central groupoid (`x ◇ y = (y ◇ x) ◇ y` or similar) | Studied by Evans & Knuth; inspired Knuth–Bendix |
| 1571 | `x = y ◇ ((x ◇ y) ◇ y)` (approx.) | Defines abelian groups of exponent 2 |
| 4512 | `x ◇ (y ◇ z) = (x ◇ y) ◇ z` | Associativity |

The Lean-style numbering runs 1..4694; our JSONL problems come with the numeric `eq1_id` / `eq2_id` so a cheatsheet that refers to laws by number is legitimate.

## What the Stage 1 task looks like concretely

Our problems (`upstream-judge/examples/problems_hard3_20.jsonl`) look like:

```json
{"id":"hard3_0001","eq1_id":5,"eq2_id":625,"equation1":"x = y * x","equation2":"x = x * (x * ((y * z) * x))","answer":true}
```

So the model sees two equation strings (written with `*` for the magma operation, `=` between two terms, universally quantified over all free variables), and must return `TRUE` iff `equation1 ⊨ equation2`.

Our prompt template (`prompts/default.txt`) imposes this output contract:

```
VERDICT: TRUE | FALSE     (required, exact line)
REASONING: ...
PROOF: ...                (required when TRUE, empty otherwise)
COUNTEREXAMPLE: ...       (required when FALSE, empty otherwise)
```

The upstream `judge.py` only scores the `VERDICT` line.

## How humans/provers answer this

Small models are most likely to succeed if we teach them the same heuristics human solvers use.

### Proving `E1 ⊨ E2` (answer TRUE)

- **Equational rewriting**: treat the two sides of `E1` as rewrite rules (both directions), and try to rewrite one side of `E2` into the other. Birkhoff's completeness theorem guarantees that a true implication has a finite sequence of such rewrites, so this is always in principle enough.
- **Substitution**: because `E1` is universally quantified, you can specialize any sub-term of `E1` however is convenient. This is where most weak-model proofs get lost — they forget that `y` can be instantiated to anything, including a compound term.
- **Derived identities**: common intermediate moves include "multiplying both sides on the left/right by some variable" — legitimate since the operation is total.
- **Dualize**: the `L ↔ R` mirror symmetry (swap every `a ◇ b` for `b ◇ a`) takes laws to laws. If `E1' ⊨ E2'` is known for the mirrored versions, so is `E1 ⊨ E2`. Worth flagging in a cheatsheet.

### Refuting `E1 ⊨ E2` (answer FALSE)

You need to exhibit a single magma that satisfies `E1` but not `E2`.

- **Finite magma search**: if there is a 2-, 3-, or 4-element counterexample, automated tools find it quickly. Most FALSE implications are witnessed by tiny models, so "try small models first" is a valuable heuristic.
- **Linear / algebraic magmas**: `x ◇ y = ax + by + c` over `ℤ/nℤ` or `ℚ`. Pick coefficients that make `E1` hold, then check `E2`.
- **Free magmas with confluent rewriting (Knuth–Bendix)**: start from the free magma on some generators, impose `E1` as a rewrite system, and use completion to get a normal form. If two terms from `E2` have different normal forms, you have a counterexample.
- **Infinite "greedy" constructions**: some genuine implications (e.g. the Asterix vs. Obelix story — see below) have **no finite counterexample**. The standard construction is a forcing-like greedy extension: start with a partial magma, then at each stage add one element to break the next instance of `E2` while preserving `E1`. These were the hardest results in the project.

### Which direction to lean on

- If `E1` is much stronger than `E2` in surface terms (e.g. `E1` is the singleton law or a constant law), guess TRUE — strong laws trivialize a lot of others.
- If `E1` and `E2` have disjoint "shapes" (use different numbers of variables, or wildly different nesting), lean FALSE.
- If either side of one law is just a variable (like Equation 2 or Equation 4, `x = y ◇ y`), that often collapses lots of structure and makes TRUE more likely.

## Famous constants and stories worth teaching the model

- **The Asterix–Obelix pair**: Equation 65 ("Asterix") `x = y ◇ (x ◇ (y ◇ x))` and Equation 1491 ("Obelix") `x = (y ◇ x) ◇ (y ◇ (y ◇ x))`. Each implies the other for **finite** magmas, but **neither implies the other in general** — counterexamples require infinite constructions. This is the canonical "looks obvious, isn't" implication.
- **Equation 1323**: `x = y ◇ (((y ◇ y) ◇ x) ◇ y)`. A major chapter of the blueprint is devoted to constructing an infinite magma satisfying 1323 but refuting 2744.
- **Equation 1516**: `x = (y ◇ y) ◇ (x ◇ (x ◇ y))`. Extensively analyzed with bespoke counterexample magmas.
- **Equation 1485, 1729**: part of the last-resolved cluster; 1485 is nicknamed the "weak central groupoid law."
- **Austin laws / Austin pairs**: equations with no non-trivial finite model; any magma satisfying them must be infinite. Named after John Austin. Chapter 5 of the blueprint is dedicated to these.
- **Putnam-history laws**: Equations 14, 29, 381, 3722, 3744 appeared in William Lowell Putnam competitions.
- **Equation 168** (central groupoid): the original problem from Evans (1952) that motivated the Knuth–Bendix completion algorithm.

## Proof/refutation techniques in the tooling

The upstream project leans on:

- **Vampire**, Prover9, E, Z3 — resolution / superposition provers that crush easy positive implications.
- **Mace4** — model finder; scales to ~6–8 element magmas.
- **egg** — e-graph library; used for equational saturation.
- **Custom Python** scripts for greedy infinite-magma constructions and symmetry reductions.
- **Lean 4** — after a proof is found by a prover, it gets formalized (or at least transliterated) into Lean for trust. About **592,790** "core" implications are proven in Lean; the remaining ~21.4 million are derived by **transitivity** (`A⊨B, B⊨C ⇒ A⊨C`) and **duality** (mirror symmetry).

## Where the data lives

- 4,694 canonical equation strings: `upstream-judge/…` (via the `eqN` id) and also in [`teorth/equational_theories`](https://github.com/teorth/equational_theories) `data/equations.txt` (raw text: <https://raw.githubusercontent.com/teorth/equational_theories/main/data/equations.txt>).
- Full implication dataset / Hasse diagram: <https://teorth.github.io/equational_theories/implications/>.
- Public Stage 1 selected problems (1,200 = 1,000 easier + 200 hard): <https://huggingface.co/datasets/SAIRfoundation/equational-theories-selected-problems>.
- Our 20-problem smoke set (`upstream-judge/examples/problems_hard3_20.jsonl`) is a subset of the hard split.
- Official Stage 1 judge source (verdict regex, OpenRouter call shape, pinned models): <https://github.com/SAIRcompetition/equational-theories-stage1-judge> (also vendored in `upstream-judge/`).

## Further reading (all readable from an agent)

Primary project resources:

- Project front page with live dashboards, numbering, and Hasse diagram: <https://teorth.github.io/equational_theories/>
- Blueprint (chapter-by-chapter informal+formal treatment): <https://teorth.github.io/equational_theories/blueprint/>
- Blueprint PDF (single document, ~3 MB): <https://teorth.github.io/equational_theories/paper.pdf>
- Blueprint source repo: <https://github.com/teorth/equational_theories>
- "Tour of selected equations" wiki (human-readable landmarks): <https://github.com/teorth/equational_theories/wiki/Tour-of-selected-equations>
- Tao's personal log on the project (day-by-day notes, intuitions): <https://github.com/teorth/equational_theories/wiki/Terence-Tao%27s-personal-log>
- All posts tagged "Equational Theory Project" on Tao's blog: <https://terrytao.wordpress.com/tag/equational-theory-project/>

Individual chapter pages worth linking directly (useful when a cheatsheet wants to cite a specific landmark law):

- Equation 677: <https://teorth.github.io/equational_theories/blueprint/677-chapter.html>
- Equation 854: <https://teorth.github.io/equational_theories/blueprint/854-chapter.html>
- Equation 906: <https://teorth.github.io/equational_theories/blueprint/906-chapter.html>
- Equation 1323: <https://teorth.github.io/equational_theories/blueprint/1323-chapter.html>
- Equation 1516: <https://teorth.github.io/equational_theories/blueprint/1516-chapter.html>
- Equation 1729: <https://teorth.github.io/equational_theories/blueprint/1729-chapter.html>

Competition resources:

- Stage 1 competition overview: <https://competition.sair.foundation/competitions/mathematics-distillation-challenge-equational-theories-stage1/overview>
- Live playground (submit cheatsheets, see per-problem scores): <https://playground.sair.foundation/playground/mathematics-distillation-challenge-equational-theories-stage1>
- Benchmark leaderboard: <https://benchmark.sair.foundation/benchmarks/mathematics-distillation-challenge-equational-theories-stage1>
- Tao's announcement post (problem framing, size cap, motivation): <https://terrytao.wordpress.com/2026/03/13/mathematics-distillation-challenge-equational-theories/>

Related academic / secondary writing:

- "The Equational Theories Project: Advancing Collaborative Mathematical Research at Scale" (Tao 2025-12): <https://terrytao.wordpress.com/2025/12/09/the-equational-theories-project-advancing-collaborative-mathematical-research-at-scale/>
- "The latent space of equational theories" (Arxiv 2026): <https://arxiv.org/html/2601.20759v1>
- Tao's ICERM slides (visual summary, good diagrams): <https://app.icerm.brown.edu/assets/544/9916/9916_5552_Tao_091520251530_Slides.pdf>
- HyperAI community write-up (accessible overview): <https://hyper.ai/en/stories/3bb609c7846d8d7564d5fbba64901107>

## Implications for prompt design

Things likely to help a weak model:

1. **Teach the semantics**: magma = set + operation, no associativity, universal quantification, `*` vs `◇` synonymous, variables rangle over all elements.
2. **Give a decision procedure framing**: "first try to prove TRUE by rewriting, if that fails in a few steps try small magmas 1/2/3 elements and check." Weak models improvise better when given a checklist.
3. **Provide short canonical examples** of a proof (rewriting chain) and a refutation (tiny Cayley table) in the same syntactic style we ask for in the output contract.
4. **Anchor the landmark laws** (Equations 1, 2, 4, 43, 46, 4512) — a non-trivial fraction of the test problems involve these directly or have them as a building block.
5. **Warn about the Asterix-style trap**: finite counterexamples can fail to exist; if a careful small-magma search comes up empty, the honest answer may be TRUE even when the identities look superficially independent.
6. **Enforce the output contract** aggressively. The judge only scores the `VERDICT:` line, so the cheatsheet should prioritize reliably emitting it — reasoning-model tendencies to wander mid-proof hurt accuracy more than weak mathematics do.

## One-sentence version to drop into any prompt

> Given two universally-quantified identities `E1` and `E2` over a single binary operation `◇` on an arbitrary set, decide whether every set-and-operation `(M, ◇)` that makes `E1` hold also makes `E2` hold; answer `TRUE` if yes, `FALSE` if there exists any — possibly infinite — counterexample magma.

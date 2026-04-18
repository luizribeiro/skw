# math-distill

Local evaluator for the [SAIR Mathematics Distillation Challenge — Equational Theories, Stage 1](https://competition.sair.foundation/competitions/mathematics-distillation-challenge-equational-theories-stage1/overview).

We use this harness to iterate on prompts: generate candidate solutions from target models, score them against the competition's evaluation rules, and compare prompt variants side-by-side.

## What it does

- Runs a configurable prompt template against one or more models on the challenge's problem set.
- Scores model outputs using the same metric as the competition leaderboard so local results are predictive of submission scores.
- Emits per-problem and aggregate results so prompt changes can be A/B'd.

## Status

Early scaffolding. Currently a Cargo binary stub (`src/main.rs`); evaluator, model client, and prompt-runner modules are not implemented yet.

## Usage

```bash
cargo run --release -- <args>
```

CLI surface is TBD — see `src/main.rs` as it lands.

## Layout

- `src/` — Rust sources.
- `Cargo.toml` — crate manifest.

## Competition reference

<!-- TODO: fill in once we've pinned down the exact task format -->
- Task: equational-theories problems (Stage 1).
- Input / output format: see competition page.
- Evaluation metric: see competition page; mirrored locally in the scorer.

## Workflow

1. Write or edit a prompt template.
2. Run the evaluator against the target model(s).
3. Inspect per-problem scores; iterate on the prompt.
4. Submit the best-performing prompt's outputs to the competition.

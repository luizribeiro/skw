# gen2 prompts

Per-track, per-iteration cheatsheets live here. Naming:
`<track_letter>_v<N>.txt` — e.g. `a_v1.txt`, `a_v2.txt`, `b_v1.txt`.

**Never overwrite a prior `vN`.** Always copy the best prior version into `vN+1` and edit the copy. The harness also snapshots each run's prompt to `runs/*.prompt.txt`, but that's belt-and-suspenders — keeping the textual history in `prompts/gen2/` itself is what lets you `diff` or revert cleanly.

When a gen2 track produces a final winner that beats the current `prompts/best.txt` on two independent full-hard3 runs at the same sha, promote it to `prompts/best.txt` and move the rest of the track's history into `prompts/archive/`.

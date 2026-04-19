# gen3 prompts

Per-track, per-iteration cheatsheets live here. Naming:
`<track_letter>_v<N>.txt` — e.g. `a_v1.txt`, `a_v2.txt`, `b_v1.txt`.

**Never overwrite a prior `vN`.** Always copy the best prior version into `vN+1` and edit the copy.

When a gen3 track produces a final winner that beats the current `prompts/best.txt` on two independent full-hard3 runs at the same sha, promote it to `prompts/best.txt` and move the rest of the track's history into `prompts/archive/gen3/`.

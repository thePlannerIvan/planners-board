# Planner's Board v1.2 Spec: Guard Ergonomics, Asset & Copy CLI Seams, Read-Only Subagent Lint, and Dual-Host Human Change Summaries

- **Status**: ready-for-agent
- **Related Glossary**: [GLOSSARY.md](../../GLOSSARY.md)
- **Related ADRs**: [ADR-0002](../adr/0002-text-guard-and-unlocked-layout-geometry.md), [ADR-0007](../adr/0007-board-scoped-session-lease-for-antigravity-wakeup.md)

---

## Problem Statement

1. **Browser text-edit synchronization corrupts baseline copy**: When a human edits a short heading in the `Workbench` whose original text also appears as a substring inside an earlier body paragraph on the same slide, blind first-substring replacement splices the edited heading into that paragraph and causes `Text Guard` to reject the page on the next `check`.
2. **Missing sanctioned CLI seams for post-init image additions and user-authorized copy edits**: Adding newly sourced visual evidence after `init` or applying copy edits explicitly requested by the user requires writing ad-hoc scripts against internal store JSON files. Meanwhile, lacking an asset dimension and aspect-ratio reference command causes recurring `IMAGE_CROP_RISK` rework loops across subagents.
3. **Concurrent subagent validation is blocked and conservative text-width line checks cause false hard failures**: Because `check` combines validation with mutable store commits and Chromium PNG rendering, parallel subagents writing separate pages cannot safely run `check` themselves. In addition, conservative mixed CJK/ASCII text-width estimation combined with `error`-severity `LINE_CROSSES_TEXT` blocks valid slides that already have visible breathing space.
4. **Opaque revision IDs hide net browser edits across Antigravity and DSH sidebar**: When a user submits feedback from the `Workbench` after editing text, swapping assets, or dragging elements, `wait` wakeups and `state` tasks report only revision hashes, forcing extra diff calls and risking overwritten manual refinements.
5. **Custom projects lack explicit style leading words and pre-concurrency master-layout discipline**: While packaged `Theme` packs document their style leading words, custom projects without a preset template lack an explicit `Deck Blueprint` step to lock 3–5 style leading words and standardize repeating `Golden Layout` skeletons before parallel subagent authoring begins.

---

## Solution

Deliver a focused, non-restrictive v1.2 ergonomics release for `planners-board` that hardens guard reliability without limiting creative freedom:

1. **Line-Exact-First Human Copy Sync**: Synchronize browser text edits back into baseline copy using exact full-line / line-block matching first, falling back to substring replacement only when no exact line matches, preventing short headings from corrupting surrounding paragraphs.
2. **Explicit `update-copy` CLI Seam**: Add a `update-copy` subcommand gated by `--confirmed-by-user` that atomically updates confirmed page copy across both the project content ledger and store head while preserving untouched `Workbench` edits in `human_text_ledger`. Preserve `ADR-0002` verbatim by keeping `chrome` and `axis-tick` strictly scoped without introducing unrestricted exemption roles.
3. **Post-Init `asset add` & `asset list` CLI Commands**: Register new images mid-project cleanly and expose pixel dimensions, aspect ratios, and safe `slice` aspect-ratio bounds via one read command so authoring agents choose compliant frame ratios on the first pass.
4. **Read-Only `check --lint-only` & Calibrated Non-Blocking Line Checks**: Support stateless read-only validation (`--lint-only`) safe for concurrent subagents, calibrate mixed CJK / narrow-ASCII width estimation, and downgrade `LINE_CROSSES_TEXT` to a non-blocking `warning`. Keep zero aesthetic or layout-style bans out of mechanical validation so intentional creative overrides requested by the user are never rejected.
5. **Dual-Host Net `human_changes` Summary**: Compute net human modifications per page relative to the last non-human (`model`) revision and attach identical `human_changes` summaries to both `wait` task wakeups (Antigravity) and `state` pending tasks (DSH sidebar), keeping dual-host context in full parity per `ADR-0007`.
6. **Minimal Positive-Wording Documentation Sync**: Document the new CLI capabilities, custom-project `Deck Blueprint` style leading words, pre-concurrency repeating `Golden Layout` locking, and explicit `chrome` / `axis-tick` boundaries within the existing `references/` budget and positive-only wording rules.

---

## User Stories

1. As a user editing a short card heading in the `Workbench` whose words also appear inside an earlier paragraph on the same slide, I want the browser save handler to match the exact heading line rather than the earlier substring, so that the subsequent `check` passes `Text Guard` without manual ledger repair.
2. As a user editing a multi-line `<tspan>` block in the `Workbench`, I want browser sync to match the entire multi-line block cleanly against baseline content, so that multi-line revisions never duplicate or drop lines.
3. As a user explicitly asking the agent in chat or via `Workbench` annotations to rewrite slide copy or add diagram explanations, I want the agent to use a single audited `update-copy` command gated by explicit user confirmation, so that approved copy changes stick while unrequested silent edits remain impossible.
4. As an agent attempting to alter confirmed copy during layout work without explicit user authorization, I want `update-copy` to reject calls lacking `--confirmed-by-user` and `check` to continue rejecting unconfirmed edits under `Text Guard`, so that the zero-silent-rewrite guarantee in `ADR-0002` stays intact.
5. As a user who directly edited the right column of a slide in the `Workbench` and then asked the agent in chat to rewrite the left column, I want `update-copy` on the left column to update only the targeted text and leave my right-column `human_text_ledger` protections intact, so that concurrent manual polish is preserved.
6. As an agent adding freshly sourced photography after `init`, I want a single `asset add` CLI command that copies the image into project source assets, computes its SHA-256 and dimensions, and optionally binds it to a page's `source_assets`, so that I never hand-edit internal asset manifests.
7. As an authoring agent sizing image containers across multiple slides, I want `board asset list` to display each registered asset's pixel width, height, native aspect ratio, and safe `slice` container ratio range, so that I avoid triggering `IMAGE_CROP_RISK` on the first pass.
8. As a coordinator orchestrating multiple parallel subagents writing separate `Board / Canvas` files, I want each subagent to run `check --lint-only` directly on its assigned pages without acquiring store write locks, altering store revisions, modifying head state, or launching Chromium, so that subagents catch syntax, font, and guard errors before handing back.
9. As a coordinator inspecting a slide containing mixed Chinese text and English parenthetical phrases near a divider line, I want calibrated CJK + narrow-ASCII text-width estimation so that false collisions disappear when clear horizontal margin exists.
10. As a user requesting bold or unconventional typography, color choices, or line-hugging compositions, I want `LINE_CROSSES_TEXT` to report as a non-blocking `warning` and want zero mechanical aesthetic bans in `check`, so that intentional design deviations are never blocked by rigid rules.
11. As a user editing text multiple times or dragging SVG elements in the `Workbench` before clicking "修改本页" or "提交整套修改", I want both Antigravity `wait` wakeups and DSH `state` task payloads to include a structured net `human_changes` summary relative to the latest `model` revision, so that the agent immediately sees what I changed without re-diffing revisions manually.
12. As a user dragging an element twice in the browser (`0 → +40 → +74`) before submitting a page task, I want `human_changes` to report the single net delta rather than noisy intermediate steps, so that agent context stays concise.
13. As a user swapping an image asset in the `Workbench` alongside writing an annotation, I want `human_changes` to surface the swapped image `element_id` and SHA-256 change alongside text and transform changes, so that the agent respects `Asset Guard` cleanly.
14. As a model author starting a custom deck without a pre-built `Theme`, I want `Deck Blueprint` guidance to prompt setting 3–5 concise style leading words and locking repeating `Golden Layout` skeletons before splitting work across parallel subagents, so that chapters share consistent typography, color discipline, and transition framing.
15. As a model author adding axis ticks or page-number chrome alongside protected diagram nodes, I want positive documentation clarifying the exact scope of `chrome`, `axis-tick`, and `update-copy`, so that protected explanatory labels go through explicit user confirmation instead of misusing `axis-tick`.
16. As a maintainer of `planners-board`, I want all documentation updates to fit inside the existing `references/` byte budget and positive-only wording checks while keeping `SKILL.md` concise, so that skill-library validation passes cleanly.

---

## Implementation Decisions

### A. Line-Exact-First Human Copy Sync
- Modify the store's human copy synchronization helper (invoked on browser save and authorized copy sync):
  - For each changed `<text>` element `(old_text, new_text, old_joined, new_joined)`:
    1. Search `title` for an exact stripped match before falling back to substring replacement.
    2. Split `content` into lines (`\n`) and match in priority order: exact multi-line block match for `old_joined`, exact single-line match (`line.strip() == old.strip()` or normalized whitespace equality), and only if no full line/block matches, fall back to a single substring replacement.
  - Perform exact-line matching first when applying deletions (`deleted_texts`) as well, avoiding accidental partial-line deletion inside unrelated paragraphs.

### B. User-Authorized Copy Update Seam (`update-copy`)
- Expose a new CLI subcommand `update-copy` backed by an atomic store operation:
  - **Required parameters**: project root, `--page <page_key>`, and explicit confirmation flag `--confirmed-by-user` (fail loudly with a structured error if omitted).
  - **Edit modes** (combinable in one atomic call):
    - `--title <new_title>`: replace the page's confirmed `title`.
    - `--content <new_content>`: replace the page's confirmed `content` (exact-block replacement).
    - Repeatable `--replace OLD=NEW` (exact-line-first match with same safe matching priority as Section A, supporting targeted column/point updates without re-sending the entire page block).
    - Optional `--clear-human-edit <element_id>` (repeatable) to explicitly clear stale `human_text_ledger` entries when the user authorized replacing text previously edited in the browser; untouched `human_text_ledger` entries remain intact by default.
  - Persist updates atomically to both the project content ledger (`page_content.json` equivalent) and the store page `input` metadata so `Text Guard` and future resets stay consistent.
- **Preservation of `ADR-0002`**: Do NOT add new unrestricted `Text Guard` exempt roles; diagram annotations and explanatory labels introduced during authoring follow `update-copy --confirmed-by-user` upon user approval, while `chrome` remains for page chrome/headers/footers and `axis-tick` remains for numeric/axis scales.

### C. Post-Init Asset Management (`asset add` / `asset list`)
- Expose a new `asset` CLI subcommand group with two sub-actions:
  - **`asset add <file>`**:
    - Copies a local raster/vector image file into the project's normalized source asset directory (generating a clean slug filename or preserving basename cleanly without escaping project root).
    - Computes SHA-256, image pixel width/height (`width_px`, `height_px`), and `aspect_ratio`.
    - Accepts optional `--id <asset_id>` (auto-derived from filename slug if omitted; updates existing entry cleanly when `--id` or normalized filename matches an explicit replacement such as replacing a re-exported graphic), optional `--alt`, and repeatable `--page <page_key>` to append the `asset_id` to those pages' `source_assets`.
    - Returns structured JSON receipt containing `asset_id`, `normalized_path`, `width_px`, `height_px`, `aspect_ratio`, and safe `slice` ratio bounds.
  - **`asset list`**:
    - Reads the project source asset manifest and emits structured JSON listing every registered asset with `asset_id`, `normalized_path`, `width_px`, `height_px`, `aspect_ratio`, `safe_slice_aspect_range` (`[round(ar / 1.5, 3), round(ar * 1.5, 3)]`), `safe_meet_aspect_range`, and which pages reference it.

### D. Read-Only Lint Mode & Calibrated Non-Blocking Line Checks
- **Read-only `check --lint-only`**:
  - Add `--lint-only` flag to `check`: inspects working slide SVG files directly against the current read-only baseline (`page_content` and latest head ledgers) without acquiring store write locks, creating revisions, updating `head.json`, mutating preview artifacts, or starting headless Chromium.
  - Returns the same top-level `ok`, `status`, and per-page `validation` + `copy_audit` + `asset_guard` structure as full `check`, with `committed_pages: []` and `lint_only: true`, enabling safe concurrent invocation across parallel subagents.
- **Calibrated Text Width & Non-Blocking `LINE_CROSSES_TEXT`**:
  - Refine `estimate_text_width` to differentiate narrow punctuation/spaces (` `, `·`, `（`, `）`, `：`, `-`, `.`) and mixed ASCII tokens inside `PingFang SC` / CJK strings instead of uniformly inflating every narrow character as wide glyph width.
  - Downgrade `LINE_CROSSES_TEXT` issue severity in the SVG checker from `error` to `warning`, keeping `status: "pass"` and exit code `0` so visual close-proximity layouts or intentional line accents remain unblocked while still visible for visual inspection.
  - Keep hard `error` gating exclusively for structural/integrity violations: invalid SVG XML, missing/broken image hrefs, `Text Guard` / `Asset Guard` violations, invalid `font-weight`, generic CSS fonts, `<filter>`/`<marker>`, and text-over-text overlap (`TEXT_OVERLAP`). Add **zero** aesthetic bans (no banned-color rules, no card-border bans, no thin-rect bans) to mechanical checks.

### E. Dual-Host Net `human_changes` Summary
- Add a pure helper comparing two SVG revisions (plus asset ledgers) to compute net changes between the **baseline anchor** (the latest revision authored by `"model"`, or initial baseline if none) and the **target revision** (current head revision at task submission / state query):
  - `text_edits`: `[{"element_id", "before", "after"}]` for `<text>` elements whose joined text changed.
  - `deleted_text`: `[{"element_id", "before"}]` for non-empty `<text>` elements removed since the anchor revision.
  - `transform_changes`: `[{"element_id", "tag", "before_transform", "after_transform"}]` for elements whose `transform` attribute was added or modified by browser drag/resize.
  - `asset_swaps`: `[{"element_id", "before_sha256", "after_sha256"}]` for `<image>` elements whose frozen asset hash changed.
  - `has_changes`: boolean summary (`true` if any of the four lists is non-empty).
- **Trimmed payload shape** attached to each page inside `task.pages[page_key]` on both `state` (pending tasks list) and `wait` (`event == "task"` output):
  ```json
  "human_changes": {
    "base_revision": "r_prev_model",
    "target_revision": "r_current_human",
    "has_changes": true,
    "text_edits": [
      { "element_id": "title", "before": "旧标题", "after": "新标题" }
    ],
    "deleted_text": [],
    "transform_changes": [
      { "element_id": "p2_q_body", "tag": "text", "before_transform": "", "after_transform": "translate(0, 74)" }
    ],
    "asset_swaps": []
  }
  ```
- Compute `human_changes` consistently in the store projection layer consumed by both `state` and `wait` so Antigravity wakeups and DSH sidebar polling observe identical task payloads per `ADR-0007`.

### F. Minimal Positive-Wording Documentation Sync
- Update CLI table in skill entry (`SKILL.md`) to include `update-copy` and `asset`, plus `--lint-only` on `check`.
- Add concise, positive-framed guidance to references (`design_craft.md` & `workflow.md`) strictly within the existing 15 KB `references/` budget and zero-prohibition hygiene rule:
  - During `Deck Blueprint` on custom projects without a preset `Theme`, establish 3–5 concrete style leading words (covering palette restraint, surface framing, typographic hierarchy, and photo rhythm) as the design yardstick.
  - Before dispatching parallel subagents across chapters/sections, lock one `Golden Layout` specification for each repeating slide archetype (such as act prologues or comparison spreads).
  - Clarify positively that `chrome` applies to pagination/chrome headers/footers, `axis-tick` applies to numeric/axis ticks, and user-approved diagram labels or copy changes update confirmed baselines cleanly through `update-copy --confirmed-by-user`.

---

## Testing Decisions

- **Primary Seam**: Test external observable behavior at **one existing high-level seam — the Unified CLI & Store Seam** (`board` CLI commands, stdout JSON & exit codes, working SVG linting output, store `state` / `wait` payloads, and `page_content` synchronization) alongside the existing **Docs/Hygiene & Skill Library Validation Gate**. No new test seams or mocks are required beyond temporary project directories used by existing suites.
- **Concrete Behavior-Focused Verification**:
  1. **Browser copy-sync regression**: Saving a browser edit on a short heading that matches a substring inside an earlier paragraph updates only the exact heading line in baseline content, preserving the earlier paragraph intact so subsequent `check` passes `Text Guard`. Multi-line `<tspan>` edits round-trip cleanly too.
  2. **`update-copy` guard & isolation**: Calling `update-copy` without `--confirmed-by-user` fails with non-zero exit code; calling it with `--confirmed-by-user` atomically updates both content ledger and head input so subsequent `check` passes, while preserving untouched `human_text_ledger` entries from concurrent browser edits on other elements.
  3. **`asset add` & `asset list` round-trip**: Adding a new image after `init` copies the file into normalized source assets, updates the manifest with accurate pixel size/ratio/safe `slice` bounds, binds `--page` `source_assets` cleanly, replaces cleanly when `--id` matches, and surfaces accurate bounds via `asset list`.
  4. **`check --lint-only` non-mutation & non-blocking `LINE_CROSSES_TEXT`**: Running `check --lint-only` on dirty working SVGs returns full validation diagnostics (`errors`, `warnings`, `copy_audit`) while leaving store revision hashes, `head.json`, and preview files completely unchanged (verified by SHA-256 snapshot before/after). Mixed CJK + parenthetical ASCII strings with visible horizontal clearance no longer trigger false intersections, and intentional line-crossing cases emit `LINE_CROSSES_TEXT` as `warning` with `status: "pass"` and exit code `0`.
  5. **Dual-host net `human_changes` parity**: Simulating an initial `model` commit, two consecutive browser text edits (`A → B → C`), a two-step browser drag (`translate(0, 20)` → `translate(0, 74)`), and task submission yields identical net `human_changes` (`before: A, after: C`, net `translate(0, 74)`) in both `board state` pending tasks and `board wait` wakeup JSON output.
  6. **Docs/Hygiene & Library Gate**: Existing skill unit test discovery, docs budget (15 KB `references/`) & positive-wording hygiene tests, and `validate_library.py` all pass with zero hard errors.
- **Prior Art**: Existing `test_board_core.py`, `test_check.py`, `test_wait.py`, and `test_docs_hygiene.py` suites inside `planners-board/scripts/test/`.

---

## Out of Scope

- Deck-wide chrome/watermark/pagination CLI (`board chrome`) — low-frequency operation; handle directly in SVGs when needed.
- Standalone delivery folder packaging CLI (`board pack`) — low-frequency operation; explicit copy/export covers it.
- Adding mechanical aesthetic bans (banned colors, card-box bans, thin-rect bans) to `check_svg.py` — aesthetic discipline lives in style leading words and visual review so human-requested overrides are never rejected.
- Adding a mandatory full-repo image inventory pre-flight step or banning visual theme exploration on existing decks.
- Adding new exempt `data-role` values to `Text Guard` (upholding `ADR-0002`).
- Creating new ADRs or adding new terminology to `GLOSSARY.md`.

---

## Further Notes

- **Hygiene Constraints**: Keep total `references/` size under 15 KB and ensure zero prohibitive wording violations when editing `SKILL.md`, `design_craft.md`, and `workflow.md`.
- **Publishing Discipline**: Run full `planners-board` `unittest` suite and `validate_library.py` before syncing local Codex/Antigravity runtimes via `publish_skills.py --target all`; confirm with the user whether to also push the updated skill to the private GitHub repository `thePlannerIvan/planners-board`.

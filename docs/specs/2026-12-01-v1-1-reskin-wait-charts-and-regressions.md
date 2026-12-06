# Planner's Board v1.1 Spec: Instant Reskin, Session Lease Wakeup, Curated Charts, and Targeted Regressions

- **Status**: ready-for-agent
- **Related Glossary**: [GLOSSARY.md](../../GLOSSARY.md)
- **Related ADRs**: [ADR-0006](../adr/0006-instant-theme-reskin-and-deferred-visual-audit.md), [ADR-0007](../adr/0007-board-scoped-session-lease-for-antigravity-wakeup.md), [ADR-0008](../adr/0008-curated-chart-presets-over-raw-vegalite.md)

---

## Problem Statement

1. **Slow, LLM-gated theme switching & half-synced slot geometry**: Selecting a new `Theme` in the `Workbench` currently stages a feedback task that waits for the model to run `template apply`. Even then, swapping `:root` CSS variables alone leaves `surface-mode`-driven `Visual Slot` geometry (such as wireframe ellipses vs Bento pills, bar corner radii, and dark-theme grid opacity) out of sync until slots are recompiled. At the same time, purely deterministic reskinning cannot catch subtle cross-theme visual clashes (such as white-background screenshots on a dark canvas).
2. **Broken submit-to-wakeup loop in Antigravity**: While the DSH sidebar host wakes the active conversation via `postMessage`, clicking "修改本页", "提交整套修改", or export in the standalone local host (Antigravity) only saves the task to disk and asks the human to switch back and notify the model manually.
3. **Narrow chart preset coverage**: Although the `chart` `Slot Adapter` already bundles full Vega-Lite, it only exposes `ranked-bar` and `line`, forcing the model back into high-variance hand-written SVG for stacked bars, grouped comparisons, and 2×2 strategic quadrants.
4. **Missing targeted edge-case regression coverage**: Six high-risk edge behaviors verified in the predecessor skill (PPTX arc/transform/image/generic-font boundaries, unreplayable conflict draft preservation, background page add/delete live sync, and multiline `<tspan>` editing round-trips) lack automated regression tests in `planners-board`.
5. **Undocumented existing capabilities**: Four existing CLI subcommands (`add-page`, `delete-page`, `get`, `commit`) and the existing `line` chart preset are absent from the skill entry and reference pointers, reducing model discoverability.

---

## Solution

Deliver a cohesive v1.1 upgrade to `planners-board` that keeps `Workbench` interactions instant, keeps the `Slot Adapter` interface narrow and deterministic, and aligns Antigravity and DSH sidebar parity:

1. **`Instant Reskin` + `Deferred Visual Audit`**: Clicking a `Theme` in the `Workbench` executes zero-LLM deterministic reskinning across all pages—updating `:root` `Surface Grammar` tokens, automatically recompiling clean (hash-matching) `Visual Slot` fragments from mirrored `Slot Spec` records, protecting locally modified (dirty) slots, and committing a restorable revision snapshot. Every reskin silently sets a pending `Deferred Visual Audit` flag in the store with zero extra UI buttons or banners; the audit merges automatically into the user's next regular page or deck modification task so the model inspects the overview preview and polishes any affected pages.
2. **Board-scoped `Session Lease` + `wait` Wakeup**: Add a `wait` subcommand and single-project `Session Lease` (with 3-second heartbeat, exclusive takeover, and DSH sidebar preemption) inside `planners-board`, plus a minimal connection status dot in the `Workbench` top bar, so submitting from Chrome in Antigravity wakes the active conversation automatically just like DSH sidebar.
3. **Curated Chart Presets (`stacked-bar`, `grouped-bar`, `quadrant`)**: Extend the narrow `chart` `Slot Adapter` interface from 2 to 5 high-frequency commercial chart presets while preserving `var(--token)` theming, `Direct Labeling`, `axis-tick` `Text Guard` annotations, and `LAYOUT_ASPECT_MISMATCH` readability enforcement.
4. **Targeted Regression Hardening & Doc Sync**: Port and verify the 6 confirmed edge regressions across the existing CLI/Store and browser Workbench seams, and document all CLI subcommands and all 5 chart kinds concisely within existing budget and positive-wording gates.

---

## User Stories

1. As a user reviewing a `Board / Canvas` in the `Workbench`, I want clicking a `Theme` card to restyle all pages immediately with zero LLM wait time, so that I can compare `editorial-wireframe`, `soft-bento`, and `dark-cockpit` interactively in sub-second time.
2. As a user switching `Theme` across different `Surface Grammar` modes, I want both hand-written cards and clean `diagram` / `chart` `Visual Slot` graphics to update their geometry (such as wireframe ellipses turning into Bento pills and bar corner radii adapting), so that the whole deck looks visually unified rather than half-skinned.
3. As a user who manually edited text or shapes inside a `Visual Slot` on the canvas, I want `Instant Reskin` to detect the dirty hash, skip overwriting my local edit, and report the protected slot in the receipt, so that my manual craft is never silently clobbered.
4. As a user inspecting a protected dirty slot after switching `Theme`, I want an explicit action to force-recompile that slot under the current `Theme` when I actually want the new geometry, so that I stay in control of the overwrite boundary.
5. As a user experimenting with themes in the `Workbench`, I want every `Instant Reskin` to create a restorable revision snapshot in the store, so that I can undo or revert to any previous look in one click.
6. As a user who wants a structural reorganization of a page, I want selecting a `Golden Layout` to still stage and submit a modification task to the model, so that layout changes never delete arguments, evidence, or copy.
7. As a user finished trying themes in the `Workbench`, I want no extra "ask model to audit theme" button or nagging prompt cluttering the UI, so that my workflow stays focused on editing and submitting normal tasks.
8. As a model waking up for the user's next "修改本页" or "提交整套修改" task after one or more `Instant Reskin` actions, I want the store state to surface a pending `Deferred Visual Audit` record (original theme, target theme, and any skipped dirty slots), so that I run `check`, inspect the overview PNG, polish any cross-theme visual clashes (such as white-background images on a dark theme), and clear the audit flag.
9. As an Antigravity user opening the `Workbench` in Chrome, I want the active conversation to mount a background `wait` listener holding an exclusive `Session Lease`, so that clicking "修改本页", "提交整套修改", or export in the browser wakes my Antigravity conversation automatically.
10. As a user looking at the `Workbench` top bar, I want a compact connection status indicator showing whether an Antigravity conversation is live-connected (with short session ID) or offline (falling back to local pending tasks), so that I always know whether submitting will auto-wake the agent.
11. As a user opening a second Antigravity conversation or switching to the DSH sidebar on the same project, I want the new session or sidebar to take over the `Session Lease` cleanly and cause the stale `wait` listener to exit as `superseded`, so that old sessions never hijack new tasks.
12. As a model author building comparison or portfolio slides, I want to specify `stacked-bar`, `grouped-bar`, or `quadrant` in a compact `Slot Spec`, so that Vega-Lite handles stacking math, grouped bar offsets, quadrant crosshairs, and label spacing without hand-coded SVG coordinate math.
13. As a model author switching themes on a slide with `stacked-bar`, `grouped-bar`, or `quadrant` charts, I want all series colors, direct labels, grid opacities, and card strokes to follow `Surface Grammar` tokens and `Text Guard` `axis-tick` rules automatically, so that charts match hand-drawn SVG and survive `check` cleanly.
14. As a model author whose `stacked-bar`, `grouped-bar`, or `quadrant` chart overflows its readability floor, I want `LAYOUT_ASPECT_MISMATCH` diagnostics to fail loudly with actionable box/direction hints, so that I never ship microscopic unreadable labels.
15. As a model author reading `planners-board` instructions mid-project, I want concise pointers to `add-page`, `delete-page`, `get`, `commit`, `wait`, and all 5 chart kinds, so that I can add/remove pages or pick the right chart slot without guessing CLI commands.
16. As a user exporting a deck with elliptical arcs, nested transforms, 1px borders, or cropped/fitted images to PPTX, I want the converter to render accurate arc geometry, preserve `meet|slice` ratios, keep 1px strokes crisp, and reject generic CSS font families before writing a broken typeface, so that exported PowerPoint files match the canvas.
17. As a user editing a page concurrently when another process deletes the element I was typing into, I want the `Workbench` conflict handler to preserve my unsent text in the draft/recovery UI instead of silently dropping it, so that my work is never lost.
18. As a user whose background agent calls `add-page` or `delete-page` while my `Workbench` is open, I want the page rail and canvas to live-sync cleanly without crashing or wiping my current page draft, so that human-agent co-editing stays fluid.
19. As a user double-clicking a multi-line `<text>` in the `Workbench` and pressing `Shift+Enter` to add or remove lines, I want the saved `<tspan>` structure to survive `Text Guard` normalization and PPTX/PDF export intact, so that inline multi-line copy edits never trigger false guard errors or broken exports.

---

## Implementation Decisions

### A. `Instant Reskin` & `Deferred Visual Audit`
- **Expose browser-callable theme application**: Add a browser-permitted store/command operation (`apply_theme`) backed by the existing deterministic template verification and token reskinning pipeline (excluded from `model_only_routes` in the backend manifest). Keep `Golden Layout` selection exclusively on the model task path (`feedback`).
- **Mirror `Slot Spec` for cross-mode recompilation**: Whenever a `Visual Slot` is compiled, mirror its input `Slot Spec` and options (`engine`, `mode`, `spec`) inside internal project state keyed by `(page_key, slot_id)`. During `Instant Reskin`, after updating `:root` tokens on every page, scan each page's `<g data-slot-id="...">` elements:
  - If the element's current inner hash matches `data-slot-hash` (clean) and a mirrored `Slot Spec` exists, recompile the fragment under the target `Theme` and replace it in-place (preserving `var(--radius)` / `var(--stroke-width)` usage where CSS-expressible).
  - If the hash differs (dirty), leave the fragment untouched and record `page_key/slot_id` in `dirty_slots_protected`.
  - Support an explicit force flag on explicit user request to recompile a dirty slot under the active `Theme` and refresh its `data-slot-hash`.
- **Atomic revision snapshot & undo**: Reskinning clean working slides commits a new immutable revision per affected page (and records the reskin receipt) so the `Workbench` version history dropdown and restore flow can revert cleanly.
- **Silent `Deferred Visual Audit` state shape (validated from prototype & grilling)**:
  - No dedicated audit button or banner in the `Workbench` UI.
  - Every `Instant Reskin` sets/updates a pending audit record in store state; the model reads it from `state`, clears it upon resolving the next task (or explicitly acknowledging clean overview):
  ```json
  {
    "theme_visual_audit": {
      "pending": true,
      "from_theme": "editorial-wireframe",
      "to_theme": "dark-cockpit",
      "reskinned_at": "2026-12-01T19:30:00Z",
      "dirty_slots_protected": ["p04/edge_flow"]
    }
  }
  ```
- **Reskin command receipt shape (trimmed from validated prototype)**:
  ```json
  {
    "ok": true,
    "theme_id": "soft-bento",
    "llm_calls": 0,
    "elapsed_ms": 250,
    "reskinned_pages": ["p01", "p02", "p03"],
    "recompiled_slots": ["p02/arch_hub", "p03/roi_chart"],
    "dirty_slots_protected": ["p04/edge_flow"]
  }
  ```

### B. Board-Scoped `Session Lease` & Antigravity `wait` Wakeup
- **Keep encapsulated in `planners-board`**: Implement the lease and listener entirely inside `planners-board` without modifying `planners-review-core` or `planners-ppt-hell`.
- **Lease contract**: Maintain a single-project `Session Lease` record inside internal store state with `session_id` (defaulting to `ANTIGRAVITY_CONVERSATION_ID` when present), random `bind_token`, `runtime` (`antigravity` | `dsh` | `local`), `owner_pid`, `waiter` boolean, `acquired_at`, `expires_at`, and `superseded_by`.
  ```json
  {
    "session_id": "37d96c93",
    "bind_token": "tok_...",
    "runtime": "antigravity",
    "waiter": true,
    "expires_at": "2026-12-01T19:35:30Z",
    "superseded_by": null
  }
  ```
- **Unified `wait` CLI subcommand**:
  - Acquires or renews the project `Session Lease`, starts a 3-second heartbeat, and polls pending tasks / export wakeups created after listen start (or already queued for the session).
  - Emits one structured JSON payload to stdout and exits `0` on `event`: `"task"` (includes task ID, pages, feedback, `theme_visual_audit` context), `"export"` (includes snapshot path & format), `"superseded"` (another session or DSH sidebar took over), or `"timeout"` (bounded wait expired cleanly).
  - Releases waiter online flag cleanly on `SIGTERM` / `SIGINT` or normal delivery.
- **DSH sidebar preemption & Workbench indicator**:
  - Calling `review --surface-only` (DSH sidebar mode) acquires the lease with `waiter: false`, cleanly superseding any stale Antigravity `wait` process.
  - `Workbench` polls/reads lease status passively and displays a minimal top-bar status pill: active connected session short ID when a waiter is online, or offline fallback indicator when no waiter is attached (preserving the existing local-inbox fallback text on submit).

### C. Curated Chart Presets (`stacked-bar`, `grouped-bar`, `quadrant`)
- Retain the narrow preset `Slot Adapter` interface (no raw Vega-Lite passthrough). All 3 new presets compile via the existing bundled Vega-Lite kernel, inherit `Surface Grammar` CSS variables (`--accent`, `--line-soft`, `--surface`, `--ink`, `--ink-2`, `--ink-3`, `--font-sans`, `--font-num`, `--radius`), emit `data-role="axis-tick"` on axis ticks, strip zero-area ghost paths / `<marker>` / `<filter>`, support optional `verdictRail`, and enforce `LAYOUT_ASPECT_MISMATCH`.
- **Minimal `Slot Spec` contracts**:
  - **`stacked-bar`**: `{ "slot_id", "engine": "chart", "kind": "stacked-bar", "box", "normalized": bool, "unit", "xTitle", "yTitle", "highlight": series_name, "data": [{"category", "series", "value"}] }` — supports absolute stacking or 100% normalized composition (`normalized: true`), highlighting the target series in `var(--accent)` with segment/total direct labels.
  - **`grouped-bar`**: `{ "slot_id", "engine": "chart", "kind": "grouped-bar", "box", "unit", "yTitle", "highlight": series_name, "data": [{"category", "series", "value"}] }` — side-by-side multi-series comparison with focus series in `var(--accent)` and direct end/top value labels.
  - **`quadrant`**: `{ "slot_id", "engine": "chart", "kind": "quadrant", "box", "xTitle", "yTitle", "xMid", "yMid", "quadrantLabels": [q1..q4], "data": [{"label", "x", "y", "size"?, "highlight"?}] }` — 2×2 strategic positioning scatter with crosshair midlines (`xMid`/`yMid` or auto-median), optional bubble sizing, target-quadrant subtle tint, and direct point labels.

### D. Targeted Regression Hardening (6 Confirmed Cases)
1. **PPTX Converter Geometry & Font Integrity**:
   - Elliptical arc (`A` command) and nested `transform` composition order;
   - `<image preserveAspectRatio="meet|slice">` aspect preservation and crop bounds in PPTX export;
   - `1px` stroke width fidelity without extra scaling, plus strict rejection of generic CSS font families (such as `sans-serif`) with actionable element diagnostics instead of writing fallback typefaces.
2. **Workbench Extreme Concurrency**:
   - Unreplayable conflict recovery when a peer/model revision removes an element the user has unsent edits on—must preserve user input in recovery draft rather than dropping it;
   - Live host reload when background `add-page` or `delete-page` changes page membership/order—must update the rail cleanly without throwing or discarding draft state.
3. **Multiline `<tspan>` Round-Trip**:
   - Double-clicking multiline text in `Workbench` and adding/removing lines with `Shift+Enter` must round-trip cleanly through store save, `Text Guard` normalization, and export.

### E. Skill Documentation & Hygiene Sync
- Update `SKILL.md` and `references/workflow.md` to surface `add-page`, `delete-page`, `get`, `commit`, `wait`, `Instant Reskin`, and `Deferred Visual Audit` cleanly without violating the line/size budgets or positive-only wording rule.
- Update `references/slots.md` to document all 5 chart kinds (`ranked-bar`, `line`, `stacked-bar`, `grouped-bar`, `quadrant`) with concise `Slot Spec` examples.
- Keep `references/` total size within the 15 KB budget, keep zero prohibitive wording, and update documentation/hygiene tests to assert the new ADRs (`0006`–`0008`), new glossary terms, and all CLI subcommands.

---

## Testing Decisions

- **Philosophy**: Test observable external behavior at the highest realistic seams (CLI stdout JSON + exit codes, committed SVG/PNG/PPTX files, and real browser DOM/Store round-trips over HTTP and mocked `postMessage` bridge). Never test internal helper functions or private state layouts directly.
- **Two Existing High-Level Seams (no new test seams required)**:
  1. **Unified CLI & Store Seam (`board` CLI / `store` / `slot` / `export` / `wait`)**
     - *Covers*: `Instant Reskin` + clean slot auto-recompile + dirty slot protection + force-recompile + `Deferred Visual Audit` pending/clear lifecycle; `Session Lease` acquire, 3s heartbeat renewal, task/export delivery, `superseded` takeover by a new waiter or `--surface-only`, and clean signal exit; all 5 chart presets (`ranked-bar`, `line`, `stacked-bar`, `grouped-bar`, `quadrant`) across all 3 themes + `LAYOUT_ASPECT_MISMATCH`; and the 3 PPTX converter edge regressions (arcs/transforms, `meet|slice` images, 1px stroke + generic-font rejection).
     - *Prior art*: existing board core, template, slot, check, and export test suites in `planners-board`.
  2. **Real Browser + Dual-Host Workbench Seam (`Workbench` UI over local HTTP host & DSH `postMessage` bridge)**
     - *Covers*: Clicking a `Theme` in the browser executes zero-LLM `Instant Reskin`, updates canvas/rail immediately, supports undo/restore, protects dirty slots, and shows zero extra audit button/banner; top-bar `Session Lease` status indicator reflects connected vs offline state and delivers submit wakeups to `wait`; unreplayable conflict preserves unsent user text; background `add-page`/`delete-page` reloads cleanly; and multiline `<tspan>` `Shift+Enter` edits save and pass `Text Guard`.
     - *Prior art*: existing real-host and DSH-bridge Playwright browser tests in `planners-board` and bug-regression browser tests in `planners-ppt-hell`.
- **Hygiene & Library Gates**: Every change must continue passing the docs/hygiene suite (extended for ADRs `0006`–`0008`, new glossary terms, and 15 KB / positive-wording limits), skill static lint, and skill-library validation.

---

## Out of Scope

- Adding peer skill pointers (`slide-copy`, `planners-method-wiki`) into `planners-board` (input copy is treated as already authored before entering the board).
- Expanding `design_craft` with the 9 topological archetypes from `planners-ppt-hell`.
- Exposing a raw Vega-Lite JSON escape hatch in the `chart` `Slot Adapter`.
- Modifying `planners-review-core` shared runtime or `planners-ppt-hell`.
- Deterministic auto-relayout when switching `Golden Layout` (layout changes stay model-driven).
- Adding any dedicated UI button or banner for `Deferred Visual Audit`.
- Removing `disable-model-invocation: true` (skill stays user-invoked until real-project validation is complete).

---

## Further Notes

- **Prototype Validation**: A standalone throwaway HTTP prototype built against `planners-board`'s live `tokens.css`, `svg_style_inline`, and `slot_diagram` / `slot_chart` bundles confirmed sub-second zero-LLM theme switching (~250 ms across 4 pages with 3 live slots), clean `ellipse → pill` and bar radius reskinning, and `data-slot-hash` dirty protection. That scratch server can be stopped once implementation begins.
- **Publish Discipline**: Keep all implementation and tests inside `02-skills-library/03-design-delivery/planners-board/` during local testing; defer library publishing/syncing until real-project validation passes and the user approves.

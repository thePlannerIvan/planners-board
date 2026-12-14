# Planner's Board v2.0 Spec: Thin Core Gate, Asymmetric Text Guard, Decoupled Themes & Layouts, and Agent Ergonomics

- **Status**: ready-for-agent
- **Related Glossary**: [GLOSSARY.md](../../GLOSSARY.md)
- **Related ADRs**: [ADR-0001](../adr/0001-svg-ir-and-pluggable-visual-slots.md), [ADR-0002](../adr/0002-text-guard-and-unlocked-layout-geometry.md), [ADR-0003](../adr/0003-surface-grammar-tokens-for-cross-engine-styling.md), [ADR-0006](../adr/0006-instant-theme-reskin-and-deferred-visual-audit.md), [ADR-0008](../adr/0008-curated-chart-presets-over-raw-vegalite.md), [ADR-0010](../adr/0010-thin-core-gate-and-visual-qa-boundary.md), [ADR-0011](../adr/0011-asymmetric-text-guard-and-ledger-overlay.md), [ADR-0012](../adr/0012-decoupled-themes-shared-layouts-and-token-driven-slots.md)

---

## Problem Statement

1. **Local case-specific heuristics and fake-browser geometry have bloated the global validation `Gate`**: Over successive deck iterations, the static SVG validator accumulated personal watermark strings, hardcoded 16:9 coordinate bands, light-gray hex whitelists, dark-mode hero-number misclassifications, unscaled absolute font/margin floors, aesthetic emoji bans, and hundreds of lines of approximate Python collision/overflow heuristics—even though every verification pass already renders real headless Chromium PNGs for multimodal `Visual QA`. Meanwhile, photo-overlaid white text fails a photo-blind single-point contrast check, `axis-tick` labels lack contrast exemption, and global syntax bans block explicit image-fallback slots from ever reaching the PPTX converter.
2. **Rigid copy synchronization and hidden lock heuristics create friction without strengthening trust**: Reverse-patching browser SVG edits back into raw Markdown manuscripts via regex corrupts surrounding paragraphs or appends orphan lines; hard-blocking every short structural label added to diagrams triggers repeated interruptions or encourages abusing `chrome` tags; hidden scanning of unrelated pending tasks silently enables whole-page character-frequency locks; duplicate copy-comparison implementations diverge across guard, audit, and snapshot paths; and any unrelated browser edit after task submission triggers `stale_task` failures.
3. **Brittle built-in document parsing duplicates upstream skills and silently drops content**: Built-in arbitrary Markdown heading splitters silently discard preambles, non-whitelisted subheadings, and asset lists, while built-in Word XML flattening destroys tables and duplicates dedicated document-unpacking skills available in the agent ecosystem.
4. **Coupled theme/layout bundles and hardcoded adapter switches violate `Thin Core, Rich Data`**: Identical theme-agnostic `Golden Layout` SVGs are duplicated three times across theme folders alongside 18 checked-in static JPEG previews and Playwright/PIL thumbnail pipelines. At the same time, `diagram` and `chart` `Slot Adapter`s hardcode 14 theme-mode branches (leaving declared modes broken and ignoring `--density-default`), carry an out-of-box sidebar card widget (`verdictRail`) inside the chart engine that breaks slot boundaries and dirty-hash isolation, and silently drop unknown or mode-unsupported `Slot Spec` keys.
5. **Latent runtime, export, and handoff defects degrade reliability**: The local wakeup waiter re-hashes historical revisions and disk images every 150 ms while risking missed tasks submitted between launch and attach; net human-change summaries omit browser color, font-size, font-weight, and image-resize edits; PPTX conversion maps CSS `red` to a custom crimson, rejects `data:` URI images accepted by validation, and ignores converter changes when reusing cached exports; quoted `url('#id')` references break during inline isolation; browser multiline spacing diverges from server persistence; and dead pre-`Instant Reskin` staging code remains woven through the `Workbench`.

---

## Solution

Deliver a unified v2.0 architecture cleanup grounded in **Thin Core, Rich Data** and **Agent-First Ergonomics** (per `ADR-0010`, `ADR-0011`, and `ADR-0012`):

1. **Thin Core `Gate` Preserving Native PPTX Editability & Clean WCAG Contrast**: Keep deterministic safety, integrity, concrete-font, and native DrawingML editability invariants inside daily `check` so every page stays 100% natively editable in PowerPoint from Round 1, while honoring explicit `data-slot-export="image"` opt-in fallback subtrees and declarative `data-slot-export="native"` chart output. Retain linearized WCAG 2.1 contrast with all personal/local hacks removed, `axis-tick` exempted, and text-over-image downgraded to non-blocking `warning`. Retire all approximate Python spatial collision/overflow/margin/emoji/unscaled-floor rules in favor of Chromium PNG `Visual QA`.
2. **Strict Declarative Intake**: Narrow project initialization to governed upstream `by-page.md` (retaining full `fact-audit/2.0.0` verification and direct manifestless relative-image containment/non-empty validation after retiring `doc-assets/1`), structured `pages.json`, flat image folders, and quick `--title` creation. Remove arbitrary plain-Markdown splitting and all built-in `.docx` parsing so agents prepare messy briefs directly and delegate Word extraction to dedicated upstream `/docx` tooling.
3. **Asymmetric `Text Guard` & Ledger Overlay**: Consolidate copy verification into one authoritative implementation that hard-blocks overwriting/resurrecting browser edits and hard-blocks omitting or altering confirmed baseline text, while surfacing purely additive non-exempt text transparently as an `added_text` `warning` governed by prompt discipline and human review. Retire reverse Markdown regex patching and hidden layout-freeze inference; narrow `stale_task` to conflicts on authorized target elements; simplify task resolution and decouple wake events from embedded prompt directives.
4. **Decoupled `Theme` Assets, Shared `Golden Layout` Library & Pure Token-Driven Slots**: Separate pure `Theme` directories (`tokens.css` + `SPEC.md` + manifest, renamed to `theme` CLI with explicit `audit-done`) from a single shared declarative `Golden Layout` library; retire all 18 static JPEG previews and thumbnail build pipelines in favor of live vector preview rendering in `Workbench`; move all slot geometry styling parameters into `Surface Grammar` CSS tokens to eliminate hardcoded mode branches; hard-retire `verdictRail`; tighten `diagram` and `chart` `Slot Spec` contracts with explicit error reporting on invalid keys.
5. **End-to-End Correctness & Performance Hardening**: Fix waiter polling amplification and startup missed-event races, expand net human-change summaries to include typography/color/image-size edits, unify CSS color and quoted `url(#id)` handling across check/inline/export, support `data:` URI images and converter-hash cache invalidation in PPTX export, align multiline text spacing and inline-style editing between browser and store, and purge dead staging/legacy code across store and `Workbench`.

---

## User Stories

### A. Thin Core `Gate` & Native PPTX Editability (`ADR-0010`)

1. As a deck author who values editable PowerPoint output, I want daily `check` to keep blocking DrawingML-incompatible syntax (`<filter>`, `<marker>`, `<mask>`, non-axis transforms, generic first fonts, invalid font weights) on ordinary canvas elements, so that every page remains 100% natively editable in PPTX from Round 1 without late-stage export surprises.
2. As an agent embedding an intentionally rasterized complex `Visual Slot`, I want elements explicitly marked `data-slot-export="image"` to pass daily `check` and export as transparent high-DPI PNGs inside PPTX while surrounding copy stays natively editable, so that validation and export never contradict each other.
3. As a maintainer of the PPTX converter, I want the `chart` `Slot Adapter` to declare `data-slot-export="native"` directly on its output instead of the converter inspecting engine names, so that the export kernel stays engine-agnostic.
4. As a user designing a dark-mode hero slide with `120px` white KPI numerals, I want linearized WCAG contrast validation to treat them as real foreground text without misclassifying bright large text as a decorative watermark, so that dark-theme contrast and layout checks behave consistently.
5. As a user placing crisp white titles over a dark photograph, I want text overlapping an `<image>` element to emit a non-blocking `warning` for `Visual QA` rather than a hard error computed against a guessed white canvas, so that photo-backed slides are never falsely blocked from export.
6. As a user authoring statistical charts with muted axis scales, I want `data-role="axis-tick"` text to share the same contrast exemption as `data-role="chrome"`, so that valid charts do not trip low-contrast hard errors.
7. As an open-source user adopting `planners-board`, I want zero maintainer-specific watermark strings, hardcoded light-gray hex whitelists, or 16:9 coordinate-band exemptions inside the core validator, so that validation rules are universal across arbitrary brands and aspect ratios.
8. As an agent inspecting Chromium PNG previews during `Visual QA`, I want approximate Python rules for line-crossing, container overflow, guessed text overlap, fixed `60px` safe margins, aesthetic emoji bans, and unscaled pixel font floors retired from `check`, so that valid creative layouts are never blocked by inaccurate static heuristics.
9. As an agent fixing a `check` error, I want diagnostics to cite each offending element's stable `data-workbench-id` or `id` (and never double-report an undefined CSS variable across both `style` and expanded attributes, nor reject valid `var(--token, fallback)` expressions), so that fixes are fast and unambiguous.
10. As an agent running `check` on malformed XML or an image escaping the project root via path traversal, I want structured machine-readable errors rather than uncaught crashes or silent path escapes, so that safety boundaries remain deterministic.

### B. Strict Declarative Intake (`ADR-0010`)

11. As an agent starting a deck from messy Markdown notes, meeting transcripts, or a Word document, I want to structure the pages myself (invoking the external `/docx` skill when unpacking Word documents and embedded media) and pass a clean structured `pages.json` to `init`, so that preambles, tables, and custom subheadings are never silently dropped by rigid regex parsers.
12. As a user handing off a fact-checked `by-page.md` manuscript from `planners-bypage`, I want `init` and `sync-upstream` to continue enforcing strict `fact-audit/2.0.0` raw-byte SHA-256 verification and direct manifestless relative-image containment/non-empty validation (with `doc-assets/1` retired, Callout-excluding trailing sources, and fence-aware parsing / `Text Guard`), and to reconcile removed upstream pages cleanly out of page order, so that upstream trust and page membership stay exact.
13. As an agent initializing a board from a flat image folder or quick `--title`, I want `init` to accept a single consistent set of image extensions shared with the store and create clean minimal slides without hardcoded placeholder chrome violating checks, so that quick visual tasks start cleanly.

### C. Asymmetric `Text Guard`, Ledger Overlay & Task Semantics (`ADR-0011`)

14. As a user handing off confirmed slide copy, I want `Text Guard` to hard-block any omission, abbreviation, numeric drift, or silent typo alteration of my confirmed baseline text during layout work, so that the model can never quietly rewrite my copy.
15. As a user who edited or deleted text directly in the `Workbench`, I want `Text Guard` to hard-block any subsequent model revision that overwrites my edited element or resurrects my deleted text, so that manual browser polish is never lost.
16. As an agent drawing a diagram or structured comparison on a confirmed-copy slide, I want short structural labels added beyond the baseline (such as arrow verbs or callout indices) to be reported transparently in an `added_text` `warning` list rather than hard-blocking the commit, while prompt discipline prohibits fabricating claims or numbers and requires disclosing added labels on delivery, so that authoring stays fluid without incentivizing `chrome` tag abuse.
17. As a user reviewing a deck backed by an upstream `by-page.md`, I want frozen export snapshots to honestly flag semantic copy divergence relative to the audited manuscript even when changes originated from browser edits, without any regex script mutating the underlying manuscript file, so that fact-check provenance stays trustworthy and uncorrupted.
18. As a user who submits a modification task from the `Workbench` and then fixes an unrelated typo elsewhere on the same slide while waiting, I want the model's commit against that task to succeed unless I concurrently altered one of the task's authorized `rewrite_elements`, so that normal co-editing never fails with spurious `stale_task` errors.
19. As a user who requests a layout-only rearrangement, I want text-freezing intent to be represented by an explicit declarative `freeze_text` task attribute rather than hidden scanning across unrelated pending tasks, so that commits never fail due to surprise implicit locks.
20. As an agent resolving a finished `Workbench` task, I want `resolve` to bind each task page's current head revision automatically when explicit revision mappings are omitted, so that resolving tasks requires less boilerplate and cannot fail on stale copy-pasted hashes.
21. As an agent receiving a `Workbench` wakeup event, I want the wake payload to contain clean structured event data rather than hardcoded imperative prompt instructions, so that behavioral policy lives cleanly in the skill instructions.

### D. Decoupled `Theme` & Shared `Golden Layout`, Token-Driven Slots & Live Previews (`ADR-0012`)

22. As a designer authoring a new `Theme`, I want to write only a `tokens.css` file and concise `SPEC.md` (with zero duplicated layout SVGs, zero static JPEG previews, zero Playwright rendering, and zero JS/Python compiler edits), so that creating or tuning themes is pure Rich Data.
23. As a maintainer adding a new `Golden Layout`, I want to drop one theme-agnostic `var(--token)` SVG into the single shared layouts directory and add one metadata entry in `layouts.json` without duplicating it across themes or learning a new `layout` CLI command tree, so that layout stewardship stays lightweight and drift-free.
24. As a user browsing the `Theme` and `Golden Layout` galleries in the `Workbench`, I want thumbnails to render live as crisp vectors by pairing the shared layout SVGs with each theme's `tokens.css`, so that galleries always match the active theme accurately without checked-in JPEG assets.
25. As a user switching to `editorial-flat` or any custom `Theme`, I want `diagram` and `chart` `Slot Adapter`s to read bar corner radii, grid opacity, node stroke width, node corner radius, quadrant tint opacity, and default readability density directly from `Surface Grammar` CSS tokens (with safe fallbacks for older token files), so that `soft-bento` actually renders borderless cards when `--stroke-width: 0px` and every theme renders faithfully with zero hardcoded mode branches.
26. As a user running `Instant Reskin` in the `Workbench`, I want `Deferred Visual Audit` (`theme_visual_audit.pending`) to stay pending until the agent explicitly clears it after inspecting the reskinned deck (via `resolve --audit-done` or standalone `theme audit-done`), so that resolving an unrelated single-page task never clears the audit prematurely and chat-driven audits have a clean completion seam.
27. As an agent invoking theme management commands, I want the CLI subcommand named `theme` (`list`, `apply`, `extract`, `pack`, `verify`, `audit-done`) to match the `Theme` domain concept cleanly, while existing historical projects with legacy applied template directories still open and export without crashing.
28. As an agent authoring a chart plus a takeaway sidebar card, I want the `chart` `Slot Adapter` to render strictly inside its declared `spec.box` with `verdictRail` retired, so that I can place insight cards anywhere in native SVG and editing card copy never invalidates the chart's `data-slot-hash`.
29. As an agent authoring `diagram` and `chart` `Slot Spec`s on landscape or portrait canvases, I want default chart boxes to scale to the active canvas dimensions, `highlight` to work consistently across all 5 chart presets, multi-series Chinese line endpoint labels to reserve accurate CJK width, `diagram` node styling to use a clear two-axis (`role` + `shape`) contract without silent shape mutation, and unknown or mode-unsupported keys to fail loudly with actionable guidance documented in a concise `slots` field reference.

### E. Correctness, Performance & Hygiene Hardening

30. As an Antigravity user leaving `board wait` mounted in the background, I want polling to guard on store modification timestamps without repeatedly parsing XML or re-hashing disk images every 150 ms, and to wake immediately on unacknowledged pending tasks/exports submitted just before `wait` attached, so that background listening uses negligible CPU and never drops wakeups.
31. As an agent extracting visual preferences or respecting manual polish after a `Workbench` round, I want net `human_changes` summaries to report typography (`font-size`, `font-weight`), color (`fill`), image geometry (`x`, `y`, `width`, `height`), and `preserveAspectRatio` changes alongside text, deletion, transform, and asset-swap changes—using consistent `element_id` keys across annotations and change summaries.
32. As a user exporting a deck to PPTX or PDF, I want CSS `red` to render as standard `#FF0000`, `data:` URI images to export cleanly into PPTX, quoted `url('#id')` gradients/clipPaths to survive Workbench and PDF ID isolation, and cached PPTX exports to invalidate automatically whenever the converter changes, so that exported files match the canvas reliably.
33. As a user editing inline text or colors in the `Workbench`, I want multiline `Shift+Enter` line spacing to match between live preview and saved SVG, inline `style="..."` properties never to silently revert color/font edits on reload, and page metadata manifests to remain synchronized across `add-page`, `delete-page`, and `order` with zero leftover dead `stagedTemplate` or unused legacy payload clutter.
34. As a library maintainer running repository validation, I want the library-level board template integrity gate, skill docs/hygiene tests, `evals.json`, and test-count baseline to reflect the decoupled `Theme` / `Golden Layout` structure and retired scaffolding cleanly with zero hard errors.

---

## Implementation Decisions

### A. Thin Core `Gate` & Declarative Export Boundary (`ADR-0010`)
- **Daily `check` Hard-Gate Scope**:
  - Retain deterministic structural, safety, and editability checks as `error`: well-formed XML (caught and emitted as structured error), root canvas size & viewBox match (tolerant of equivalent numeric formatting), prohibited `<script>` / event handlers, unresolved `var(--token)` without fallback (fix inline-style expansion so inline `style=""` declarations do not double-report and legal fallback values resolve cleanly), local image existence with project-root path-traversal confinement, prohibited `preserveAspectRatio="none"` or missing `meet|slice`, `GENERIC_FONT_FAMILY`, `MISSING_FILL`, and DrawingML-incompatible syntax (`<filter>`, `<marker>`, `<mask>`, `<foreignObject>`, `<use>`, `<animate>`, `rotate()/skew()/matrix()`, `textLength`, `lengthAdjust`, `INVALID_FONT_WEIGHT`).
  - **Explicit Image-Fallback Exemption**: Exempt descendants of any `<g data-slot-export="image">` from DrawingML-only syntax errors during `check` (while still enforcing security, XML, image-path, and `Text/Asset Guard` invariants). Have the `chart` `Slot Adapter` emit `data-slot-export="native"` on its root `<g>` and remove the engine-name special case from the PPTX converter.
  - **De-Special-Cased Linearized WCAG 2.1 Contrast**: Remove personal watermark literals, light-gray hex whitelists, `rgb >= 216` bright-large-text watermark heuristics, hardcoded 16:9 vertical band thresholds (`0.22`/`0.92`), and arbitrary English ID allowlists. Unify `Text Guard` and contrast role exemptions around `data-role="chrome"` and `data-role="axis-tick"` (plus explicit `data-role="decorative"` only for contrast when non-baseline, documented clearly—keeping `data-*` surface minimal and consistent). When a `<text>` bounding center intersects an earlier-z-order `<image>`, downgrade contrast findings from `error` to `warning` with a diagnostic noting image backdrop presence for `Visual QA`.
  - **Retire Approximate Geometry & Aesthetic Rules**: Remove `LINE_CROSSES_TEXT`, `TEXT_OVERFLOWS_CONTAINER`, Python-estimated `TEXT_OVERLAP`, `OUTSIDE_SAFE_MARGIN`, `EMOJI_IN_SLIDE_TEXT`, and unscaled absolute-pixel `TEXT_BELOW_READABILITY_FLOOR` from the SVG checker. Prefer `data-workbench-id` / `id` as the primary `target` identifier on every remaining diagnostic.
- **Strict Declarative Intake**:
  - Narrow `init` source dispatch to: (1) governed upstream `by-page.md` (with `fact-audit/2.0.0` raw-byte SHA-256 + manifestless relative-image containment/non-empty validation, Callout-excluding trailing sources, and fence-aware parsing / `Text Guard`), (2) declarative `pages.json` (preserving `source_assets` and content verbatim without regex footer stripping), (3) flat image directory using one shared `ALLOWED_IMAGE_EXTENSIONS` constant across intake and store, and (4) `--title` quick single-page initialization.
  - Delete plain-Markdown heuristic splitting and all `.docx` OOXML extraction code from the intake module; instruct agents in `workflow` documentation to structure loose Markdown directly and invoke the external `/docx` skill for Word files.
  - Reconcile upstream page removals cleanly inside `sync-upstream` so removed pages do not linger in `order`.

### B. Asymmetric `Text Guard`, Ledger Overlay & Store Simplification (`ADR-0011`)
- **Single-Source-of-Truth Copy Verification**:
  - Consolidate baseline copy verification into the guards module and make both `check` and export snapshot semantic-delta checks consume it directly (removing duplicate copy-checking logic and making `copy_audit` a thin projection or retiring redundant parsing passes so each checked SVG is parsed once).
  - **Hard Blocking (`error`)**:
    1. Any alteration or disappearance of a `human_text_ledger.edits` element, or resurrection of a `human_text_ledger.deleted` element/text (excluding explicitly authorized `rewrite_elements`);
    2. Any confirmed baseline clause missing from the slide's non-exempt text (automatically accounting for `human_text_ledger` edits/deletions and authorized rewrites).
  - **Transparent Non-Blocking Reporting (`warning`)**:
    - Collect non-exempt canvas text runs whose compact form is absent from confirmed baseline and `human_text_ledger.edits` into an `added_text` list (`COPY_ADDED_TEXT` `warning`), without blocking commit or export.
- **Retire Reverse Patching & Implicit Locks**:
  - Remove `sync_human_copy` completely: browser text edits persist solely in revisions and `human_text_ledger`, never mutating raw baseline Markdown.
  - Remove `_is_layout_only_freeze` completely: replace implicit global pending-task inspection with an explicit boolean `freeze_text` field on feedback tasks (default `false`; set `true` only when a layout-only task explicitly requests text freeze).
  - Refine `stale_task` verification: allow committing against a task even if the page revision advanced due to subsequent browser edits, failing with `stale_task` only if one of the task's `rewrite_elements` was concurrently modified or the page was deleted since the task was filed.
  - Unify project metadata synchronization so `head`, page content ledger, and manifest stay consistent across `add-page`, `delete-page`, and `order` without hidden `collection_managed` divergence, and bound/prune redundant receipt history storage inside `head.json`.
  - Allow `resolve` to default missing `--result` / `--results` entries to each task page's current head revision, and emit minimal structured wake payloads free of embedded imperative Chinese prompt strings.

### C. Decoupled `Theme` / `Golden Layout` & Pure Token-Driven Slots (`ADR-0012`)
- **Directory & Contract Separation**:
  - Split built-in assets into a themes directory (`themes/<theme_id>/{tokens.css, SPEC.md, manifest.json}`) and a single shared layouts directory (`layouts/{layouts.json, *.svg}`).
  - Update the theme pack contract to `surface-grammar-theme/2` (no embedded `layouts/` or `previews/` required) and shared layout catalog contract to `golden-layouts/2`. Retain silent read-only fallback in project loading so legacy projects containing an older `_internal/template_pack/` remain readable and reskinnable without breaking.
  - Rename the CLI subcommand from `template` to `theme` with sub-actions `list`, `apply`, `extract`, `pack`, `verify`, and `audit-done`. Do not introduce a separate `layout` CLI subcommand tree; `theme verify` validates both themes and the shared layouts catalog.
  - Update the library integrity validator's `board_templates` check to verify `themes/*` manifests/tokens/`SPEC.md` plus shared `layouts/` SVGs and `layouts.json` with zero static JPEG dependencies.
- **Live Vector Gallery Previews & Explicit Audit Clearing**:
  - Delete all 18 checked-in static JPEG previews, Playwright preview rendering in theme packing, and PIL thumbnail re-encoding/caching in review-surface generation.
  - Supply shared layout SVG markup plus theme CSS token definitions to the `Workbench` so both the Theme gallery and Golden Layout gallery render live vector previews reflecting the active theme's tokens.
  - Decouple `theme_visual_audit.pending` clearing from generic `resolve`: clear only when `resolve --audit-done` or `theme audit-done` is explicitly invoked.
- **Pure Token-Driven `Slot Adapter`s & Strict `Slot Spec` Contracts**:
  - Extend `Surface Grammar` `tokens.css` with declarative geometry tokens (all optional with safe fallbacks for older token sheets):
    ```css
    --bar-radius: 6px;
    --grid-opacity: 0.6;
    --node-radius: 12px;
    --node-stroke-width: 1.2px;
    --quadrant-tint-opacity: 0.7;
    ```
    Wire `--density-default` through slot option resolution so dark-cockpit (`讲`) and custom theme defaults take effect automatically.
  - Remove all 14 hardcoded `surfaceMode` string switches from `chart` and `diagram` adapters so `editorial-flat` and future themes work purely from `tokens.css`.
  - Hard-retire `verdictRail` from the `chart` adapter and docs so chart compilation is strictly bounded inside `spec.box`.
  - Refactor shared chart scaffolding (canvas-scaled default `box`, axis builder, category wrapping, unified row-level and top-level `highlight`, and `estimateTextPx`-based CJK `rightPad` for `line` charts) and standardize `quadrantLabels` ordering cleanly (accepting either `{tl, tr, bl, br}` object or documented 4-element array `[tl, tr, bl, br]`).
  - Simplify `diagram` node styling to a clean 2-axis contract (`role`: `node | hub | accent | muted`; `shape`: `rect | pill | ellipse | circle`), stop silently mutating `ellipse` to `pill` in Bento mode, unify `anchored` vs `elk` default font sizes, and fail loudly with actionable field-list diagnostics on unknown or mode-unsupported `Slot Spec` keys. Rebuild pre-bundled ESM slot artifacts after source updates.

### D. Correctness, Performance & Workbench Cleanup
- **Waiter Performance & Race Fix**: Guard `wait` polling on `head.json` `(mtime_ns, size)` so idle loops perform zero XML parsing or asset hashing; compute `human_changes` lazily only when a newly detected task actually triggers wakeup. Close the startup missed-event race by waking immediately on unacknowledged pending tasks/export requests unless explicitly filtered by an `--after` / already-seen cursor.
- **Complete `human_changes` Diffing & Unified Keys**: Extend revision diffing to include `style_changes` (`font-size`, `font-weight`, `fill`) and `image_geometry_changes` (`x`, `y`, `width`, `height`, `preserveAspectRatio`) alongside `text_edits`, `deleted_text`, `transform_changes`, and `asset_swaps`. Standardize `element_id` across both spatial annotation targets and `human_changes` (keeping backward compatibility where needed in internal DOM lookups).
- **Color, `url(#id)`, `data:` URI, Style & Multiline Parity**:
  - Consolidate CSS color/alpha parsing into one shared helper supporting standard CSS named colors (fixing `red` to `(255, 0, 0)`), hex, `rgb`/`rgba`, and `hsl`/`hsla` consistently across check, theme, and PPTX export.
  - Decode `data:` URI images inside PPTX export cleanly, and verify converter SHA-256 inside existing-export cache validation.
  - Fix quoted `url('#id')` / `url("#id")` rewriting during SVG ID isolation for Workbench and Chromium PDF export.
  - Align multiline `<tspan>` `dy` step math between browser Workbench and store persistence (`1.35×` / `y2 - y1` / explicit `dy`), and strip conflicting inline `style=""` declarations when patching XML style attributes so browser edits never revert on reload.
  - Remove dead `stagedTemplate` staging branches across Workbench JS and store, remove dead `feedback.json` / `previousFeedback` / unused initial ledger payload plumbing, and remove dead helper functions and duplicate atomic/hash utilities.
- **Docs, Prompt & Evals Sync (Applying `writing-for-agents` Discipline)**:
  - Author `SKILL.md` (within 40–60 lines, model-invoked) and the three disclosed references (`workflow`, `design_craft`, `slots`, within 15 KB total) strictly under `writing-for-agents` levers: front-loaded context pointers carrying one trigger per distinct branch; progressive disclosure keeping primary steps legible in `SKILL.md` and pushing on-demand detail behind sharp pointers; co-location of each concept's rules and caveats under one heading; checkable, exhaustive step completion criteria; compact domain leading words paired with positive-only wording (zero negations/elephants); and relentless pruning of environment caches (no duplicated `--help` catalogs or raw `tokens.css` dumps), no-op filler sentences, and pre-v2.0 sediment.
  - Cover `board theme`, `/docx` composition, asymmetric `Text Guard` + `added_text` disclosure discipline, explicit `audit-done`, `data-slot-export="image"` opt-in boundaries, and compact `Slot Spec` field reference tables.
  - Update `evals/evals.json` and docs/hygiene tests to align with `ADR-0010..0012` and retired scaffolding per the library's scaffolding-retirement discipline, and explicitly refresh the library test-count baseline after retiring obsolete heuristic tests.

---

## Testing Decisions

We test **observable external behavior at existing high-level seams**—never private helper internals or brittle AST implementation details. No new test seams are required; all v2.0 changes are verified through the three existing seams:

1. **Unified CLI, Store, Slot, Gate & Export Seam** (prior art: existing board core, check, slots, templates, and export suites):
   - *Gate & Editability (`ADR-0010`)*: Verify daily `check` blocks `<filter>`/`<marker>`/`rotate()`/`GENERIC_FONT_FAMILY` on ordinary elements while passing `<g data-slot-export="image">` (which exports as a crisp PNG in PPTX with editable outer text); verify `chart` emits `data-slot-export="native"` and exports natively; verify linearized WCAG passes dark-mode `120px` white hero numerals, exempts `axis-tick`, downgrades text-over-`<image>` to `warning`, and contains zero personal-watermark exemptions; verify retired approximate rules (`LINE_CROSSES_TEXT`, `EMOJI_IN_SLIDE_TEXT`, etc.) no longer emit false blockers; verify structured error on malformed XML and path-traversal image rejection.
   - *Strict Intake (`ADR-0010`)*: Verify `init` succeeds on `by-page.md` (with `fact-audit/2.0.0` and manifestless relative-image checks), structured `pages.json` (preserving `source_assets`), image folder, and `--title`, and cleanly rejects unsupported `.docx`/unstructured Markdown with actionable guidance; verify `sync-upstream` removes deleted upstream pages from `order`.
   - *Asymmetric `Text Guard` & Task Semantics (`ADR-0011`)*: Verify human edit overwrite, deleted-text resurrection, confirmed-copy omission, and silent typo mutation (`效律` → `效率`) all fail as hard errors; verify purely additive short labels emit `added_text` `warning` without blocking commit; verify browser edits do NOT mutate raw baseline Markdown; verify unrelated same-page browser edits do NOT cause `stale_task` while concurrent edits to `rewrite_elements` DO fail; verify explicit `freeze_text: true` locks text while `false` does not; verify `resolve` works without manual `--result` mappings; verify `human_changes` reports color, font-size, font-weight, and image-size edits.
   - *Decoupled Themes, Shared Layouts & Token-Driven Slots (`ADR-0012`)*: Verify `board theme list|apply|pack|verify|audit-done` against decoupled themes + shared layouts, zero static JPEG previews, silent read-only fallback on legacy project packs, and explicit `audit-done` clearing; verify all 5 chart presets and both diagram modes work across all themes (including `editorial-flat` and a synthetic custom theme defined solely in `tokens.css`) with zero hardcoded mode branches; verify `verdictRail` and unknown/unsupported spec keys fail loudly; verify portrait canvas default chart box scaling and accurate CJK line-chart right padding.
   - *P0 Hardening*: Verify `wait` wakes immediately on pre-existing unacknowledged pending tasks without re-hashing unchanged files on idle polls; verify PPTX export renders CSS `red` as `#FF0000`, embeds `data:` URI images cleanly, invalidates cached PPTX when converter hash changes, and preserves quoted `url('#id')` gradients in PDF/inline output.
2. **Real Browser + Dual-Host `Workbench` Seam** (prior art: existing Playwright Chromium E2E suite across local HTTP host and mocked DSH `postMessage` bridge):
   - Verify Theme and Golden Layout galleries render live vector thumbnails matching the active theme with zero static JPEG fetches; verify `Instant Reskin`, undo/restore, explicit `audit-done` behavior, multiline `Shift+Enter` spacing parity across save/reload, inline `style="..."` color/font edit persistence across reload, zero page errors across light/dark modes, and clean structured wake payloads.
3. **Docs, Hygiene & Library Gate Seam** (prior art: docs/hygiene suite, `lint_skill`, and `validate_library`):
   - Verify `GLOSSARY.md`, `ADR-0001..0012`, `SKILL.md` (40–60 lines, positive wording), `references/` (< 15 KB, positive wording, compact slot field tables), `evals.json`, updated `validate_library` `board_templates` gate, and updated test-count baseline all pass with zero hard errors.

---

## Out of Scope

- Modifying `_shared/primitives/cjk-line-break.mjs` (or detaching `planners-board`'s synced copy from sibling data-box skills to strip e-commerce compound words — tracked as a separate cross-skill primitive task).
- Removing native DrawingML editability gates from daily `check` (native PPTX editability from Round 1 remains a hard invariant).
- Adding a separate `board layout` CLI subcommand tree (shared `Golden Layout`s stay a pure declarative data directory).
- Adding built-in `.docx` unpacking commands or heuristics (delegated to the external `/docx` skill).
- Modifying `planners-review-core`, `planners-fact-check`, or `planners-bypage` external contracts.
- Re-shooting public showcase screenshots/GIFs, running local runtime sync, or pushing to the public GitHub repository (deferred until post-implementation real-project verification and explicit user approval).

---

## Further Notes

- **Bundle Rebuild**: Because `diagram` and `chart` `Slot Adapter`s ship as zero-`node_modules` pre-bundled ESM files, rebuild both bundles after updating slot sources and verify clean execution before running Python test suites.
- **Test-Count Baseline Discipline**: Retiring obsolete heuristic checks (`LINE_CROSSES_TEXT`, `verdictRail`, plain-Markdown/DOCX intake parsers, static JPEG preview generation) will legitimately replace/retire obsolete unit tests; update the library test-count baseline explicitly via the sanctioned update flag only after the full new suite is green.
- **Publishing Discipline**: Keep all edits inside the source skill directory and `validate_library` until all tests and library gates pass and the user approves runtime sync / public repository push.

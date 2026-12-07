# Planner's Board v1.3 Spec: Workbench Design Tokens Unification, Selection UI Polish, and Standalone Intake Decoupling

- **Status**: ready-for-agent
- **Related Glossary**: [GLOSSARY.md](../../GLOSSARY.md)
- **Related ADRs**: [ADR-0004](../adr/0004-lean-workbench-and-single-surface-templates.md), [ADR-0006](../adr/0006-instant-theme-reskin-and-deferred-visual-audit.md), [ADR-0007](../adr/0007-board-scoped-session-lease-for-antigravity-wakeup.md), [ADR-0009](../adr/0009-workbench-design-tokens-and-intake-decoupling.md)

---

## Problem Statement

1. **Legacy DSH tokens and mismatched visual chrome across the Workbench**: The `Workbench` shell still pulls legacy DSH design tokens across skill boundaries at build time, carrying solid-orange primary action buttons, warm-orange hover states, colorful status capsules, idle green dots on every saved thumbnail in the left rail, a `3px` decorative left stripe on the active thumbnail, a base64 brand mark whose dark ink vanishes in dark mode, and an eager client-side dark-theme override that clashes with DSH light mode on dark OS settings.
2. **Noisy region-annotation hit context and dated multi-select floating bar**: After box-selecting a region for spatial annotation, the annotation popover displays a cluttered blue box stuffed with multi-colored primitive SVG chips (`色块`, `线条`, `文字`, `+N`) and then repeats the same quoted text strings in the rewrite-permission checkbox immediately below. Meanwhile, selecting one or more SVG elements displays a light boxy floating bar with a bulky blue counter pill.
3. **Hidden hard runtime dependency on `planners-note`**: Importing a `by-page.md` deck with a sibling `doc-assets/1` manifest unconditionally invokes `planners-note`, causing a hard crash in standalone installs that only have `planners-board`'s declared dependencies (`planners-review-core` and `planners-fact-check`).
4. **Silent working-directory bug in library token validation**: The library-level token hash validator resolves consumer token paths relative to the current working directory rather than the library root, silently skipping token drift checks whenever invoked outside the library directory.

---

## Solution

Deliver a focused v1.3 visual-unification and decoupling update for `planners-board`:

1. **Self-Hosted Workbench Design Tokens & Achromatic Chrome**: Host the canonical `workbench-tokens.css` copy directly inside `planners-board`, migrate all Workbench stylesheets and shell markup from legacy DSH tokens to `--wb-*` foundation tokens, convert all chrome controls and primary CTAs to crisp achromatic surfaces with `#E24B2B` reserved strictly for the inline adaptive brand mark, enforce Dot Scarcity and dual-host light/dark parity, while deliberately preserving the proven three-bar Workbench skeleton and high-contrast blue/amber canvas manipulation overlays.
2. **Semantic Region Hit Summary & Dark Obsidian Selection Bar**: Redesign the spatial annotation popover's hit header into a quiet single-line semantic summary with an opt-in expandable detail list (keeping all underlying hit targets intact for the model) and concise non-repetitive rewrite-permission copy, and upgrade the contextual selection bar into a dark obsidian floating pill toolbar matching `planners-note`.
3. **Standalone `doc-assets/1` Intake Decoupling**: Delegate sibling asset manifest validation to `planners-note` when installed, and fall back seamlessly to a built-in Python `doc-assets/1` validator enforcing full 16-code rule parity when `planners-note` is absent.
4. **Adjacent Hygiene & Documentation**: Fix library-root path resolution in the library token validator, remove the retired DSH token credit from third-party notices, and record the trade-offs in `ADR-0009`.

---

## User Stories

1. As a user reviewing a `Board / Canvas` in the `Workbench`, I want all surrounding chrome (header, toolbar, rails, panels, footer, and dialogs) to use calm achromatic neutral grays and black/white primary buttons instead of solid orange CTAs and warm-orange hovers, so that attention stays on the slide artwork.
2. As a user switching between light and dark host modes, I want the top-left geometric brand mark to invert its foreground ink cleanly while retaining `#E24B2B` as the sole brand imprint, so that the brand mark never disappears on a dark header.
3. As a DSH user running a light DSH sidebar on a dark OS, I want the `Workbench` chrome to honor the host's explicit light-theme signal without flashing dark during boot, and to switch cleanly to dark chrome in DSH dark mode or local OS dark mode without ever mutating authored SVG slide colors.
4. As a user scanning the left thumbnail rail, I want clean idle pages to display zero decorative status dots and the active slide card to highlight with a crisp neutral ink border rather than a left accent stripe, so that dots signal only active saving, pending, error, conflict, or AI-updated states.
5. As a user glancing at the resting save status in the header, I want it to stay quiet without an extra green dot when everything is saved, while still seeing clear status indicators during active saving, errors, or conflicts.
6. As a user checking `Session Lease` connectivity in the header, I want clear visible status text paired with a solid online dot when connected and a hollow `1.5px` ring when offline, so that connection state is scannable at a glance without visual noise.
7. As a user directly manipulating elements on either a dark-cockpit slide or a white editorial slide, I want selection boxes, resize handles, marquee boxes, alignment snap guides, and spatial annotation pins/boxes to retain their high-contrast blue and amber visual accents, so that canvas interactions stay unmistakable over any slide background.
8. As a user box-selecting a chart or diagram region for spatial annotation, I want the annotation popover to display a calm one-line semantic summary (highlighting matched text snippets and summarizing shape counts) instead of a blue box packed with noisy primitive tags, so that the popover stays clean and readable.
9. As a user who occasionally wants to verify every exact SVG element captured inside an annotation box, I want a subtle toggle inside the popover to expand the hit-element details on demand, while keeping the full hit target list preserved in saved feedback for the model.
10. As a user allowing the model to rewrite text inside an annotated region, I want the permission checkbox label to read concisely without repeating the text quotes already displayed directly above it, so that the compact popover avoids visual clutter.
11. As a user selecting a single text block, a single image, or marquee-selecting multiple SVG elements, I want the contextual selection bar to appear as a compact dark obsidian floating pill with a crisp outer edge (legible even on dark slides) and a quiet neutral multi-select count instead of a bright blue counter pill, so that inline editing feels cohesive with `planners-note`.
12. As a user opening an existing `planners-board` project created before this upgrade, I want the `Workbench` HTML to rebuild automatically on the next `review` launch without losing any stored slide revisions, edits, or drafts.
13. As a standalone user installing `planners-board` with only `planners-review-core` and `planners-fact-check`, I want importing a `by-page.md` bundle with a sibling `doc-assets/1` manifest to succeed cleanly without needing `planners-note` installed.
14. As a standalone user importing a `by-page.md` bundle without `planners-note` when the asset manifest has tampered hashes, mismatched byte counts, unregistered or unreferenced images, non-empty anchors, invalid lineage fields, or path/symlink traversal escaping the document directory, I want intake to block loudly with accurate diagnostic error codes rather than silently skipping checks.
15. As a monorepo or dual-installed user who also has `planners-note` present, I want intake validation to continue delegating cleanly to `planners-note` with identical pass/fail behavior.
16. As a library maintainer running the library validator from the workspace root or via `--library`, I want the workbench-tokens SHA-256 check to resolve consumer copies against the library root and catch any token drift reliably.
17. As an open-source user inspecting third-party notices in `planners-board`, I want the notice file to list only active bundled third-party libraries (`elkjs` and `Vega-Lite`) without retired cross-skill token references.

---

## Implementation Decisions

### A. Self-Hosted Workbench Tokens & HTML Assembly
- Host a byte-identical synced copy of the Workbench Design System Layer-1 token sheet directly under the skill's `assets` root so automated token sync and library validation auto-discover `planners-board`.
- Update the Workbench HTML assembler to inline the self-hosted token sheet instead of resolving legacy DSH tokens from `planners-review-core`, and include the self-hosted token sheet in the deterministic builder fingerprint so existing projects automatically regenerate stale Workbench HTML.
- Replace the CSS base64 brand background-image injection with direct inline SVG markup in the header so the geometric mark dynamically inherits `--wb-ink-strong` in both light and dark modes alongside `--wb-brand-seal` (`#E24B2B`).
- Remove the eager client-side `prefers-color-scheme` body-attribute override from the transport bootstrap so `review-bridge` and `workbench-tokens` govern DSH and local dark/light theming consistently without boot-time dark flashes.

### B. Achromatic Workbench Chrome, Dot Scarcity, and Preserved Canvas Overlays
- Preserve the existing three-bar, three-column Workbench layout structure and all interactive DOM IDs and contracts so existing user workflows and browser automation bindings remain intact.
- Refactor all Workbench stylesheets and shell inline styles to eliminate 100% of legacy `--dsw-*` references and hardcoded orange hexes (`#c2410c`, `#9a3412`), mapping surfaces, hairlines, typography, radii, shadows, focus rings, scrollbars, and motion curves to `--wb-*` tokens.
- Convert primary action buttons to achromatic high-contrast ink (`--wb-accent` background with `--wb-on-accent` text), shift icon/secondary hover states to neutral `--wb-hover` / `--wb-line-strong`, and neutralize status, toolbar, gallery, and composer pills to monochrome surfaces (`--wb-trough` / `--wb-rail` / `--wb-line-strong`).
- Remove the `3px` left decorative stripe on active thumbnail buttons in the left rail, replacing it with a crisp neutral `1.5px` `--wb-accent` border; enforce Dot Scarcity by hiding dots on clean resting rail items and resting header save status, while keeping `#leaseState` text visible with a solid online dot and hollow `1.5px` offline ring.
- Define Layer-2 board semantic CSS variables for canvas manipulation overlays (selection frame, resize handles, marquee box, alignment snap guides, inline text editor focus border, SVG element hover drop-shadow, and spatial annotation boxes/pins/active pairs), deliberately preserving high-contrast blue and amber legibility across both dark-cockpit and light editorial slides while leaving authored slide SVG colors untouched.

### C. Region Hit Summary & Dark Obsidian Selection Bar
- Redesign the region-annotation popover hit header (`#regionHitInfo`) from a blue container of multi-colored primitive chips into a quiet monochrome single-line semantic summary showing matched text snippets (e.g., `命中「...」等 N 处文字 · 含 M 个图形`) or concise graphics/blank fallbacks (`已框选 M 个图形元素` / `已框选空白区域`), accompanied by a subtle `明细 ▾` disclosure toggle that expands a compact list of individual hit items on demand.
- Keep the full underlying `targets` list (`review_id`, `tag`, `text`) and `target_summary` unaltered in saved annotations and submitted feedback payloads.
- Simplify the text-rewrite permission checkbox label to `允许模型改写上述 N 处文字` (or `允许模型改写选中文字` when count is zero) so text quotes are not duplicated inside the compact popover.
- Restyle the contextual selection floating toolbar (`#microEditBar`) as a dark obsidian pill matching `planners-note` (`--wb-toolbar-bg` surface, `--wb-toolbar-border`, `--wb-popover-shadow`, plus a subtle outer ring for separation against dark-cockpit slides), replacing the solid blue multi-select badge with a quiet neutral `已选 N 项` indicator separated by a hairline divider.

### D. Standalone `doc-assets/1` Intake Decoupling
- In the `by-page.md` intake sibling-assets manifest gate, probe whether `planners-note` is resolvable in the active environment; when present, continue delegating to `planners-note` `validate-assets`.
- When `planners-note` is absent, run a built-in Python `doc-assets/1` validator enforcing complete 16-code rule parity with `planners-note`:
  - Parse Markdown image references while skipping YAML frontmatter, fenced code blocks (backtick and tilde fences respecting fence length), and N-backtick inline code spans (handling backslash escapes); strip optional `<...>` angle brackets around URLs and deduplicate by path keeping the first non-empty `alt`.
  - Enforce relative path safety (rejecting URL schemes, leading `/`, `\`, `~`, or empty strings) and `realpath` containment inside the document directory to block `..` and symlink traversal.
  - Validate manifest presence, JSON syntax, `contract == "doc-assets/1"`, `doc` basename match, `assets` array type, per-entry object shape, duplicate path rejection, bilateral Markdown-vs-manifest registration parity, inferred `kind` (`svg` vs `bitmap`), SHA-256 and byte-length equality, empty `anchors == []`, `alt` equality, and `replaced_from_sha256` 64-char lowercase hex / non-self-reference constraints.
- Never silently skip manifest validation; surface the same structured error summaries and non-zero failure behavior when validation fails.

### E. Adjacent Hygiene & Documentation
- Remove the retired DSH Design Tokens entry from `THIRD_PARTY_NOTICES.md`.
- Fix the library token validator's consumer path resolution to anchor consumer workbench-token files under the resolved library root rather than the process working directory.
- Author `ADR-0009` recording the token migration scope, preserved layout/canvas overlay boundaries, selection UI redesign, and standalone intake validator trade-offs while keeping `GLOSSARY.md` unchanged.

---

## Testing Decisions

We test **observable external behavior at existing high-level seams** rather than asserting brittle internal CSS details or private helper structure. Three existing seams cover the full scope with zero new test harnesses required:

1. **Unified CLI & Intake Seam** (prior art: `BypageIntakeGateTests` and `PlannersModulesResolverTests` in `scripts/test/`):
   - Exercise `board init --source by-page.md` under an isolated module resolution environment where `planners-note` is absent, verifying that valid `doc-assets/1` bundles pass and that malformed JSON, wrong contract/doc, missing files, path/symlink traversal, unregistered or unreferenced images, wrong `kind`, SHA-256/byte mismatches, non-empty `anchors`, `alt` mismatches, and invalid `replaced_from_sha256` lineage all fail loudly with matching diagnostic codes—with parity against the `planners-note`-present path.
   - Also verify Markdown code-fence and inline-code-span masking so example image syntax inside code blocks does not trigger false unregistered-asset errors.
2. **Dual-Host Browser Workbench Seam** (prior art: `WorkbenchChromiumParityTests` in `scripts/test/test_workbench_browser.py`):
   - Run the existing Playwright Chromium E2E suite across both the real local HTTP host and the DSH mock bridge to confirm zero regressions in selection, marquee, drag/snap, inline text editing, image resize/swap, find/replace, spatial annotations, galleries, history restore, conflict rebase, rail reorder, `Instant Reskin`, and `Session Lease` wakeup.
   - Extend browser assertions to verify: (a) zero page errors across both light and dark modes (including DSH explicit light theme overriding dark OS preference); (b) `#regionHitInfo` displays the compact semantic summary by default, expands exact target details when toggled, and still persists the complete `targets` array on save/dispatch; (c) `#microEditBar` displays the dark obsidian style and neutral multi-select count without breaking text/image controls; (d) visual inspection of real Playwright screenshots saved under the workspace scratch directory across light/dark chrome × dark/light slides (`dark-cockpit` and `editorial-wireframe`).
3. **Skill Library & Token Sync Gate Seam** (prior art: `EvalsAndGatesTests` in `scripts/test/test_docs_and_hygiene.py`):
   - Verify `sync-tokens.mjs --check` registers `planners-board` with zero drift, `validate_library.py` passes cleanly when invoked from the workspace root (and catches simulated token drift in a temp library copy), `lint_skill.py` passes, and legacy `--dsw-` / solid-orange hex greps across Workbench assets return zero matches.

---

## Out of Scope

- Restructuring the three-bar, three-column Workbench layout into a single topbar + floating dock (`ADR-0009`).
- Converting canvas selection boxes, marquee, snap guides, or spatial annotation overlays to monochrome.
- Modifying `planners-review-core` (which retains `dsh-tokens.css` compatibility for remaining consumers such as `keywords`) or `planners-form`.
- Decoupling `planners-fact-check` from `by-page.md` intake (`planners-fact-check` is already a declared dependency).
- Re-shooting public README showcase assets (`board-workbench.png`, `board-demo.gif`), running runtime skill sync (`publish_skills.py`), or pushing to GitHub (gated on post-implementation visual sign-off).
- Adding new domain terms to `GLOSSARY.md`.

---

## Further Notes

- Following `ADR-0009` and visual verification rules, real Playwright screenshots in both light and dark chrome modes (covering dark-cockpit and light editorial slides, active multi-select bar, and region annotation popover) will be inspected and presented for visual sign-off before deciding whether to refresh README showcase assets and proceed to publication.

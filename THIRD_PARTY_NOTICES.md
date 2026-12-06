# Third-Party Notices

`planners-board` bundles compiled browser/Node runtime libraries inside `scripts/lib/slot_diagram.mjs` and `scripts/lib/slot_chart.mjs` to ensure zero-dependency execution across Skill runtimes:

1. **elkjs** (`elkjs/lib/elk.bundled.js`)
   - Upstream: https://github.com/kieler/elkjs
   - License: Eclipse Public License 2.0 (EPL-2.0)
   - Copyright: Eclipse Layout Kernel / Kiel University contributors

2. **Vega & Vega-Lite** (`vega`, `vega-lite`)
   - Upstream: https://github.com/vega/vega, https://github.com/vega/vega-lite
   - License: BSD 3-Clause License
   - Copyright: Interactive Data Lab, University of Washington

3. **DSH Design Tokens** (inlined by `scripts/lib/workbench_html_builder.py` at build time when present in `planners-review-core`)
   - Upstream: DeepSeek / `planners-review-core`
   - License: MIT License

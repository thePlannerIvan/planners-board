import fs from 'node:fs';

const DEFAULT_VARS = {
  'theme-name': 'editorial-wireframe',
  'theme-label': '框线印刷',
  'surface-mode': 'wireframe',
  'density-default': '读',
  radius: '0px',
  'stroke-width': '1.5px',
  bg: '#F7F7F5',
  surface: '#FFFFFF',
  'surface-muted': '#EFEFEA',
  ink: '#141414',
  'ink-2': '#4A4A48',
  'ink-3': '#7A7A76',
  line: '#2A2A28',
  'line-soft': '#C8C8C4',
  accent: '#B8292F',
  'accent-ink': '#FFFFFF',
  'hub-bg': '#141414',
  'hub-ink': '#FFFFFF',
  'hub-sub': '#D6D6D2',
  'font-sans': "'Noto Sans SC', 'Source Han Sans SC', 'PingFang SC', sans-serif",
  'font-num': "'Inter', 'Helvetica Neue', sans-serif",
};

const stripQuotes = (s) => String(s ?? '').trim().replace(/^['"]|['"]$/g, '');

const clamp = (v, min, max) => Math.min(max, Math.max(min, v));

/**
 * Parse :root CSS custom properties from a tokens.css file into a normalized theme object.
 */
export function loadTheme(cssPath) {
  const raw = cssPath ? fs.readFileSync(cssPath, 'utf8') : '';
  const vars = { ...DEFAULT_VARS };
  if (raw) {
    const cleaned = raw.replace(/\/\*[\s\S]*?\*\//g, '');
    const rootMatch = cleaned.match(/:root\s*\{([\s\S]*?)\}/);
    const block = rootMatch ? rootMatch[1] : cleaned;
    for (const decl of block.split(';')) {
      const idx = decl.indexOf(':');
      if (idx === -1) continue;
      const key = decl.slice(0, idx).trim();
      const val = decl.slice(idx + 1).trim();
      if (key.startsWith('--') && val) {
        vars[key.slice(2)] = val;
      }
    }
  }
  const rawNum = (k) => {
    if (!(k in vars)) return undefined;
    const m = String(vars[k] ?? '').match(/[-+]?(?:\d*\.)?\d+/);
    return m ? parseFloat(m[0]) : undefined;
  };
  const radius = Math.max(0, rawNum('radius') ?? 0);
  const strokeWidth = Math.max(0, rawNum('stroke-width') ?? 1.5);
  const nodeRadius = Math.max(0, rawNum('node-radius') ?? radius);
  const nodeStrokeWidth = Math.max(0, rawNum('node-stroke-width') ?? strokeWidth);
  const barRadius = Math.max(0, rawNum('bar-radius') ?? Math.min(Math.round(radius * 0.55), 10));
  const gridOpacity = clamp(rawNum('grid-opacity') ?? 0.6, 0, 1);
  const quadrantTintOpacity = clamp(rawNum('quadrant-tint-opacity') ?? 0.7, 0, 1);
  const densityDefault = stripQuotes(vars['density-default']) === '讲' ? '讲' : '读';

  return {
    raw,
    vars,
    name: stripQuotes(vars['theme-name']) || 'custom',
    label: stripQuotes(vars['theme-label']) || stripQuotes(vars['theme-name']) || 'Custom',
    surfaceMode: stripQuotes(vars['surface-mode']) || 'wireframe',
    densityDefault,
    radius,
    strokeWidth,
    nodeRadius,
    nodeStrokeWidth,
    barRadius,
    gridOpacity,
    quadrantTintOpacity,
    bg: vars['bg'],
    surface: vars['surface'],
    surfaceMuted: vars['surface-muted'],
    ink: vars['ink'],
    ink2: vars['ink-2'],
    ink3: vars['ink-3'],
    line: vars['line'],
    lineSoft: vars['line-soft'],
    accent: vars['accent'],
    accentInk: vars['accent-ink'],
    hubBg: vars['hub-bg'],
    hubInk: vars['hub-ink'],
    hubSub: vars['hub-sub'],
    fontSans: vars['font-sans'],
    fontNum: vars['font-num'],
  };
}

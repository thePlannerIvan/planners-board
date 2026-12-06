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
  const num = (k, fallback) => {
    const m = String(vars[k] ?? '').match(/[-+]?(?:\d*\.)?\d+/);
    return m ? parseFloat(m[0]) : fallback;
  };
  return {
    raw,
    vars,
    name: vars['theme-name'] || 'custom',
    label: vars['theme-label'] || vars['theme-name'] || 'Custom',
    surfaceMode: vars['surface-mode'] || 'wireframe',
    densityDefault: vars['density-default'] || '读',
    radius: num('radius', 0),
    strokeWidth: num('stroke-width', 1.5),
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

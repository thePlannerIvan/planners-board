import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadTheme } from './theme.mjs';
import { wrapBalancedCjkLines } from './cjk-line-break.mjs';

const STRIP_HASH_ATTRS = new Set([
  'xmlns',
  'data-workbench-id',
  'data-review-id',
  'data-orig-id',
]);

export function esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export function estimateTextPx(str, fontSize) {
  let w = 0;
  for (const ch of String(str || '')) {
    w += /[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]/.test(ch) ? fontSize * 1.12 : fontSize * 0.62;
  }
  return w;
}

export function wrapSlotLines(str, maxWidthPx, fontSize = 18, maxLines = 3) {
  return wrapBalancedCjkLines(str, maxWidthPx, {
    fontSize,
    maxLines,
    measureText: estimateTextPx,
  });
}

function escText(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function unescapeXml(s) {
  return String(s ?? '').replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos);/g, (_, ent) => {
    if (ent === 'amp') return '&';
    if (ent === 'lt') return '<';
    if (ent === 'gt') return '>';
    if (ent === 'quot') return '"';
    if (ent === 'apos') return "'";
    if (ent.startsWith('#x') || ent.startsWith('#X')) {
      return String.fromCodePoint(parseInt(ent.slice(2), 16));
    }
    if (ent.startsWith('#')) {
      return String.fromCodePoint(parseInt(ent.slice(1), 10));
    }
    return `&${ent};`;
  });
}

export function parseArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length; i++) {
    const tok = argv[i];
    if (tok.startsWith('--')) {
      const k = tok.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith('--')) {
        args[k] = next;
        i++;
      } else {
        args[k] = 'true';
      }
    }
  }
  return args;
}

export function isMainEntry(metaUrl) {
  if (!process.argv[1]) return false;
  try {
    return fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(metaUrl));
  } catch {
    return path.resolve(process.argv[1]) === path.resolve(fileURLToPath(metaUrl));
  }
}

export function resolveDensityMode(args, spec, theme) {
  const raw =
    args.density ||
    (args.mode === '读' || args.mode === '讲' ? args.mode : '') ||
    spec.density ||
    theme?.densityDefault ||
    '读';
  return raw === '讲' ? '讲' : '读';
}

export function readabilityFloor(densityMode) {
  return densityMode === '讲' ? 14 : 12;
}

export function defaultSlotBox(spec, options = {}) {
  const canvasW = Number(spec.canvas?.width ?? options.canvasWidth ?? 1920);
  const canvasH = Number(spec.canvas?.height ?? options.canvasHeight ?? 1080);
  const x = Math.round(canvasW * 0.05);
  const y = Math.round(canvasH * (240 / 1080));
  const width = Math.max(120, canvasW - x * 2);
  const height = Math.max(120, Math.round(canvasH * (720 / 1080)));
  return { x, y, width, height };
}

export class ReadabilityError extends Error {
  constructor(details) {
    super(details.hint || 'Layout violates readability floor');
    this.details = details;
  }
}

export class SlotSpecError extends Error {
  constructor(message, details = {}) {
    super(message);
    this.code = details.code || 'INVALID_SLOT_SPEC';
    this.details = { ok: false, code: this.code, error: message, ...details };
  }
}

export function assertAllowedKeys(obj, allowedSet, context, hintByKey = null) {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    throw new SlotSpecError(`${context} must be a JSON object.`, { path: context });
  }
  const unknown = Object.keys(obj).filter((k) => !allowedSet.has(k));
  if (unknown.length > 0) {
    const allowed = [...allowedSet];
    const extraHints = [];
    if (hintByKey) {
      for (const k of unknown) {
        if (hintByKey[k]) extraHints.push(`${k}: ${hintByKey[k]}`);
      }
    }
    const hintSuffix = extraHints.length ? ` (${extraHints.join('; ')})` : '';
    throw new SlotSpecError(
      `Unsupported key(s) in ${context}: [${unknown.join(', ')}]${hintSuffix}. Allowed keys: [${allowed.join(', ')}].`,
      { path: context, unknown_keys: unknown, allowed_keys: allowed }
    );
  }
}

export function validateBox(box, context = 'spec.box') {
  assertAllowedKeys(box, new Set(['x', 'y', 'width', 'height']), context);
  for (const k of ['x', 'y', 'width', 'height']) {
    if (typeof box[k] !== 'number' || !Number.isFinite(box[k])) {
      throw new SlotSpecError(`${context}.${k} must be a finite number.`, { path: `${context}.${k}` });
    }
  }
  if (box.width <= 0 || box.height <= 0) {
    throw new SlotSpecError(`${context}.width and ${context}.height must be positive numbers.`, { path: context });
  }
}

export function validateCanvas(canvas, context = 'spec.canvas') {
  assertAllowedKeys(canvas, new Set(['width', 'height']), context);
  for (const k of ['width', 'height']) {
    if (typeof canvas[k] !== 'number' || !Number.isFinite(canvas[k]) || canvas[k] <= 0) {
      throw new SlotSpecError(`${context}.${k} must be a positive finite number.`, { path: `${context}.${k}` });
    }
  }
}

export function parseXmlFragment(xmlStr) {
  const clean = String(xmlStr ?? '').replace(/<!--[\s\S]*?-->/g, '');
  const root = { tag: '__root__', attrs: [], items: [] };
  const stack = [root];
  const tokenRe = /<[^>]+>|[^<]+/g;
  let match;
  while ((match = tokenRe.exec(clean)) !== null) {
    const tok = match[0];
    if (tok.startsWith('</')) {
      if (stack.length > 1) stack.pop();
      continue;
    }
    if (tok.startsWith('<?') || tok.startsWith('<!')) continue;
    if (tok.startsWith('<')) {
      const selfClose = tok.endsWith('/>');
      const body = tok.slice(1, selfClose ? -2 : -1).trim();
      const spaceIdx = body.search(/\s/);
      const rawTag = spaceIdx === -1 ? body : body.slice(0, spaceIdx);
      const tag = rawTag.includes(':') && !rawTag.startsWith('xlink:') ? rawTag.split(':').pop() : rawTag;
      const attrSrc = spaceIdx === -1 ? '' : body.slice(spaceIdx + 1);
      const attrs = [];
      const attrRe = /([^\s=/>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
      let am;
      while ((am = attrRe.exec(attrSrc)) !== null) {
        const val = unescapeXml(am[2] !== undefined ? am[2] : am[3]);
        attrs.push([am[1], val]);
      }
      const node = { tag, attrs, items: [] };
      stack[stack.length - 1].items.push({ type: 'el', node });
      if (!selfClose) stack.push(node);
      continue;
    }
    stack[stack.length - 1].items.push({ type: 'text', value: unescapeXml(tok) });
  }
  return root;
}

export function serializeXmlNode(node, { canonical = false } = {}) {
  const isText = node.tag === 'text' || node.tag === 'tspan';
  const hasChildEl = node.items.some((it) => it.type === 'el');
  let inner = '';
  for (const item of node.items) {
    if (item.type === 'el') {
      inner += serializeXmlNode(item.node, { canonical });
    } else if (isText) {
      inner += escText(item.value);
    } else if (!hasChildEl && item.value.trim()) {
      inner += escText(item.value.trim());
    }
  }
  if (node.tag === '__root__') return inner;
  let attrs = node.attrs;
  if (canonical) {
    attrs = attrs
      .filter(([k]) => !STRIP_HASH_ATTRS.has(k) && !k.startsWith('xmlns:'))
      .sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  }
  const attrStr = attrs.map(([k, v]) => ` ${k}="${esc(v)}"`).join('');
  return inner ? `<${node.tag}${attrStr}>${inner}</${node.tag}>` : `<${node.tag}${attrStr}/>`;
}

/**
 * Parse a lightweight XML fragment and emit canonical XML (excluding workbench IDs & inter-tag whitespace).
 */
export function canonicalizeXmlFragment(innerXml) {
  return serializeXmlNode(parseXmlFragment(innerXml), { canonical: true });
}

export function computeSlotHash(innerXml) {
  const canonical = canonicalizeXmlFragment(innerXml);
  return crypto.createHash('sha256').update(canonical, 'utf8').digest('hex').slice(0, 16);
}

/**
 * Shared CLI entrypoint for diagram and chart slot adapter bundles.
 */
export async function runSlotCli(compileFn, engineName) {
  const args = parseArgs(process.argv);
  if (!args.spec) {
    console.error(`Usage: node slot_${engineName}.mjs --spec <spec.json> [--theme <tokens.css>] [--density 读|讲] [--out <fragment.svg>]`);
    process.exit(1);
  }
  const spec = JSON.parse(fs.readFileSync(args.spec, 'utf8'));
  const theme = loadTheme(args.theme);
  const density = resolveDensityMode(args, spec, theme);
  const options = { density };
  if (args['canvas-width'] !== undefined) {
    const w = Number(args['canvas-width']);
    if (Number.isFinite(w) && w > 0) options.canvasWidth = w;
  }
  if (args['canvas-height'] !== undefined) {
    const h = Number(args['canvas-height']);
    if (Number.isFinite(h) && h > 0) options.canvasHeight = h;
  }
  try {
    const { svg, ms } = await compileFn(spec, theme, options);
    if (args.out) {
      fs.mkdirSync(path.dirname(args.out), { recursive: true });
      fs.writeFileSync(args.out, svg + '\n', 'utf8');
    } else {
      process.stdout.write(svg + '\n');
    }
    const variant = engineName === 'chart' ? `kind=${spec.kind || 'ranked-bar'}` : `mode=${spec.mode || 'anchored'}`;
    console.error(`[${engineName}] compiled ${variant} density=${density} in ${ms}ms`);
  } catch (err) {
    if (err instanceof ReadabilityError) {
      process.stderr.write(JSON.stringify(err.details) + '\n');
      process.exit(2);
    }
    if (err instanceof SlotSpecError) {
      process.stderr.write(JSON.stringify(err.details) + '\n');
      process.exit(1);
    }
    console.error(JSON.stringify({ ok: false, code: 'SLOT_COMPILE_ERROR', error: err.message }));
    process.exit(1);
  }
}

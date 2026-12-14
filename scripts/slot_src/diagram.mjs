#!/usr/bin/env node
/**
 * diagram.mjs — Thin Slot Adapter for semantic diagrams & topology layouts.
 *
 * Modes:
 *   - "anchored": declarative node centers + semantic edges (exact geometric boundary
 *     intersections, optional Bezier curves, tangent-aligned <polygon> arrowheads).
 *   - "elk": fully automatic layered layout via elkjs + theme-skinned SVG rendering.
 */
import ELK from 'elkjs/lib/elk.bundled.js';
import { loadTheme } from './theme.mjs';
import {
  ReadabilityError,
  SlotSpecError,
  assertAllowedKeys,
  computeSlotHash,
  defaultSlotBox,
  esc,
  estimateTextPx,
  isMainEntry,
  readabilityFloor,
  runSlotCli,
  validateBox,
  validateCanvas,
  wrapSlotLines,
} from './slot_utils.mjs';

const DIAGRAM_MODES = ['anchored', 'elk'];
const ALLOWED_ROLES = ['node', 'hub', 'accent', 'muted'];
const ALLOWED_SHAPES = ['rect', 'pill', 'ellipse', 'circle'];
const ALLOWED_ANCHORS = ['auto', 'top', 'bottom', 'left', 'right'];
const ALLOWED_TEXT_ANCHORS = ['start', 'middle', 'end'];
const ALLOWED_DIRECTIONS = ['RIGHT', 'LEFT', 'DOWN', 'UP'];
const ALLOWED_ROUTINGS = ['ORTHOGONAL', 'POLYLINE', 'SPLINES'];

const DEFAULT_HUB_LABEL_SIZE = 24;
const DEFAULT_NODE_LABEL_SIZE = 22;
const DEFAULT_SUBLABEL_SIZE = 16;
const DEFAULT_EDGE_LABEL_SIZE = 16;
const DEFAULT_ANNOTATION_SIZE = 18;

const ANCHORED_TOP_KEYS = new Set(['slot_id', 'engine', 'mode', 'density', 'canvas', 'nodes', 'edges', 'annotations']);
const ELK_TOP_KEYS = new Set([
  'slot_id',
  'engine',
  'mode',
  'density',
  'canvas',
  'nodes',
  'edges',
  'box',
  'direction',
  'edgeRouting',
  'nodeSpacing',
  'layerSpacing',
]);

const ANCHORED_NODE_KEYS = new Set([
  'id',
  'role',
  'shape',
  'cx',
  'cy',
  'w',
  'h',
  'label',
  'sublabel',
  'labelSize',
  'subSize',
  'accent',
  'dashed',
]);
const ELK_NODE_KEYS = new Set([
  'id',
  'role',
  'shape',
  'w',
  'h',
  'label',
  'sublabel',
  'labelSize',
  'subSize',
  'accent',
  'dashed',
  'maxTextWidth',
]);

const ANCHORED_EDGE_KEYS = new Set([
  'from',
  'to',
  'label',
  'labelSize',
  'accent',
  'dashed',
  'gap',
  'fromAnchor',
  'toAnchor',
  'bidirectional',
  'curve',
  'labelX',
  'labelY',
  'labelDx',
  'labelDy',
  'labelAnchor',
]);
const ELK_EDGE_KEYS = new Set(['from', 'to', 'label', 'labelSize', 'accent', 'dashed']);
const CURVE_KEYS = new Set(['cx1', 'cy1', 'cx2', 'cy2', 'offsetX']);
const ANNOTATION_KEYS = new Set(['text', 'x', 'y', 'size', 'anchor', 'accent', 'halo']);

const RETIRED_NODE_HINTS = {
  tone: 'retired in v2.0; use role ("node"|"hub"|"accent"|"muted")',
  fill: 'retired in v2.0; use role ("node"|"hub"|"accent"|"muted")',
  surface: 'retired in v2.0; use role="muted" for muted cards',
  border: 'retired in v2.0; node borders are driven by theme --node-stroke-width',
  allowBentoCard: 'retired in v2.0; shape is never silently mutated across themes',
};

function validateDiagramSpec(spec) {
  if (!spec || typeof spec !== 'object' || Array.isArray(spec)) {
    throw new SlotSpecError('Diagram Slot Spec must be a JSON object.');
  }
  if (spec.engine !== undefined && spec.engine !== 'diagram') {
    throw new SlotSpecError(`Invalid engine '${spec.engine}' for diagram slot; expected 'diagram'.`, {
      path: 'spec.engine',
    });
  }
  if (spec.density !== undefined && spec.density !== '读' && spec.density !== '讲') {
    throw new SlotSpecError(`Invalid density '${spec.density}'; allowed values: ['读', '讲'].`, {
      path: 'spec.density',
    });
  }
  const mode = spec.mode || 'anchored';
  if (!DIAGRAM_MODES.includes(mode)) {
    throw new SlotSpecError(
      `Unsupported diagram mode: '${mode}'. Allowed modes: [${DIAGRAM_MODES.join(', ')}].`,
      { mode, allowed_modes: DIAGRAM_MODES }
    );
  }

  const topHints =
    mode === 'anchored'
      ? {
          box: 'only supported in mode="elk"',
          direction: 'only supported in mode="elk"',
          edgeRouting: 'only supported in mode="elk"',
          nodeSpacing: 'only supported in mode="elk"',
          layerSpacing: 'only supported in mode="elk"',
        }
      : {
          annotations: 'only supported in mode="anchored"',
        };
  assertAllowedKeys(
    spec,
    mode === 'anchored' ? ANCHORED_TOP_KEYS : ELK_TOP_KEYS,
    `diagram spec (mode='${mode}')`,
    topHints
  );

  if (spec.canvas !== undefined) validateCanvas(spec.canvas, 'spec.canvas');
  if (mode === 'elk') {
    if (spec.box !== undefined) validateBox(spec.box, 'spec.box');
    if (spec.direction !== undefined && !ALLOWED_DIRECTIONS.includes(spec.direction)) {
      throw new SlotSpecError(
        `Invalid direction '${spec.direction}'. Allowed values: [${ALLOWED_DIRECTIONS.join(', ')}].`,
        { path: 'spec.direction', allowed_values: ALLOWED_DIRECTIONS }
      );
    }
    if (spec.edgeRouting !== undefined && !ALLOWED_ROUTINGS.includes(spec.edgeRouting)) {
      throw new SlotSpecError(
        `Invalid edgeRouting '${spec.edgeRouting}'. Allowed values: [${ALLOWED_ROUTINGS.join(', ')}].`,
        { path: 'spec.edgeRouting', allowed_values: ALLOWED_ROUTINGS }
      );
    }
  }

  if (spec.nodes !== undefined && !Array.isArray(spec.nodes)) {
    throw new SlotSpecError("spec.nodes must be an array.", { path: 'spec.nodes' });
  }
  const nodeAllowed = mode === 'anchored' ? ANCHORED_NODE_KEYS : ELK_NODE_KEYS;
  const nodeHints =
    mode === 'anchored'
      ? { ...RETIRED_NODE_HINTS, maxTextWidth: 'only supported in mode="elk"' }
      : { ...RETIRED_NODE_HINTS, cx: 'only supported in mode="anchored"', cy: 'only supported in mode="anchored"' };

  for (let i = 0; i < (spec.nodes || []).length; i++) {
    const n = spec.nodes[i];
    const ctx = `spec.nodes[${i}] (mode='${mode}')`;
    assertAllowedKeys(n, nodeAllowed, ctx, nodeHints);
    if (typeof n.id !== 'string' || !n.id.trim()) {
      throw new SlotSpecError(`${ctx}.id must be a non-empty string.`, { path: `${ctx}.id` });
    }
    if (n.role !== undefined && !ALLOWED_ROLES.includes(n.role)) {
      throw new SlotSpecError(
        `Invalid role '${n.role}' in ${ctx}. Allowed roles: [${ALLOWED_ROLES.join(', ')}].`,
        { path: `${ctx}.role`, invalid_value: n.role, allowed_values: ALLOWED_ROLES }
      );
    }
    if (n.shape !== undefined && !ALLOWED_SHAPES.includes(n.shape)) {
      throw new SlotSpecError(
        `Invalid shape '${n.shape}' in ${ctx}. Allowed shapes: [${ALLOWED_SHAPES.join(', ')}].`,
        { path: `${ctx}.shape`, invalid_value: n.shape, allowed_values: ALLOWED_SHAPES }
      );
    }
    if (mode === 'anchored') {
      for (const k of ['cx', 'cy', 'w', 'h']) {
        if (typeof n[k] !== 'number' || !Number.isFinite(n[k])) {
          throw new SlotSpecError(`${ctx}.${k} must be a finite number in mode="anchored".`, {
            path: `${ctx}.${k}`,
          });
        }
      }
      if (n.w <= 0 || n.h <= 0) {
        throw new SlotSpecError(`${ctx}.w and ${ctx}.h must be positive numbers.`, { path: ctx });
      }
    }
  }

  if (spec.edges !== undefined && !Array.isArray(spec.edges)) {
    throw new SlotSpecError("spec.edges must be an array.", { path: 'spec.edges' });
  }
  const edgeAllowed = mode === 'anchored' ? ANCHORED_EDGE_KEYS : ELK_EDGE_KEYS;
  const edgeHints =
    mode === 'elk'
      ? {
          gap: 'only supported in mode="anchored"',
          fromAnchor: 'only supported in mode="anchored"',
          toAnchor: 'only supported in mode="anchored"',
          bidirectional: 'only supported in mode="anchored"',
          curve: 'only supported in mode="anchored"',
          labelX: 'only supported in mode="anchored"',
          labelY: 'only supported in mode="anchored"',
          labelDx: 'only supported in mode="anchored"',
          labelDy: 'only supported in mode="anchored"',
          labelAnchor: 'only supported in mode="anchored"',
        }
      : null;

  for (let i = 0; i < (spec.edges || []).length; i++) {
    const e = spec.edges[i];
    const ctx = `spec.edges[${i}] (mode='${mode}')`;
    assertAllowedKeys(e, edgeAllowed, ctx, edgeHints);
    if (typeof e.from !== 'string' || !e.from.trim() || typeof e.to !== 'string' || !e.to.trim()) {
      throw new SlotSpecError(`${ctx} requires non-empty string 'from' and 'to' node IDs.`, { path: ctx });
    }
    if (mode === 'anchored') {
      if (e.fromAnchor !== undefined && !ALLOWED_ANCHORS.includes(e.fromAnchor)) {
        throw new SlotSpecError(
          `Invalid fromAnchor '${e.fromAnchor}' in ${ctx}. Allowed values: [${ALLOWED_ANCHORS.join(', ')}].`,
          { path: `${ctx}.fromAnchor`, allowed_values: ALLOWED_ANCHORS }
        );
      }
      if (e.toAnchor !== undefined && !ALLOWED_ANCHORS.includes(e.toAnchor)) {
        throw new SlotSpecError(
          `Invalid toAnchor '${e.toAnchor}' in ${ctx}. Allowed values: [${ALLOWED_ANCHORS.join(', ')}].`,
          { path: `${ctx}.toAnchor`, allowed_values: ALLOWED_ANCHORS }
        );
      }
      if (e.labelAnchor !== undefined && !ALLOWED_TEXT_ANCHORS.includes(e.labelAnchor)) {
        throw new SlotSpecError(
          `Invalid labelAnchor '${e.labelAnchor}' in ${ctx}. Allowed values: [${ALLOWED_TEXT_ANCHORS.join(', ')}].`,
          { path: `${ctx}.labelAnchor`, allowed_values: ALLOWED_TEXT_ANCHORS }
        );
      }
      if (e.curve !== undefined) {
        assertAllowedKeys(e.curve, CURVE_KEYS, `${ctx}.curve`);
      }
    }
  }

  if (mode === 'anchored' && spec.annotations !== undefined) {
    if (!Array.isArray(spec.annotations)) {
      throw new SlotSpecError('spec.annotations must be an array.', { path: 'spec.annotations' });
    }
    for (let i = 0; i < spec.annotations.length; i++) {
      const a = spec.annotations[i];
      const ctx = `spec.annotations[${i}]`;
      assertAllowedKeys(a, ANNOTATION_KEYS, ctx);
      if (a.anchor !== undefined && !ALLOWED_TEXT_ANCHORS.includes(a.anchor)) {
        throw new SlotSpecError(
          `Invalid anchor '${a.anchor}' in ${ctx}. Allowed values: [${ALLOWED_TEXT_ANCHORS.join(', ')}].`,
          { path: `${ctx}.anchor`, allowed_values: ALLOWED_TEXT_ANCHORS }
        );
      }
    }
  }

  return mode;
}

function resolveNodeFonts(node) {
  return {
    labelSize: node.labelSize || (node.role === 'hub' ? DEFAULT_HUB_LABEL_SIZE : DEFAULT_NODE_LABEL_SIZE),
    subSize: node.subSize || DEFAULT_SUBLABEL_SIZE,
  };
}

function norm(dx, dy) {
  const len = Math.hypot(dx, dy) || 1;
  return [dx / len, dy / len, len];
}

function anchorPoint(node, anchor) {
  const hw = node.w / 2;
  const hh = node.h / 2;
  if (anchor === 'top') return [node.cx, node.cy - hh];
  if (anchor === 'bottom') return [node.cx, node.cy + hh];
  if (anchor === 'left') return [node.cx - hw, node.cy];
  if (anchor === 'right') return [node.cx + hw, node.cy];
  return null;
}

function boundaryPoint(node, tx, ty, explicitAnchor = 'auto') {
  if (explicitAnchor && explicitAnchor !== 'auto') {
    const pt = anchorPoint(node, explicitAnchor);
    if (pt) return pt;
  }
  const dx = tx - node.cx;
  const dy = ty - node.cy;
  if (Math.abs(dx) < 1e-6 && Math.abs(dy) < 1e-6) {
    return [node.cx, node.cy];
  }
  const hw = node.w / 2;
  const hh = node.h / 2;
  const shape = node.shape || 'rect';
  if (shape === 'circle') {
    const r = Math.min(hw, hh);
    const [ux, uy] = norm(dx, dy);
    return [node.cx + ux * r, node.cy + uy * r];
  }
  if (shape === 'ellipse') {
    const denom = Math.hypot(dx / hw, dy / hh) || 1;
    return [node.cx + dx / denom, node.cy + dy / denom];
  }
  if (shape === 'pill') {
    const r = Math.min(hw, hh);
    const straightHalf = Math.max(0, hw - r);
    const tY = Math.abs(dy) > 1e-6 ? hh / Math.abs(dy) : Infinity;
    const hitX = dx * tY;
    if (Math.abs(hitX) <= straightHalf) {
      return [node.cx + hitX, node.cy + dy * tY];
    }
    const capCx = node.cx + Math.sign(dx) * straightHalf;
    const [ux, uy] = norm(dx, dy);
    const ocx = node.cx - capCx;
    const b = ocx * ux;
    const c = ocx * ocx - r * r;
    const disc = Math.max(0, b * b - c);
    const t = -b + Math.sqrt(disc);
    return [node.cx + ux * t, node.cy + uy * t];
  }
  const sx = Math.abs(dx) > 1e-6 ? hw / Math.abs(dx) : Infinity;
  const sy = Math.abs(dy) > 1e-6 ? hh / Math.abs(dy) : Infinity;
  const t = Math.min(sx, sy);
  return [node.cx + dx * t, node.cy + dy * t];
}

function arrowPolygon(tipX, tipY, ux, uy, len = 12, halfW = 5.2) {
  const bx = tipX - ux * len;
  const by = tipY - uy * len;
  const px = -uy;
  const py = ux;
  const p1 = `${tipX.toFixed(1)},${tipY.toFixed(1)}`;
  const p2 = `${(bx + px * halfW).toFixed(1)},${(by + py * halfW).toFixed(1)}`;
  const p3 = `${(bx - px * halfW).toFixed(1)},${(by - py * halfW).toFixed(1)}`;
  return `${p1} ${p2} ${p3}`;
}

function nodeColors(node, theme) {
  const role = node.role || 'node';
  const isAccentBorder = Boolean(node.accent);
  const baseStrokeW = theme.nodeStrokeWidth;
  const rx = theme.nodeRadius;

  if (role === 'hub') {
    return {
      fill: 'var(--hub-bg)',
      stroke: 'none',
      strokeW: 0,
      titleFill: 'var(--hub-ink)',
      subFill: 'var(--hub-sub)',
      rx,
    };
  }
  if (role === 'accent') {
    return {
      fill: 'var(--accent)',
      stroke: 'none',
      strokeW: 0,
      titleFill: 'var(--accent-ink)',
      subFill: 'var(--accent-ink)',
      rx,
    };
  }

  const isMuted = role === 'muted';
  let strokeW = isAccentBorder ? Math.max(1.6, baseStrokeW) : baseStrokeW;
  let stroke = isAccentBorder ? 'var(--accent)' : (strokeW > 0 ? (isMuted ? 'var(--line-soft)' : 'var(--line)') : 'none');
  if (node.dashed && strokeW === 0) {
    strokeW = 1.2;
    stroke = isMuted ? 'var(--line-soft)' : 'var(--line)';
  }
  return {
    fill: isMuted ? 'var(--surface-muted)' : 'var(--surface)',
    stroke,
    strokeW,
    titleFill: 'var(--ink)',
    subFill: 'var(--ink-2)',
    rx,
  };
}

function renderNode(node, theme) {
  const { fill, stroke, strokeW, titleFill, subFill, rx } = nodeColors(node, theme);
  const x = node.cx - node.w / 2;
  const y = node.cy - node.h / 2;
  const shape = node.shape || 'rect';
  const strokeAttr = strokeW > 0 && stroke !== 'none'
    ? `stroke="${stroke}" stroke-width="${strokeW}"`
    : 'stroke="none"';
  const dashAttr = node.dashed ? ' stroke-dasharray="6 4"' : '';

  let shapeSvg = '';
  if (shape === 'circle') {
    const r = Math.min(node.w, node.h) / 2;
    shapeSvg = `<circle cx="${node.cx.toFixed(1)}" cy="${node.cy.toFixed(1)}" r="${r.toFixed(1)}" fill="${fill}" ${strokeAttr}${dashAttr}/>`;
  } else if (shape === 'ellipse') {
    shapeSvg = `<ellipse cx="${node.cx.toFixed(1)}" cy="${node.cy.toFixed(1)}" rx="${(node.w / 2).toFixed(1)}" ry="${(node.h / 2).toFixed(1)}" fill="${fill}" ${strokeAttr}${dashAttr}/>`;
  } else {
    const corner = shape === 'pill' ? Math.min(node.w, node.h) / 2 : rx;
    shapeSvg = `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${node.w.toFixed(1)}" height="${node.h.toFixed(1)}" rx="${corner.toFixed(1)}" fill="${fill}" ${strokeAttr}${dashAttr}/>`;
  }

  const { labelSize, subSize } = resolveNodeFonts(node);
  const hasSub = Boolean(node.sublabel && String(node.sublabel).trim());
  const horizInset = shape === 'ellipse' || shape === 'circle' ? Math.max(28, Math.round(node.w * 0.22)) : 28;
  const innerW = Math.max(labelSize * 2.4, node.w - horizInset);
  const titleLines = node.label ? wrapSlotLines(node.label, innerW, labelSize, hasSub ? 2 : 3) : [];
  const subLines = hasSub ? wrapSlotLines(node.sublabel, innerW, subSize, 2) : [];

  const lines = [shapeSvg];
  if (titleLines.length <= 1 && subLines.length <= 1) {
    const titleY = hasSub ? node.cy - 9 : node.cy + labelSize * 0.34;
    const subY = node.cy + 23;
    if (titleLines.length === 1 && titleLines[0]) {
      lines.push(
        `<text x="${node.cx.toFixed(1)}" y="${titleY.toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${labelSize}" font-weight="700" fill="${titleFill}">${esc(titleLines[0])}</text>`
      );
    }
    if (hasSub && subLines[0]) {
      lines.push(
        `<text x="${node.cx.toFixed(1)}" y="${subY.toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${subSize}" font-weight="400" fill="${subFill}">${esc(subLines[0])}</text>`
      );
    }
    return lines.join('\n  ');
  }

  const titleStep = Math.round(labelSize * 1.28);
  const subStep = Math.round(subSize * 1.32);
  const titleBlockH = titleLines.length ? labelSize + (titleLines.length - 1) * titleStep : 0;
  const subBlockH = subLines.length ? subSize + (subLines.length - 1) * subStep : 0;
  const interGap = titleLines.length && subLines.length ? 10 : 0;
  const totalTextH = titleBlockH + interGap + subBlockH;
  const blockTop = node.cy - totalTextH / 2;

  if (titleLines.length) {
    const firstBaseY = blockTop + labelSize * 0.84;
    if (titleLines.length === 1) {
      lines.push(
        `<text x="${node.cx.toFixed(1)}" y="${firstBaseY.toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${labelSize}" font-weight="700" fill="${titleFill}">${esc(titleLines[0])}</text>`
      );
    } else {
      const tspans = titleLines
        .map((ln, idx) => `<tspan x="${node.cx.toFixed(1)}" dy="${idx === 0 ? 0 : titleStep}">${esc(ln)}</tspan>`)
        .join('');
      lines.push(
        `<text x="${node.cx.toFixed(1)}" y="${firstBaseY.toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${labelSize}" font-weight="700" fill="${titleFill}">${tspans}</text>`
      );
    }
  }
  if (subLines.length) {
    const subFirstY = blockTop + titleBlockH + interGap + subSize * 0.84;
    if (subLines.length === 1) {
      lines.push(
        `<text x="${node.cx.toFixed(1)}" y="${subFirstY.toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${subSize}" font-weight="400" fill="${subFill}">${esc(subLines[0])}</text>`
      );
    } else {
      const tspans = subLines
        .map((ln, idx) => `<tspan x="${node.cx.toFixed(1)}" dy="${idx === 0 ? 0 : subStep}">${esc(ln)}</tspan>`)
        .join('');
      lines.push(
        `<text x="${node.cx.toFixed(1)}" y="${subFirstY.toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${subSize}" font-weight="400" fill="${subFill}">${tspans}</text>`
      );
    }
  }
  return lines.join('\n  ');
}

function renderMultilineLabel(label, x, y, anchor, color, size = DEFAULT_EDGE_LABEL_SIZE, maxWidthPx = 280) {
  const parts = wrapSlotLines(String(label), maxWidthPx, size, 3);
  if (parts.length === 1) {
    return `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" text-anchor="${anchor}" font-family="var(--font-sans)" font-size="${size}" font-weight="600" fill="${color}">${esc(parts[0])}</text>`;
  }
  const tspans = parts
    .map((line, idx) => `<tspan x="${x.toFixed(1)}" dy="${idx === 0 ? 0 : Math.round(size * 1.45)}">${esc(line)}</tspan>`)
    .join('');
  return `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" text-anchor="${anchor}" font-family="var(--font-sans)" font-size="${size}" font-weight="600" fill="${color}">${tspans}</text>`;
}

function compileAnchored(spec, theme, floor) {
  const fontSizes = [];
  const nodesMap = new Map();
  const renderedNodes = [];
  for (const n of spec.nodes || []) {
    const node = { ...n };
    const { labelSize, subSize } = resolveNodeFonts(node);
    if (node.label) fontSizes.push(labelSize);
    if (node.sublabel && String(node.sublabel).trim()) fontSizes.push(subSize);
    nodesMap.set(node.id, node);
    renderedNodes.push(renderNode(node, theme));
  }

  const renderedEdges = [];
  for (const edge of spec.edges || []) {
    const src = nodesMap.get(edge.from);
    const dst = nodesMap.get(edge.to);
    if (!src || !dst) {
      throw new SlotSpecError(`Edge references missing node: ${edge.from} -> ${edge.to}`);
    }

    const gap = edge.gap ?? 6;
    const stroke = edge.accent ? 'var(--accent)' : 'var(--line)';
    const strokeW = edge.accent ? 1.8 : 1.5;
    const dash = edge.dashed ? ' stroke-dasharray="5 4"' : '';
    const edgeFontSize = edge.labelSize || DEFAULT_EDGE_LABEL_SIZE;

    if (edge.curve) {
      const c1x = edge.curve.cx1 ?? (src.cx + dst.cx) / 2 + (edge.curve.offsetX || 0);
      const c1y = edge.curve.cy1 ?? src.cy;
      const c2x = edge.curve.cx2 ?? c1x;
      const c2y = edge.curve.cy2 ?? dst.cy;
      const [sx, sy] = boundaryPoint(src, c1x, c1y, edge.fromAnchor);
      const [ex, ey] = boundaryPoint(dst, c2x, c2y, edge.toAnchor);
      const [sux, suy] = norm(c1x - sx, c1y - sy);
      const [eux, euy] = norm(ex - c2x, ey - c2y);

      const pStartX = sx + sux * gap;
      const pStartY = sy + suy * gap;
      const tipX = ex - eux * gap;
      const tipY = ey - euy * gap;
      const lineEndX = tipX - eux * 8;
      const lineEndY = tipY - euy * 8;

      renderedEdges.push(
        `<path d="M ${pStartX.toFixed(1)} ${pStartY.toFixed(1)} C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${lineEndX.toFixed(1)} ${lineEndY.toFixed(1)}" stroke="${stroke}" stroke-width="${strokeW}" fill="none"${dash}/>`
      );
      renderedEdges.push(`<polygon points="${arrowPolygon(tipX, tipY, eux, euy)}" fill="${stroke}"/>`);
      if (edge.bidirectional) {
        renderedEdges.push(`<polygon points="${arrowPolygon(pStartX, pStartY, -sux, -suy)}" fill="${stroke}"/>`);
      }
      if (edge.label) {
        fontSizes.push(edgeFontSize);
        const lx = edge.labelX ?? (0.125 * pStartX + 0.375 * c1x + 0.375 * c2x + 0.125 * tipX) - 18;
        const ly = edge.labelY ?? (0.125 * pStartY + 0.375 * c1y + 0.375 * c2y + 0.125 * tipY);
        renderedEdges.push(
          renderMultilineLabel(
            edge.label,
            lx,
            ly,
            edge.labelAnchor || 'end',
            edge.accent ? 'var(--accent)' : 'var(--ink-2)',
            edgeFontSize
          )
        );
      }
      continue;
    }

    const [sx, sy] = boundaryPoint(src, dst.cx, dst.cy, edge.fromAnchor);
    const [ex, ey] = boundaryPoint(dst, src.cx, src.cy, edge.toAnchor);
    const [ux, uy] = norm(ex - sx, ey - sy);

    const pStartX = sx + ux * gap;
    const pStartY = sy + uy * gap;
    const tipX = ex - ux * gap;
    const tipY = ey - uy * gap;
    const lineStartX = edge.bidirectional ? pStartX + ux * 8 : pStartX;
    const lineStartY = edge.bidirectional ? pStartY + uy * 8 : pStartY;
    const lineEndX = tipX - ux * 8;
    const lineEndY = tipY - uy * 8;

    renderedEdges.push(
      `<line x1="${lineStartX.toFixed(1)}" y1="${lineStartY.toFixed(1)}" x2="${lineEndX.toFixed(1)}" y2="${lineEndY.toFixed(1)}" stroke="${stroke}" stroke-width="${strokeW}"${dash}/>`
    );
    renderedEdges.push(`<polygon points="${arrowPolygon(tipX, tipY, ux, uy)}" fill="${stroke}"/>`);
    if (edge.bidirectional) {
      renderedEdges.push(`<polygon points="${arrowPolygon(pStartX, pStartY, -ux, -uy)}" fill="${stroke}"/>`);
    }
    if (edge.label) {
      fontSizes.push(edgeFontSize);
      const lx = edge.labelX ?? (pStartX + tipX) / 2 + (edge.labelDx || 0);
      const ly = edge.labelY ?? (pStartY + tipY) / 2 + (edge.labelDy || -10);
      renderedEdges.push(
        renderMultilineLabel(
          edge.label,
          lx,
          ly,
          edge.labelAnchor || 'middle',
          edge.accent ? 'var(--accent)' : 'var(--ink-2)',
          edgeFontSize
        )
      );
    }
  }

  const extras = (spec.annotations || []).map((a) => {
    const aSize = a.size || DEFAULT_ANNOTATION_SIZE;
    fontSizes.push(aSize);
    const labelSvg = renderMultilineLabel(
      a.text,
      a.x,
      a.y,
      a.anchor || 'middle',
      a.accent ? 'var(--accent)' : 'var(--ink-2)',
      aSize
    );
    if (!a.halo) return labelSvg;
    const estW = Math.max(120, Math.ceil(estimateTextPx(a.text, aSize)) + 24);
    const hx = a.anchor === 'start' ? a.x - 10 : a.anchor === 'end' ? a.x - estW + 10 : a.x - estW / 2;
    const hy = a.y - aSize - 4;
    const haloRx = Math.min(6, Math.round(theme.nodeRadius));
    return `<rect x="${hx.toFixed(1)}" y="${hy.toFixed(1)}" width="${estW.toFixed(1)}" height="${(aSize + 14).toFixed(1)}" rx="${haloRx}" fill="var(--bg)" stroke="none"/>\n  ${labelSvg}`;
  });

  if (fontSizes.length > 0) {
    const minFont = Math.min(...fontSizes);
    if (minFont < floor) {
      throw new ReadabilityError({
        ok: false,
        code: 'LAYOUT_ASPECT_MISMATCH',
        mode: floor >= 14 ? '讲' : '读',
        floor,
        scale: 1,
        text_scale: 1,
        min_base_font: minFont,
        min_effective_font: minFont,
        hint: `Anchored diagram text font-size (${minFont}px) is below readability floor (${floor}px).`,
      });
    }
  }

  return [...renderedEdges, ...renderedNodes, ...extras].join('\n  ');
}

async function compileElk(spec, theme, floor, options = {}) {
  const elk = new ELK();
  const box = spec.box || defaultSlotBox(spec, options);
  const direction = spec.direction || (box.height > box.width ? 'DOWN' : 'RIGHT');
  const fontCandidates = [];

  const sizedNodes = (spec.nodes || []).map((n) => {
    const { labelSize, subSize } = resolveNodeFonts(n);
    const hasSub = Boolean(n.sublabel && String(n.sublabel).trim());
    if (n.label) fontCandidates.push(labelSize);
    if (hasSub) fontCandidates.push(subSize);
    const maxSingleLineW = n.maxTextWidth ?? Math.max((n.w || 250) - 32, 320);
    const titleLines = n.label ? wrapSlotLines(n.label, maxSingleLineW, labelSize, hasSub ? 2 : 3) : [];
    const subLines = hasSub ? wrapSlotLines(n.sublabel, maxSingleLineW, subSize, 2) : [];
    const maxTitleW = titleLines.length ? Math.max(...titleLines.map((l) => estimateTextPx(l, labelSize))) : 0;
    const maxSubW = subLines.length ? Math.max(...subLines.map((l) => estimateTextPx(l, subSize))) : 0;
    const minW = Math.ceil(Math.max(maxTitleW, maxSubW) + 68);
    const extraTitleH = Math.max(0, titleLines.length - 1) * Math.round(labelSize * 1.3);
    const extraSubH = Math.max(0, subLines.length - 1) * Math.round(subSize * 1.32);
    return {
      ...n,
      labelSize,
      subSize,
      _w: Math.max(n.w || 250, minW),
      _h: Math.max(n.h || 110, 114 + extraTitleH + extraSubH),
    };
  });

  const nodeIds = new Set(sizedNodes.map((n) => n.id));
  for (const e of spec.edges || []) {
    if (!nodeIds.has(e.from) || !nodeIds.has(e.to)) {
      throw new SlotSpecError(`Edge references missing node: ${e.from} -> ${e.to}`);
    }
    if (e.label) fontCandidates.push(e.labelSize || DEFAULT_EDGE_LABEL_SIZE);
  }

  const graph = {
    id: 'root',
    layoutOptions: {
      'elk.algorithm': 'layered',
      'elk.direction': direction,
      'elk.edgeRouting': spec.edgeRouting || 'ORTHOGONAL',
      'elk.spacing.nodeNode': String(spec.nodeSpacing ?? 76),
      'elk.layered.spacing.nodeNodeBetweenLayers': String(spec.layerSpacing ?? 92),
      'elk.layered.spacing.edgeNodeBetweenLayers': '44',
      'elk.spacing.edgeNode': '40',
      'elk.padding': '[top=24,left=20,bottom=24,right=20]',
    },
    children: sizedNodes.map((n) => ({
      id: n.id,
      width: n._w,
      height: n._h,
    })),
    edges: (spec.edges || []).map((e, i) => {
      const eFont = e.labelSize || DEFAULT_EDGE_LABEL_SIZE;
      return {
        id: `e_${i}`,
        sources: [e.from],
        targets: [e.to],
        labels: e.label ? [{ text: e.label, width: Math.ceil(estimateTextPx(e.label, eFont) + 28), height: 30 }] : [],
      };
    }),
  };

  const laidOut = await elk.layout(graph);
  const gw = laidOut.width || 1000;
  const gh = laidOut.height || 600;
  const scale = Math.min(1.08, box.width / gw, box.height / gh);
  const textScale = Math.min(1, scale);

  if (fontCandidates.length > 0) {
    const minBaseFont = Math.min(...fontCandidates);
    const minEffective = minBaseFont * textScale;
    if (minEffective < floor) {
      throw new ReadabilityError({
        ok: false,
        code: 'LAYOUT_ASPECT_MISMATCH',
        mode: floor >= 14 ? '讲' : '读',
        floor,
        scale: Number(scale.toFixed(4)),
        text_scale: Number(textScale.toFixed(4)),
        min_base_font: minBaseFont,
        min_effective_font: Number(minEffective.toFixed(2)),
        direction,
        graph_bbox: { width: Math.round(gw), height: Math.round(gh) },
        box,
        aspect_ratio_graph: Number((gw / Math.max(gh, 1)).toFixed(2)),
        aspect_ratio_box: Number((box.width / Math.max(box.height, 1)).toFixed(2)),
        hint: `ELK layout (${direction}) shrinks text to ${minEffective.toFixed(1)}px (< ${floor}px floor); switch direction (e.g. DOWN), split layers, or enlarge box.`,
      });
    }
  }

  const offX = box.x + (box.width - gw * scale) / 2;
  const offY = box.y + (box.height - gh * scale) / 2;

  const nodeSvgs = (laidOut.children || []).map((c) => {
    const orig = sizedNodes.find((n) => n.id === c.id) || {};
    const node = {
      ...orig,
      labelSize: Math.round(orig.labelSize * textScale),
      subSize: Math.round(orig.subSize * textScale),
      cx: offX + (c.x + c.width / 2) * scale,
      cy: offY + (c.y + c.height / 2) * scale,
      w: c.width * scale,
      h: c.height * scale,
      shape: orig.shape || 'rect',
    };
    return renderNode(node, theme);
  });

  const edgeSvgs = [];
  for (const e of laidOut.edges || []) {
    const orig = (spec.edges || [])[Number(e.id.replace('e_', ''))] || {};
    const sec = (e.sections && e.sections[0]) || null;
    if (!sec) continue;
    const pts = [sec.startPoint, ...(sec.bendPoints || []), sec.endPoint].map((p) => [
      offX + p.x * scale,
      offY + p.y * scale,
    ]);
    const stroke = orig.accent ? 'var(--accent)' : 'var(--line)';
    const strokeW = orig.accent ? 2.0 : 1.5;
    const dash = orig.dashed ? ' stroke-dasharray="5 4"' : '';

    const last = pts[pts.length - 1];
    const prev = pts[pts.length - 2];
    const [ux, uy] = norm(last[0] - prev[0], last[1] - prev[1]);
    const tipX = last[0] - ux * 3;
    const tipY = last[1] - uy * 3;
    const trimmedLast = [tipX - ux * 8, tipY - uy * 8];
    const polyPts = [...pts.slice(0, -1), trimmedLast]
      .map(([px, py]) => `${px.toFixed(1)},${py.toFixed(1)}`)
      .join(' ');

    edgeSvgs.push(
      `<polyline points="${polyPts}" stroke="${stroke}" stroke-width="${strokeW}" fill="none"${dash}/>`
    );
    edgeSvgs.push(`<polygon points="${arrowPolygon(tipX, tipY, ux, uy)}" fill="${stroke}"/>`);

    if (orig.label) {
      const lbl = (e.labels && e.labels[0]) || null;
      const lx = lbl ? offX + (lbl.x + lbl.width / 2) * scale : (pts[0][0] + last[0]) / 2;
      const ly = lbl ? offY + (lbl.y + lbl.height / 2) * scale : (pts[0][1] + last[1]) / 2;
      const eFont = orig.labelSize || DEFAULT_EDGE_LABEL_SIZE;
      const lblFontSize = Math.round(eFont * textScale);
      const pillW = Math.ceil((estimateTextPx(orig.label, eFont) + 28) * scale);
      const pillH = Math.round(28 * scale);
      const pillRx = Math.min(Math.round(pillH / 2), Math.round(theme.nodeRadius));
      edgeSvgs.push(
        `<rect x="${(lx - pillW / 2).toFixed(1)}" y="${(ly - pillH / 2).toFixed(1)}" width="${pillW}" height="${pillH}" rx="${pillRx}" fill="var(--bg)" stroke="${orig.accent ? 'var(--accent)' : 'var(--line-soft)'}" stroke-width="1"/>`
      );
      edgeSvgs.push(
        `<text x="${lx.toFixed(1)}" y="${(ly + lblFontSize * 0.36).toFixed(1)}" text-anchor="middle" font-family="var(--font-sans)" font-size="${lblFontSize}" font-weight="600" fill="${orig.accent ? 'var(--accent)' : 'var(--ink-2)'}">${esc(orig.label)}</text>`
      );
    }
  }

  return [...edgeSvgs, ...nodeSvgs].join('\n  ');
}

export async function compileDiagramSlot(spec, themeOrPath, options = {}) {
  const t0 = performance.now();
  const mode = validateDiagramSpec(spec);
  const theme = typeof themeOrPath === 'string' || !themeOrPath ? loadTheme(themeOrPath) : themeOrPath;
  const densityMode = options.density || spec.density || theme.densityDefault || '读';
  const floor = options.floor ?? readabilityFloor(densityMode);
  const inner = mode === 'elk'
    ? await compileElk(spec, theme, floor, options)
    : compileAnchored(spec, theme, floor);
  const slotHash = computeSlotHash(inner);
  const ms = Math.round(performance.now() - t0);
  const svg = `<g data-slot-id="${esc(spec.slot_id || 'diagram_01')}" data-slot-engine="diagram" data-slot-hash="${slotHash}" data-diagram-mode="${esc(mode)}" data-theme="${esc(theme.name)}">\n  ${inner}\n</g>`;
  return { svg, ms, theme, slotHash };
}

if (isMainEntry(import.meta.url)) {
  await runSlotCli(compileDiagramSlot, 'diagram');
}

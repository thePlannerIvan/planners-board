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
  computeSlotHash,
  esc,
  estimateTextPx,
  isMainEntry,
  readabilityFloor,
  runSlotCli,
  wrapSlotLines,
} from './slot_utils.mjs';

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

function effectiveShape(node, theme) {
  let shape = node.shape || 'rect';
  if (theme.surfaceMode === 'bento' && shape === 'ellipse' && node.allowBentoCard !== false) {
    shape = 'pill';
  }
  return shape;
}

function boundaryPoint(node, tx, ty, explicitAnchor = 'auto', theme = null) {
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
  const shape = theme ? effectiveShape(node, theme) : (node.shape || 'rect');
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
  const mode = theme.surfaceMode;
  const role = node.role || 'node';
  const isAccent = Boolean(node.accent || role === 'apex');
  const isHub = role === 'hub';
  const isCallout = role === 'callout';

  let fill = 'var(--surface)';
  let stroke = isAccent ? 'var(--accent)' : 'var(--line)';
  let strokeW = isAccent ? Math.max(1.6, theme.strokeWidth) : theme.strokeWidth;
  let titleFill = 'var(--ink)';
  let subFill = 'var(--ink-2)';
  let rx = theme.radius;

  if (mode === 'bento') {
    if (node.surface === 'muted' || isCallout) {
      fill = 'var(--surface-muted)';
    }
    stroke = isAccent ? 'var(--accent)' : 'var(--line-soft)';
    strokeW = isAccent ? 1.6 : (node.border === false ? 0 : 1);
    rx = Math.max(14, theme.radius);
  } else if (mode === 'dark-cockpit') {
    if (isCallout) fill = 'var(--surface-muted)';
    stroke = isAccent ? 'var(--accent)' : 'var(--line)';
    strokeW = isAccent ? 1.8 : Math.max(1.2, theme.strokeWidth);
    rx = Math.max(10, theme.radius);
  }

  if (isHub) {
    fill = 'var(--hub-bg)';
    stroke = 'none';
    strokeW = 0;
    titleFill = 'var(--hub-ink)';
    subFill = 'var(--hub-sub)';
  } else if (role === 'accent' || node.tone === 'accent-solid' || node.fill === 'accent') {
    fill = 'var(--accent)';
    stroke = 'none';
    strokeW = 0;
    titleFill = 'var(--accent-ink)';
    subFill = 'var(--accent-ink)';
  } else if (role === 'pill') {
    if (node.tone === 'solid') {
      fill = 'var(--hub-bg)';
      stroke = 'none';
      strokeW = 0;
      titleFill = 'var(--hub-ink)';
      subFill = 'var(--hub-sub)';
    } else if (node.tone === 'accent') {
      fill = 'var(--surface)';
      stroke = 'var(--accent)';
      strokeW = 1.6;
      titleFill = 'var(--accent)';
    } else {
      fill = 'var(--surface)';
      stroke = mode === 'bento' ? 'var(--line-soft)' : 'var(--line)';
      strokeW = mode === 'bento' ? 1.2 : theme.strokeWidth;
      titleFill = 'var(--ink)';
    }
  }

  return { fill, stroke, strokeW, titleFill, subFill, rx };
}

function renderNode(node, theme) {
  const { fill, stroke, strokeW, titleFill, subFill, rx } = nodeColors(node, theme);
  const x = node.cx - node.w / 2;
  const y = node.cy - node.h / 2;
  const shape = effectiveShape(node, theme);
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

  const labelSize = node.labelSize || (node.role === 'hub' || node.role === 'apex' || node.role === 'base' ? 25 : 22);
  const subSize = node.subSize || 17;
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

function renderMultilineLabel(label, x, y, anchor, color, size = 18, maxWidthPx = 280) {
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
    const labelSize = node.labelSize || (node.role === 'hub' || node.role === 'apex' || node.role === 'base' ? 25 : 22);
    const subSize = node.subSize || 17;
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
      throw new Error(`Edge references missing node: ${edge.from} -> ${edge.to}`);
    }

    const gap = edge.gap ?? 6;
    const stroke = edge.accent ? 'var(--accent)' : 'var(--line)';
    const strokeW = edge.accent ? 1.8 : 1.5;
    const dash = edge.dashed ? ' stroke-dasharray="5 4"' : '';
    const edgeFontSize = edge.labelSize || 18;

    if (edge.curve) {
      const c1x = edge.curve.cx1 ?? (src.cx + dst.cx) / 2 + (edge.curve.offsetX || 0);
      const c1y = edge.curve.cy1 ?? src.cy;
      const c2x = edge.curve.cx2 ?? c1x;
      const c2y = edge.curve.cy2 ?? dst.cy;
      const [sx, sy] = boundaryPoint(src, c1x, c1y, edge.fromAnchor, theme);
      const [ex, ey] = boundaryPoint(dst, c2x, c2y, edge.toAnchor, theme);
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

    const [sx, sy] = boundaryPoint(src, dst.cx, dst.cy, edge.fromAnchor, theme);
    const [ex, ey] = boundaryPoint(dst, src.cx, src.cy, edge.toAnchor, theme);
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
    const aSize = a.size || 18;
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
    const estW = Math.max(120, String(a.text).length * aSize * 1.05 + 24);
    const hx = a.anchor === 'start' ? a.x - 10 : a.anchor === 'end' ? a.x - estW + 10 : a.x - estW / 2;
    const hy = a.y - aSize - 4;
    return `<rect x="${hx.toFixed(1)}" y="${hy.toFixed(1)}" width="${estW.toFixed(1)}" height="${(aSize + 14).toFixed(1)}" rx="6" fill="var(--bg)" stroke="none"/>\n  ${labelSvg}`;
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

function defaultDiagramBox(spec, options = {}) {
  const canvasW = Number(spec.canvas?.width ?? options.canvasWidth ?? 1920);
  const canvasH = Number(spec.canvas?.height ?? options.canvasHeight ?? 1080);
  const x = Math.round(canvasW * 0.05);
  const y = Math.round(canvasH * (240 / 1080));
  const width = Math.max(120, canvasW - x * 2);
  const height = Math.max(120, Math.round(canvasH * (720 / 1080)));
  return { x, y, width, height };
}

async function compileElk(spec, theme, floor, options = {}) {
  const elk = new ELK();
  const box = spec.box || defaultDiagramBox(spec, options);
  const direction = spec.direction || (box.height > box.width ? 'DOWN' : 'RIGHT');
  const fontCandidates = [];

  const sizedNodes = (spec.nodes || []).map((n) => {
    const labelSize = n.labelSize || (n.role === 'hub' || n.role === 'apex' ? 24 : 21);
    const subSize = n.subSize || 16;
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

  const edgeFontBase = 15;
  for (const e of spec.edges || []) {
    if (e.label) fontCandidates.push(edgeFontBase);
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
    edges: (spec.edges || []).map((e, i) => ({
      id: `e_${i}`,
      sources: [e.from],
      targets: [e.to],
      labels: e.label ? [{ text: e.label, width: Math.ceil(estimateTextPx(e.label, edgeFontBase) + 28), height: 30 }] : [],
    })),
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
      const lblFontSize = Math.round(edgeFontBase * textScale);
      const pillW = Math.ceil((estimateTextPx(orig.label, edgeFontBase) + 28) * scale);
      const pillH = Math.round(28 * scale);
      edgeSvgs.push(
        `<rect x="${(lx - pillW / 2).toFixed(1)}" y="${(ly - pillH / 2).toFixed(1)}" width="${pillW}" height="${pillH}" rx="${theme.surfaceMode === 'wireframe' ? 0 : 15}" fill="var(--bg)" stroke="${orig.accent ? 'var(--accent)' : 'var(--line-soft)'}" stroke-width="1"/>`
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
  const theme = typeof themeOrPath === 'string' || !themeOrPath ? loadTheme(themeOrPath) : themeOrPath;
  const densityMode = options.density || spec.density || '读';
  const floor = options.floor ?? readabilityFloor(densityMode);
  const inner = spec.mode === 'elk'
    ? await compileElk(spec, theme, floor, options)
    : compileAnchored(spec, theme, floor);
  const slotHash = computeSlotHash(inner);
  const ms = Math.round(performance.now() - t0);
  const svg = `<g data-slot-id="${esc(spec.slot_id || 'diagram_01')}" data-slot-engine="diagram" data-slot-hash="${slotHash}" data-diagram-mode="${esc(spec.mode || 'anchored')}" data-theme="${esc(theme.name)}">\n  ${inner}\n</g>`;
  return { svg, ms, theme, slotHash };
}

if (isMainEntry(import.meta.url)) {
  await runSlotCli(compileDiagramSlot, 'diagram');
}

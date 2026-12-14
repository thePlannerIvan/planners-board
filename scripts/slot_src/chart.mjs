#!/usr/bin/env node
/**
 * chart.mjs — Thin Slot Adapter for publication-grade vector charts via Vega-Lite.
 *
 * Compiles compact declarative chart JSON + tokens.css Surface Grammar into clean,
 * PPTX-compatible native SVG <g> with Direct Labeling, var(--token) theming,
 * axis-tick Text Guard annotations, and zero ghost paths.
 */
import * as vega from 'vega';
import * as vegaLite from 'vega-lite';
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
  parseXmlFragment,
  readabilityFloor,
  runSlotCli,
  serializeXmlNode,
  validateBox,
  validateCanvas,
  wrapSlotLines,
} from './slot_utils.mjs';

const ZERO_AREA_PATH_RE = /^M[-+]?[\d.]+,[-+]?[\d.]+(?:[hHvV]0)+[zZ]?$/;
const CONTINUOUS_AXIS_RE = /for a (?:linear|log|pow|sqrt|symlog|time|utc) scale/i;
const ISO_DATE_RE = /^\d{4}-\d{2}(?:-\d{2}(?:[T\s]\d{2}:\d{2}.*)?)?$/;
const GENERIC_FONTS = new Set(['sans-serif', 'serif', 'monospace', 'system-ui', 'arial', 'helvetica']);

const CHART_KINDS = ['ranked-bar', 'line', 'stacked-bar', 'grouped-bar', 'quadrant'];

const COMMON_TOP_KEYS = [
  'slot_id',
  'engine',
  'kind',
  'density',
  'box',
  'canvas',
  'data',
  'xTitle',
  'tickFontSize',
  'titleFontSize',
  'valueFontSize',
  'highlight',
];

const KIND_EXTRA_KEYS = {
  'ranked-bar': ['unit', 'xMax', 'labelFontSize', 'labelLimit'],
  line: ['unit', 'yTitle', 'yMin', 'yMax', 'xType', 'xFormat', 'seriesName', 'seriesHighlight', 'rightPadding'],
  'stacked-bar': ['unit', 'yTitle', 'yMax', 'labelFontSize', 'normalized'],
  'grouped-bar': ['unit', 'yTitle', 'yMax', 'labelFontSize'],
  quadrant: ['yTitle', 'xMin', 'xMax', 'yMin', 'yMax', 'xMid', 'yMid', 'quadFontSize', 'quadrantLabels'],
};

const ALLOWED_TOP_KEYS = Object.fromEntries(
  CHART_KINDS.map((k) => [k, new Set([...COMMON_TOP_KEYS, ...KIND_EXTRA_KEYS[k]])])
);

const ALLOWED_ROW_KEYS = {
  'ranked-bar': new Set(['label', 'value', 'highlight']),
  line: new Set(['x', 'label', 'period', 'date', 't', 'value', 'series', 'category', 'group', 'highlight']),
  'stacked-bar': new Set(['category', 'label', 'x', 'series', 'categoryGroup', 'group', 'value', 'highlight']),
  'grouped-bar': new Set(['category', 'label', 'x', 'series', 'categoryGroup', 'group', 'value', 'highlight']),
  quadrant: new Set(['label', 'x', 'y', 'size', 'highlight']),
};

function kindKeyHints(currentKind) {
  const hints = {};
  for (const otherKind of CHART_KINDS) {
    if (otherKind === currentKind) continue;
    for (const k of KIND_EXTRA_KEYS[otherKind]) {
      if (ALLOWED_TOP_KEYS[currentKind].has(k)) continue;
      if (!hints[k]) hints[k] = [];
      hints[k].push(otherKind);
    }
  }
  return Object.fromEntries(
    Object.entries(hints).map(([k, kinds]) => [k, `only supported by chart kind: ${kinds.join(', ')}`])
  );
}

function validateChartSpec(spec) {
  if (!spec || typeof spec !== 'object' || Array.isArray(spec)) {
    throw new SlotSpecError('Chart Slot Spec must be a JSON object.');
  }
  if ('verdictRail' in spec && spec.verdictRail !== undefined) {
    throw new SlotSpecError(
      'verdictRail has been retired in v2.0: chart slots stay strictly inside spec.box. Author sidebar or takeaway cards in native SVG using var(--token) styles.',
      { retired_key: 'verdictRail' }
    );
  }
  if (spec.engine !== undefined && spec.engine !== 'chart') {
    throw new SlotSpecError(`Invalid engine '${spec.engine}' for chart slot; expected 'chart'.`, {
      path: 'spec.engine',
    });
  }
  if (spec.density !== undefined && spec.density !== '读' && spec.density !== '讲') {
    throw new SlotSpecError(`Invalid density '${spec.density}'; allowed values: ['读', '讲'].`, {
      path: 'spec.density',
    });
  }
  const kind = spec.kind || 'ranked-bar';
  if (!CHART_KINDS.includes(kind)) {
    throw new SlotSpecError(
      `Unsupported chart kind: '${kind}'. Allowed kinds: [${CHART_KINDS.join(', ')}].`,
      { kind, allowed_kinds: CHART_KINDS }
    );
  }

  assertAllowedKeys(spec, ALLOWED_TOP_KEYS[kind], `chart spec (kind='${kind}')`, kindKeyHints(kind));

  if (spec.box !== undefined) validateBox(spec.box, 'spec.box');
  if (spec.canvas !== undefined) validateCanvas(spec.canvas, 'spec.canvas');

  if (!Array.isArray(spec.data)) {
    throw new SlotSpecError("Chart spec requires a 'data' array.", { path: 'spec.data' });
  }
  const rowAllowed = ALLOWED_ROW_KEYS[kind];
  for (let i = 0; i < spec.data.length; i++) {
    assertAllowedKeys(spec.data[i], rowAllowed, `spec.data[${i}] (kind='${kind}')`);
  }

  if (kind === 'line' && spec.xType !== undefined) {
    const validXTypes = ['quantitative', 'temporal', 'ordinal'];
    if (!validXTypes.includes(spec.xType)) {
      throw new SlotSpecError(
        `Invalid xType '${spec.xType}' for line chart. Allowed values: [${validXTypes.join(', ')}].`,
        { path: 'spec.xType', allowed_values: validXTypes }
      );
    }
  }

  if (kind === 'quadrant' && spec.quadrantLabels !== undefined) {
    const qRaw = spec.quadrantLabels;
    if (Array.isArray(qRaw)) {
      if (qRaw.length > 4 || qRaw.some((v) => v !== null && v !== undefined && typeof v !== 'string')) {
        throw new SlotSpecError(
          'spec.quadrantLabels array must have at most 4 string labels in visual reading order [tl, tr, bl, br].',
          { path: 'spec.quadrantLabels', allowed_keys: ['tl', 'tr', 'bl', 'br'] }
        );
      }
    } else if (qRaw && typeof qRaw === 'object') {
      assertAllowedKeys(qRaw, new Set(['tl', 'tr', 'bl', 'br']), 'spec.quadrantLabels');
    } else {
      throw new SlotSpecError(
        'spec.quadrantLabels must be an object {tl, tr, bl, br} or an array [tl, tr, bl, br].',
        { path: 'spec.quadrantLabels', allowed_keys: ['tl', 'tr', 'bl', 'br'] }
      );
    }
  }

  return kind;
}

function matchesHighlight(name, highlightSpec) {
  if (highlightSpec === undefined || highlightSpec === null || highlightSpec === '') return false;
  if (Array.isArray(highlightSpec)) return highlightSpec.includes(name);
  return name === highlightSpec;
}

function validateChartBoxAndFonts(box, plotW, plotH, fontCandidates, floor) {
  if (plotW < 120 || plotH < 80) {
    throw new ReadabilityError({
      ok: false,
      code: 'LAYOUT_ASPECT_MISMATCH',
      mode: floor >= 14 ? '讲' : '读',
      floor,
      scale: 0,
      min_effective_font: 0,
      box,
      hint: `Chart box (${box.width}x${box.height}) is too small to fit axes and labels cleanly.`,
    });
  }
  const minFont = Math.min(...fontCandidates);
  if (minFont < floor) {
    throw new ReadabilityError({
      ok: false,
      code: 'LAYOUT_ASPECT_MISMATCH',
      mode: floor >= 14 ? '讲' : '读',
      floor,
      scale: 1,
      min_base_font: minFont,
      min_effective_font: minFont,
      box,
      hint: `Chart font-size (${minFont}px) is below readability floor (${floor}px).`,
    });
  }
}

function baseChartConfig(theme) {
  return {
    font: 'var(--font-sans)',
    lineBreak: '\n',
    view: { stroke: null },
    legend: { disable: true },
    axis: {
      domainColor: 'var(--line-soft)',
      domainWidth: 1,
      gridColor: 'var(--line-soft)',
      gridOpacity: theme.gridOpacity,
      tickColor: 'var(--line-soft)',
      labelColor: 'var(--ink-2)',
      titleColor: 'var(--ink-3)',
    },
  };
}

function quantAxis({
  title = null,
  titleFontSize = 16,
  tickFontSize = 16,
  grid = true,
  domain = false,
  format = undefined,
  labelPadding = 10,
  titlePadding = 12,
}) {
  const axis = {
    title,
    labelFont: 'var(--font-num)',
    labelFontSize: tickFontSize,
    labelPadding,
    grid,
    tickCount: 5,
    ticks: false,
    domain,
  };
  if (grid) axis.gridDash = [4, 4];
  if (title) {
    axis.titleFont = 'var(--font-sans)';
    axis.titleFontSize = titleFontSize;
    axis.titlePadding = titlePadding;
  }
  if (format !== undefined) axis.format = format;
  return axis;
}

function categoryXAxis({ title = null, titleFontSize = 16, labelFontSize = 18 }) {
  return {
    title,
    titleFont: 'var(--font-sans)',
    titleFontSize,
    titlePadding: 14,
    labelFont: 'var(--font-sans)',
    labelFontSize,
    labelFontWeight: 600,
    labelColor: 'var(--ink)',
    labelAngle: 0,
    labelPadding: 14,
    ticks: false,
    domain: true,
  };
}

function wrapCategories(rawRows, boxWidth, labelFontSize) {
  const rawCats = [];
  for (const d of rawRows) {
    const cat = String(d.category ?? d.label ?? d.x ?? '').trim();
    if (!rawCats.includes(cat)) rawCats.push(cat);
  }
  const catMaxW = Math.max(96, Math.floor((boxWidth - 130) / Math.max(1, rawCats.length)) - 18);
  const catWrapMap = new Map(
    rawCats.map((cat) => [cat, wrapSlotLines(cat, catMaxW, labelFontSize, 2).join('\n')])
  );
  const hasWrappedCat = [...catWrapMap.values()].some((v) => v.includes('\n'));
  return { rawCats, catWrapMap, hasWrappedCat };
}

function buildSeriesPalette(rawRows, spec) {
  const uniqueSeries = [];
  const rowHighlightedSeries = new Set();
  for (const row of rawRows) {
    const s = String(row.series ?? row.categoryGroup ?? row.group ?? '系列').trim() || '系列';
    if (!uniqueSeries.includes(s)) uniqueSeries.push(s);
    if (row.highlight) rowHighlightedSeries.add(s);
  }
  const focusSeriesSet = new Set();
  for (const s of uniqueSeries) {
    if (matchesHighlight(s, spec.highlight) || rowHighlightedSeries.has(s)) {
      focusSeriesSet.add(s);
    }
  }
  if (focusSeriesSet.size === 0 && uniqueSeries.length > 0) {
    focusSeriesSet.add(uniqueSeries[uniqueSeries.length - 1]);
  }
  const neutrals = ['var(--ink)', 'var(--ink-3)', 'var(--line-soft)', 'var(--surface-muted)'];
  let nIdx = 0;
  const colorRange = uniqueSeries.map((s) => {
    if (focusSeriesSet.has(s)) return 'var(--accent)';
    const c = neutrals[nIdx % neutrals.length];
    nIdx += 1;
    return c;
  });
  const textRange = colorRange.map((fill) => {
    if (fill === 'var(--accent)') return 'var(--accent-ink)';
    if (fill === 'var(--ink)' || fill === 'var(--ink-3)') return 'var(--surface)';
    return 'var(--ink)';
  });
  return { uniqueSeries, focusSeriesSet, colorRange, textRange };
}

function buildRankedBarSpec(spec, theme, floor, box) {
  const cornerRadius = theme.barRadius;
  const labelFontSize = spec.labelFontSize ?? 20;
  const tickFontSize = spec.tickFontSize ?? 16;
  const titleFontSize = spec.titleFontSize ?? 16;
  const valueFontSize = spec.valueFontSize ?? 22;

  const maxRankLabelW = Math.max(140, Math.round(box.width * 0.42) - 46);
  const rows = (spec.data || []).map((d) => {
    const rawLabel = String(d.label ?? '');
    const wrappedLines = wrapSlotLines(rawLabel, maxRankLabelW, labelFontSize, 2);
    return {
      ...d,
      rawLabel,
      label: wrappedLines.join('\n'),
      _maxLinePx: Math.max(...wrappedLines.map((ln) => estimateTextPx(ln, labelFontSize)), 0),
      _maxVegaLinePx: Math.max(...wrappedLines.map((ln) => ln.length * labelFontSize * 0.8), 0),
      isFocus: Boolean(d.highlight) || matchesHighlight(rawLabel, spec.highlight),
      valueLabel: `${d.value}${spec.unit || ''}`,
    };
  });
  const estLabelPx = Math.max(
    Math.max(...rows.map((r) => r._maxLinePx), 160) + 46,
    Math.max(...rows.map((r) => r._maxVegaLinePx), 0) + 28
  );
  const leftReserved = Math.min(Math.round(estLabelPx), Math.round(box.width * 0.45));
  const plotW = box.width - leftReserved - 34;
  const plotH = box.height - 80;

  const fontCandidates = [labelFontSize, tickFontSize, valueFontSize];
  if (spec.xTitle) fontCandidates.push(titleFontSize);
  validateChartBoxAndFonts(box, plotW, plotH, fontCandidates, floor);

  const maxVal = Math.max(...rows.map((r) => Number(r.value) || 0), 1);
  const xMax = spec.xMax ?? Math.ceil(maxVal * 1.24);

  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    background: 'transparent',
    padding: { left: 10, right: 24, top: 10, bottom: 16 },
    width: plotW,
    height: plotH,
    data: { values: rows },
    config: baseChartConfig(theme),
    encoding: {
      y: {
        field: 'label',
        type: 'nominal',
        sort: null,
        axis: {
          title: null,
          labelFont: 'var(--font-sans)',
          labelFontSize,
          labelFontWeight: 600,
          labelColor: 'var(--ink)',
          labelLimit: spec.labelLimit ?? 0,
          labelPadding: 18,
          domain: false,
          ticks: false,
        },
      },
      x: {
        field: 'value',
        type: 'quantitative',
        scale: { domain: [0, xMax] },
        axis: quantAxis({
          title: spec.xTitle || null,
          titleFontSize,
          tickFontSize,
          grid: true,
          domain: true,
          titlePadding: 14,
        }),
      },
    },
    layer: [
      {
        mark: {
          type: 'bar',
          height: { band: 0.54 },
          cornerRadiusEnd: cornerRadius,
        },
        encoding: {
          color: {
            condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
            value: 'var(--line-soft)',
          },
        },
      },
      {
        mark: {
          type: 'text',
          align: 'left',
          baseline: 'middle',
          dx: 14,
          font: 'var(--font-num)',
          fontSize: valueFontSize,
          fontWeight: 700,
        },
        encoding: {
          text: { field: 'valueLabel' },
          color: {
            condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
            value: 'var(--ink)',
          },
        },
      },
    ],
  };
}

function buildLineSpec(spec, theme, floor, box) {
  const tickFontSize = spec.tickFontSize ?? 16;
  const titleFontSize = spec.titleFontSize ?? 16;
  const valueFontSize = spec.valueFontSize ?? 20;

  const fontCandidates = [tickFontSize, valueFontSize];
  if (spec.xTitle || spec.yTitle) fontCandidates.push(titleFontSize);

  const rawRows = spec.data || [];
  const rawSeriesList = rawRows.map((d) => String(d.series ?? d.category ?? d.group ?? spec.seriesName ?? '').trim());
  const uniqueSeries = [...new Set(rawSeriesList.map((s) => s || '__default__'))];
  const isMultiSeries = uniqueSeries.length > 1 || Boolean(rawSeriesList.some(Boolean));
  const highlightTarget = spec.seriesHighlight ?? spec.highlight;

  const focusSeriesSet = new Set();
  for (let i = 0; i < rawRows.length; i++) {
    const sName = rawSeriesList[i];
    const sKey = sName || '__default__';
    if (Boolean(rawRows[i].highlight) || matchesHighlight(sName, highlightTarget)) {
      focusSeriesSet.add(sKey);
    }
  }
  const hasExplicitFocus = focusSeriesSet.size > 0;

  const rows = rawRows.map((d, idx) => {
    const xVal = d.x ?? d.label ?? d.period ?? d.date ?? d.t ?? idx;
    const seriesName = rawSeriesList[idx];
    const seriesKey = seriesName || '__default__';
    const isFocus = hasExplicitFocus ? focusSeriesSet.has(seriesKey) : uniqueSeries.length === 1;
    const valNum = Number(d.value);
    const valStr = `${d.value}${spec.unit || ''}`;
    const endLabel = isMultiSeries && seriesName ? `${seriesName} · ${valStr}` : valStr;
    return {
      ...d,
      _idx: idx,
      xVal,
      value: valNum,
      seriesName,
      seriesKey,
      isFocus,
      isEnd: false,
      endLabel,
    };
  });

  const xType =
    spec.xType ||
    (rows.length && rows.every((r) => typeof r.xVal === 'number' && Number.isFinite(r.xVal))
      ? 'quantitative'
      : rows.length && rows.every((r) => typeof r.xVal === 'string' && ISO_DATE_RE.test(r.xVal.trim()))
        ? 'temporal'
        : 'ordinal');

  const bySeries = new Map();
  for (const row of rows) {
    if (!bySeries.has(row.seriesKey)) bySeries.set(row.seriesKey, []);
    bySeries.get(row.seriesKey).push(row);
  }
  const endRows = [];
  for (const group of bySeries.values()) {
    let last = group[group.length - 1];
    if (xType === 'quantitative') {
      last = group.reduce((best, cur) => (cur.xVal >= best.xVal ? cur : best), group[0]);
    } else if (xType === 'temporal') {
      last = group.reduce((best, cur) => (Date.parse(cur.xVal) >= Date.parse(best.xVal) ? cur : best), group[0]);
    }
    if (last) {
      last.isEnd = true;
      endRows.push(last);
    }
  }

  const maxEndPx = Math.max(
    ...endRows.map((r) => estimateTextPx(r.endLabel, valueFontSize)),
    estimateTextPx('100%', valueFontSize)
  );
  const rightPad =
    spec.rightPadding ??
    Math.min(
      Math.max(110, Math.ceil(maxEndPx) + 32),
      Math.max(120, Math.floor(box.width * 0.45))
    );
  const plotW = box.width - 96 - rightPad;
  const plotH = box.height - 84;
  validateChartBoxAndFonts(box, plotW, plotH, fontCandidates, floor);

  const yVals = rows.map((r) => r.value).filter((v) => Number.isFinite(v));
  const minVal = yVals.length ? Math.min(...yVals) : 0;
  const maxVal = yVals.length ? Math.max(...yVals, 1) : 100;
  const yDomain = [
    spec.yMin ?? (minVal >= 0 ? 0 : Math.floor(minVal * 1.1)),
    spec.yMax ?? Math.ceil(maxVal * 1.15),
  ];

  const xVals = rows.map((r) => r.xVal);
  const allIntX = xType === 'quantitative' && xVals.every((v) => Number.isInteger(v));
  const xSpan = allIntX && xVals.length ? Math.max(...xVals) - Math.min(...xVals) : 0;
  const xAxis = {
    title: spec.xTitle || null,
    titleFont: 'var(--font-sans)',
    titleFontSize,
    titlePadding: 14,
    labelFont: 'var(--font-num)',
    labelFontSize: tickFontSize,
    labelPadding: 10,
    grid: false,
    ticks: false,
    domain: true,
  };
  if (allIntX) {
    xAxis.format = spec.xFormat ?? 'd';
    if (xSpan > 0 && xSpan <= 16) xAxis.tickMinStep = 1;
  } else if (xType === 'temporal') {
    xAxis.format = spec.xFormat ?? '%Y-%m';
    xAxis.tickCount = Math.min(new Set(xVals).size, 6);
  } else if (spec.xFormat) {
    xAxis.format = spec.xFormat;
  }

  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    background: 'transparent',
    padding: { left: 12, right: 20, top: 16, bottom: 16 },
    width: plotW,
    height: plotH,
    data: { values: rows },
    config: baseChartConfig(theme),
    encoding: {
      x: {
        field: 'xVal',
        type: xType,
        ...(xType === 'ordinal' ? { sort: null } : {}),
        axis: xAxis,
      },
      y: {
        field: 'value',
        type: 'quantitative',
        scale: { domain: yDomain },
        axis: quantAxis({
          title: spec.yTitle || null,
          titleFontSize,
          tickFontSize,
          grid: true,
          domain: false,
        }),
      },
    },
    layer: [
      {
        mark: { type: 'line', strokeCap: 'round', strokeJoin: 'round' },
        encoding: {
          detail: { field: 'seriesKey', type: 'nominal' },
          color: {
            condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
            value: 'var(--ink-3)',
          },
          strokeWidth: {
            condition: { test: 'datum.isFocus === true', value: 3.5 },
            value: 2,
          },
        },
      },
      {
        transform: [{ filter: 'datum.isEnd === true' }],
        mark: { type: 'point', filled: true, size: 90, opacity: 1 },
        encoding: {
          color: {
            condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
            value: 'var(--ink-3)',
          },
        },
      },
      {
        transform: [{ filter: 'datum.isEnd === true' }],
        mark: {
          type: 'text',
          align: 'left',
          baseline: 'middle',
          dx: 12,
          font: 'var(--font-num)',
          fontSize: valueFontSize,
          fontWeight: 700,
        },
        encoding: {
          text: { field: 'endLabel' },
          color: {
            condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
            value: 'var(--ink-2)',
          },
        },
      },
    ],
  };
}

function buildStackedBarSpec(spec, theme, floor, box) {
  const cornerRadius = Math.round(theme.barRadius * 0.6);
  const normalized = Boolean(spec.normalized);
  const labelFontSize = spec.labelFontSize ?? 18;
  const tickFontSize = spec.tickFontSize ?? 16;
  const titleFontSize = spec.titleFontSize ?? 16;
  const valueFontSize = spec.valueFontSize ?? 16;

  const fontCandidates = [labelFontSize, tickFontSize, valueFontSize];
  if (spec.xTitle || spec.yTitle) fontCandidates.push(titleFontSize);

  const rawRows = spec.data || [];
  const { uniqueSeries, colorRange, textRange } = buildSeriesPalette(rawRows, spec);
  const { catWrapMap, hasWrappedCat } = wrapCategories(rawRows, box.width, labelFontSize);

  const totalsByCat = new Map();
  for (const d of rawRows) {
    const rawCat = String(d.category ?? d.label ?? d.x ?? '').trim();
    const cat = catWrapMap.get(rawCat) || rawCat;
    totalsByCat.set(cat, (totalsByCat.get(cat) || 0) + (Number(d.value) || 0));
  }
  const maxTotal = Math.max(...totalsByCat.values(), 1);

  const rows = rawRows.map((d) => {
    const rawCat = String(d.category ?? d.label ?? d.x ?? '').trim();
    const category = catWrapMap.get(rawCat) || rawCat;
    const series = String(d.series ?? d.categoryGroup ?? d.group ?? '系列').trim() || '系列';
    const val = Number(d.value) || 0;
    const catTotal = totalsByCat.get(category) || 1;
    const share = val / catTotal;
    const displayLabel = normalized
      ? (share >= 0.14 ? `${Math.round(share * 100)}%` : '')
      : (val / maxTotal >= 0.14 ? `${d.value}${spec.unit || ''}` : '');
    return { ...d, category, series, value: val, displayLabel };
  });

  const legendH = uniqueSeries.length > 1 ? 38 : 0;
  const yTitleH = spec.yTitle ? 28 : 0;
  const topOffset = legendH + yTitleH;
  const plotW = box.width - 110;
  const plotH = box.height - (hasWrappedCat ? 114 : 96) - topOffset;
  validateChartBoxAndFonts(box, plotW, plotH, fontCandidates, floor);

  const totalRows = normalized
    ? []
    : [...totalsByCat.entries()].map(([category, total]) => ({
        category,
        total,
        totalLabel: `${Number.isInteger(total) ? total : total.toFixed(1)}${spec.unit || ''}`,
      }));

  const layers = [
    {
      mark: { type: 'bar', width: { band: 0.56 }, cornerRadius },
      encoding: {
        y: {
          field: 'value',
          type: 'quantitative',
          stack: normalized ? 'normalize' : 'zero',
        },
        color: {
          field: 'series',
          type: 'nominal',
          scale: { domain: uniqueSeries, range: colorRange },
          legend: null,
        },
        order: { field: 'series', type: 'nominal', sort: uniqueSeries },
      },
    },
    {
      transform: [{ filter: "datum.displayLabel !== ''" }],
      mark: {
        type: 'text',
        baseline: 'middle',
        align: 'center',
        font: 'var(--font-num)',
        fontSize: valueFontSize,
        fontWeight: 700,
      },
      encoding: {
        y: {
          field: 'value',
          type: 'quantitative',
          stack: normalized ? 'normalize' : 'zero',
          bandPosition: 0.5,
        },
        text: { field: 'displayLabel' },
        color: {
          field: 'series',
          type: 'nominal',
          scale: { domain: uniqueSeries, range: textRange },
          legend: null,
        },
        order: { field: 'series', type: 'nominal', sort: uniqueSeries },
      },
    },
  ];

  if (totalRows.length) {
    layers.push({
      data: { values: totalRows },
      mark: {
        type: 'text',
        baseline: 'bottom',
        align: 'center',
        dy: -8,
        font: 'var(--font-num)',
        fontSize: valueFontSize,
        fontWeight: 700,
        color: 'var(--ink)',
      },
      encoding: {
        x: { field: 'category', type: 'nominal', sort: null },
        y: { field: 'total', type: 'quantitative' },
        text: { field: 'totalLabel' },
      },
    });
  }

  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    background: 'transparent',
    padding: { left: 14, right: 18, top: 20, bottom: 16 },
    width: plotW,
    height: plotH,
    data: { values: rows },
    config: baseChartConfig(theme),
    resolve: { scale: { color: 'independent' } },
    encoding: {
      x: {
        field: 'category',
        type: 'nominal',
        sort: null,
        axis: categoryXAxis({ title: spec.xTitle || null, titleFontSize, labelFontSize }),
      },
      y: {
        field: 'value',
        type: 'quantitative',
        stack: normalized ? 'normalize' : 'zero',
        scale: normalized ? { domain: [0, 1] } : { domain: [0, spec.yMax ?? Math.ceil(maxTotal * 1.16)] },
        axis: quantAxis({
          title: null,
          tickFontSize,
          grid: true,
          domain: false,
          format: normalized ? '%' : undefined,
        }),
      },
    },
    layer: layers,
    _meta: {
      legendItems: uniqueSeries.map((s, i) => ({ label: s, color: colorRange[i] })),
      yTitle: spec.yTitle || '',
      topOffset,
    },
  };
}

function buildGroupedBarSpec(spec, theme, floor, box) {
  const cornerRadius = theme.barRadius;
  const labelFontSize = spec.labelFontSize ?? 18;
  const tickFontSize = spec.tickFontSize ?? 16;
  const titleFontSize = spec.titleFontSize ?? 16;
  const valueFontSize = spec.valueFontSize ?? 16;

  const fontCandidates = [labelFontSize, tickFontSize, valueFontSize];
  if (spec.xTitle || spec.yTitle) fontCandidates.push(titleFontSize);

  const rawRows = spec.data || [];
  const { uniqueSeries, focusSeriesSet, colorRange } = buildSeriesPalette(rawRows, spec);
  const { catWrapMap, hasWrappedCat } = wrapCategories(rawRows, box.width, labelFontSize);

  const rows = rawRows.map((d) => {
    const rawCat = String(d.category ?? d.label ?? d.x ?? '').trim();
    const category = catWrapMap.get(rawCat) || rawCat;
    const series = String(d.series ?? d.categoryGroup ?? d.group ?? '系列').trim() || '系列';
    const val = Number(d.value) || 0;
    return {
      ...d,
      category,
      series,
      value: val,
      isFocus: Boolean(d.highlight) || focusSeriesSet.has(series),
      valueLabel: `${d.value}${spec.unit || ''}`,
    };
  });

  const maxVal = Math.max(...rows.map((r) => r.value), 1);
  const yMax = spec.yMax ?? Math.ceil(maxVal * 1.18);
  const legendH = uniqueSeries.length > 1 ? 38 : 0;
  const yTitleH = spec.yTitle ? 28 : 0;
  const topOffset = legendH + yTitleH;
  const plotW = box.width - 110;
  const plotH = box.height - (hasWrappedCat ? 114 : 96) - topOffset;
  validateChartBoxAndFonts(box, plotW, plotH, fontCandidates, floor);

  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    background: 'transparent',
    padding: { left: 14, right: 18, top: 24, bottom: 16 },
    width: plotW,
    height: plotH,
    data: { values: rows },
    config: baseChartConfig(theme),
    encoding: {
      x: {
        field: 'category',
        type: 'nominal',
        sort: null,
        axis: categoryXAxis({ title: spec.xTitle || null, titleFontSize, labelFontSize }),
      },
      xOffset: { field: 'series', type: 'nominal', sort: uniqueSeries },
      y: {
        field: 'value',
        type: 'quantitative',
        scale: { domain: [0, yMax] },
        axis: quantAxis({ title: null, tickFontSize, grid: true, domain: false }),
      },
    },
    layer: [
      {
        mark: {
          type: 'bar',
          cornerRadiusTopLeft: cornerRadius,
          cornerRadiusTopRight: cornerRadius,
        },
        encoding: {
          color: {
            field: 'series',
            type: 'nominal',
            scale: { domain: uniqueSeries, range: colorRange },
            legend: null,
          },
        },
      },
      {
        mark: {
          type: 'text',
          baseline: 'bottom',
          align: 'center',
          dy: -6,
          font: 'var(--font-num)',
          fontSize: valueFontSize,
          fontWeight: 700,
        },
        encoding: {
          text: { field: 'valueLabel' },
          color: {
            condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
            value: 'var(--ink)',
          },
        },
      },
    ],
    _meta: {
      legendItems: uniqueSeries.map((s, i) => ({ label: s, color: colorRange[i] })),
      yTitle: spec.yTitle || '',
      topOffset,
    },
  };
}

function median(values) {
  if (!values.length) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

function buildQuadrantSpec(spec, theme, floor, box) {
  const tickFontSize = spec.tickFontSize ?? 16;
  const titleFontSize = spec.titleFontSize ?? 16;
  const valueFontSize = spec.valueFontSize ?? 18;
  const quadFontSize = spec.quadFontSize ?? 15;

  const fontCandidates = [tickFontSize, valueFontSize, quadFontSize];
  if (spec.xTitle || spec.yTitle) fontCandidates.push(titleFontSize);

  const yTitleH = spec.yTitle ? 28 : 0;
  const plotW = box.width - 128;
  const plotH = box.height - 96 - yTitleH;
  validateChartBoxAndFonts(box, plotW, plotH, fontCandidates, floor);

  const rawRows = spec.data || [];
  const xs = rawRows.map((d) => Number(d.x) || 0);
  const ys = rawRows.map((d) => Number(d.y) || 0);
  const hasSize = rawRows.some((d) => Number.isFinite(Number(d.size)));
  const minX = spec.xMin ?? (xs.length ? Math.min(0, Math.floor(Math.min(...xs) * 0.85)) : 0);
  const maxX = spec.xMax ?? (xs.length ? Math.ceil(Math.max(...xs) * 1.18) : 100);
  const minY = spec.yMin ?? (ys.length ? Math.min(0, Math.floor(Math.min(...ys) * 0.85)) : 0);
  const maxY = spec.yMax ?? (ys.length ? Math.ceil(Math.max(...ys) * 1.18) : 100);
  const xMid = spec.xMid ?? (xs.length ? median(xs) : (minX + maxX) / 2);
  const yMid = spec.yMid ?? (ys.length ? median(ys) : (minY + maxY) / 2);

  const rows = rawRows.map((d) => {
    const label = String(d.label || '').trim();
    return {
      ...d,
      x: Number(d.x) || 0,
      y: Number(d.y) || 0,
      sizeVal: Number(d.size) || 20,
      isFocus: Boolean(d.highlight) || matchesHighlight(label, spec.highlight),
      label,
    };
  });

  const qRaw = spec.quadrantLabels;
  let qLabels = { tl: '', tr: '', bl: '', br: '' };
  if (Array.isArray(qRaw)) {
    qLabels = { tl: qRaw[0] || '', tr: qRaw[1] || '', bl: qRaw[2] || '', br: qRaw[3] || '' };
  } else if (qRaw && typeof qRaw === 'object') {
    qLabels = { tl: qRaw.tl || '', tr: qRaw.tr || '', bl: qRaw.bl || '', br: qRaw.br || '' };
  }
  const padX = (maxX - minX) * 0.03;
  const padY = (maxY - minY) * 0.05;
  const cornerRows = [
    { qx: minX + padX, qy: maxY - padY, text: qLabels.tl, align: 'left', baseline: 'top' },
    { qx: maxX - padX, qy: maxY - padY, text: qLabels.tr, align: 'right', baseline: 'top' },
    { qx: minX + padX, qy: minY + padY, text: qLabels.bl, align: 'left', baseline: 'bottom' },
    { qx: maxX - padX, qy: minY + padY, text: qLabels.br, align: 'right', baseline: 'bottom' },
  ].filter((q) => q.text);

  const layers = [
    {
      data: { values: [{ x1: xMid, x2: maxX, y1: yMid, y2: maxY }] },
      mark: { type: 'rect', fill: 'var(--surface-muted)', opacity: theme.quadrantTintOpacity },
      encoding: {
        x: { field: 'x1', type: 'quantitative' },
        x2: { field: 'x2' },
        y: { field: 'y1', type: 'quantitative' },
        y2: { field: 'y2' },
      },
    },
    {
      data: { values: [{ xMid }] },
      mark: { type: 'rule', color: 'var(--line)', strokeDash: [6, 4], strokeWidth: 1.5 },
      encoding: { x: { field: 'xMid', type: 'quantitative' } },
    },
    {
      data: { values: [{ yMid }] },
      mark: { type: 'rule', color: 'var(--line)', strokeDash: [6, 4], strokeWidth: 1.5 },
      encoding: { y: { field: 'yMid', type: 'quantitative' } },
    },
  ];

  for (const q of cornerRows) {
    layers.push({
      data: { values: [q] },
      mark: {
        type: 'text',
        align: q.align,
        baseline: q.baseline,
        font: 'var(--font-sans)',
        fontSize: quadFontSize,
        fontWeight: 600,
        color: 'var(--ink-3)',
      },
      encoding: {
        x: { field: 'qx', type: 'quantitative' },
        y: { field: 'qy', type: 'quantitative' },
        text: { field: 'text' },
      },
    });
  }

  layers.push(
    {
      mark: { type: 'point', filled: true, opacity: 0.92 },
      encoding: {
        x: { field: 'x', type: 'quantitative' },
        y: { field: 'y', type: 'quantitative' },
        ...(hasSize
          ? { size: { field: 'sizeVal', type: 'quantitative', scale: { range: [180, 680] }, legend: null } }
          : { size: { value: 240 } }),
        color: {
          condition: { test: 'datum.isFocus === true', value: 'var(--accent)' },
          value: 'var(--ink-2)',
        },
      },
    },
    {
      transform: [{ filter: 'datum.isFocus === true' }],
      mark: {
        type: 'text',
        align: 'left',
        baseline: 'middle',
        dx: 14,
        dy: -8,
        font: 'var(--font-sans)',
        fontSize: valueFontSize,
        fontWeight: 700,
        color: 'var(--accent)',
      },
      encoding: {
        x: { field: 'x', type: 'quantitative' },
        y: { field: 'y', type: 'quantitative' },
        text: { field: 'label' },
      },
    },
    {
      transform: [{ filter: 'datum.isFocus !== true' }],
      mark: {
        type: 'text',
        align: 'left',
        baseline: 'middle',
        dx: 14,
        dy: -8,
        font: 'var(--font-sans)',
        fontSize: valueFontSize,
        fontWeight: 500,
        color: 'var(--ink)',
      },
      encoding: {
        x: { field: 'x', type: 'quantitative' },
        y: { field: 'y', type: 'quantitative' },
        text: { field: 'label' },
      },
    }
  );

  return {
    $schema: 'https://vega.github.io/schema/vega-lite/v5.json',
    background: 'transparent',
    padding: { left: 16, right: 32, top: 18, bottom: 18 },
    width: plotW,
    height: plotH,
    data: { values: rows },
    config: baseChartConfig(theme),
    encoding: {
      x: {
        field: 'x',
        type: 'quantitative',
        scale: { domain: [minX, maxX] },
        axis: quantAxis({
          title: spec.xTitle || null,
          titleFontSize,
          tickFontSize,
          grid: true,
          domain: true,
          labelPadding: 14,
          titlePadding: 14,
        }),
      },
      y: {
        field: 'y',
        type: 'quantitative',
        scale: { domain: [minY, maxY] },
        axis: quantAxis({ title: null, tickFontSize, grid: true, domain: true }),
      },
    },
    layer: layers,
    _meta: {
      yTitle: spec.yTitle || '',
      topOffset: yTitleH,
    },
  };
}

function getAttr(node, name) {
  const hit = node.attrs.find(([k]) => k === name);
  return hit ? hit[1] : undefined;
}

function setAttr(node, name, value) {
  const hit = node.attrs.find(([k]) => k === name);
  if (hit) hit[1] = value;
  else node.attrs.push([name, value]);
}

function cleanVegaTree(node, inContinuousAxis = false, inAxisLabelGroup = false) {
  const cls = getAttr(node, 'class') || '';
  const display = getAttr(node, 'display') || '';
  const style = getAttr(node, 'style') || '';

  if (node.tag === 'marker' || node.tag === 'filter') return null;
  if (display === 'none' || /display\s*:\s*none/i.test(style)) return null;
  if (node.tag === 'rect' && cls.split(/\s+/).includes('background')) return null;

  if (node.tag === 'path') {
    const d = (getAttr(node, 'd') || '').trim();
    if (!d || ZERO_AREA_PATH_RE.test(d)) return null;
  }

  let nextContinuous = inContinuousAxis;
  let nextAxisLabel = inAxisLabelGroup;
  if (node.tag === 'g') {
    const classes = cls.split(/\s+/);
    if (classes.includes('role-axis')) {
      const ariaLabel = getAttr(node, 'aria-label') || '';
      nextContinuous = CONTINUOUS_AXIS_RE.test(ariaLabel);
      nextAxisLabel = false;
    } else if (classes.includes('role-axis-label')) {
      nextAxisLabel = true;
    } else if (classes.includes('role-axis-title') || classes.includes('role-mark')) {
      nextAxisLabel = false;
    }
  }

  if (node.tag === 'text' && inContinuousAxis && inAxisLabelGroup) {
    setAttr(node, 'data-role', 'axis-tick');
  }

  node.attrs = node.attrs.filter(([k]) => k !== 'role' && !k.startsWith('aria-'));
  for (const pair of node.attrs) {
    if (pair[0] === 'font-family' && GENERIC_FONTS.has(pair[1].trim().toLowerCase())) {
      pair[1] = 'var(--font-sans)';
    }
  }

  const nextItems = [];
  for (const item of node.items) {
    if (item.type === 'el') {
      const cleaned = cleanVegaTree(item.node, nextContinuous, nextAxisLabel);
      if (cleaned) nextItems.push({ type: 'el', node: cleaned });
    } else {
      nextItems.push(item);
    }
  }
  node.items = nextItems;
  return node;
}

function sanitizeVegaSvg(rawSvg, box, theme, options = {}) {
  const vbMatch = rawSvg.match(/viewBox="0 0 ([\d.]+) ([\d.]+)"/);
  const vw = vbMatch ? parseFloat(vbMatch[1]) : 900;
  const vh = vbMatch ? parseFloat(vbMatch[2]) : 600;
  const stripped = rawSvg
    .replace(/^<\?xml[^>]*>\s*/i, '')
    .replace(/^<svg\b[^>]*>/i, '')
    .replace(/<\/svg>\s*$/i, '')
    .trim();

  const ast = parseXmlFragment(stripped);
  const cleanedRoot = cleanVegaTree(ast, false, false);
  const inner = serializeXmlNode(cleanedRoot);

  const meta = options.meta || {};
  const topOffset = Number(meta.topOffset || 0);
  const tx = box.x;
  const ty = box.y + topOffset;

  let legendSvg = '';
  const legendItems = meta.legendItems || [];
  if (legendItems.length > 1) {
    let lx = box.x + 14;
    const ly = box.y + 6;
    const chipRadius = Math.min(4, theme.barRadius);
    const chips = legendItems
      .map((item) => {
        const textW = estimateTextPx(item.label, 16);
        const chip =
          `<rect x="${lx}" y="${ly + 3}" width="16" height="16" rx="${chipRadius}" fill="${item.color}"/>\n` +
          `<text x="${lx + 24}" y="${ly + 17}" font-family="var(--font-sans)" font-size="16" font-weight="600" fill="var(--ink)">${esc(item.label)}</text>`;
        lx += 24 + Math.round(textW) + 28;
        return chip;
      })
      .join('\n    ');
    legendSvg = `<g data-chart-legend="true">\n    ${chips}\n  </g>\n  `;
  }
  let yTitleSvg = '';
  if (meta.yTitle) {
    const yy = box.y + (legendItems.length > 1 ? 48 : 18);
    yTitleSvg = `<text x="${box.x + 14}" y="${yy}" font-family="var(--font-sans)" font-size="16" font-weight="600" fill="var(--ink-3)">${esc(meta.yTitle)}</text>\n  `;
  }

  return `${legendSvg}${yTitleSvg}<g transform="translate(${tx}, ${ty})" data-vega-size="${vw}x${vh}">
    ${inner}
  </g>`;
}

const CHART_BUILDERS = {
  'ranked-bar': buildRankedBarSpec,
  line: buildLineSpec,
  'stacked-bar': buildStackedBarSpec,
  'grouped-bar': buildGroupedBarSpec,
  quadrant: buildQuadrantSpec,
};

export async function compileChartSlot(spec, themeOrPath, options = {}) {
  const t0 = performance.now();
  const kind = validateChartSpec(spec);
  const theme = typeof themeOrPath === 'string' || !themeOrPath ? loadTheme(themeOrPath) : themeOrPath;
  const densityMode = options.density || spec.density || theme.densityDefault || '读';
  const floor = options.floor ?? readabilityFloor(densityMode);
  const box = spec.box || defaultSlotBox(spec, options);
  const vlSpec = CHART_BUILDERS[kind](spec, theme, floor, box);
  const meta = vlSpec._meta || {};
  if ('_meta' in vlSpec) delete vlSpec._meta;
  const { spec: vgSpec } = vegaLite.compile(vlSpec);
  const view = new vega.View(vega.parse(vgSpec), { renderer: 'none' });
  const rawSvg = await view.toSVG();
  const inner = sanitizeVegaSvg(rawSvg, box, theme, { ...options, meta });
  const slotHash = computeSlotHash(inner);
  const ms = Math.round(performance.now() - t0);
  const svg = `<g data-slot-id="${esc(spec.slot_id || 'chart_01')}" data-slot-engine="chart" data-slot-export="native" data-slot-hash="${slotHash}" data-chart-kind="${esc(kind)}" data-theme="${esc(theme.name)}">\n  ${inner}\n</g>`;
  return { svg, ms, theme, slotHash };
}

if (isMainEntry(import.meta.url)) {
  await runSlotCli(compileChartSlot, 'chart');
}

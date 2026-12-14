/* Board live-vector Theme and shared Golden Layout galleries plus reference-image attachment controls. */
const galleryData = (data.gallery && Array.isArray(data.gallery.templates))
  ? data.gallery
  : { applied_theme_id: '', applied_template_id: '', layouts: [], templates: [] };
let layoutFilter = '';
let uploads = 0;
let lastDirtyProtectedSlots = [];
let themeApplyBusy = false;
const parsedLayoutSvgCache = new Map();
const parsedThemeTokenCache = new Map();

function themeIdOf(theme) {
  return String(theme?.theme_id || theme?.template_id || '');
}

function appliedThemeId() {
  return String(galleryData.applied_theme_id || galleryData.applied_template_id || '');
}

function syncDirtyProtectedSlots(audit) {
  lastDirtyProtectedSlots = Array.isArray(audit?.dirty_slots_protected) ? [...audit.dirty_slots_protected] : [];
  const forceBtn = $('#forceRecompileSlotsBtn');
  if (forceBtn) {
    forceBtn.hidden = !lastDirtyProtectedSlots.length || themeApplyBusy;
    forceBtn.disabled = themeApplyBusy;
  }
}

function galleryTemplate(id) {
  if (!id) return null;
  return galleryData.templates.find(t => themeIdOf(t) === id) || null;
}

function sharedLayouts() {
  if (Array.isArray(galleryData.layouts) && galleryData.layouts.length) return galleryData.layouts;
  const current = activeTemplate();
  return Array.isArray(current?.layouts) ? current.layouts : [];
}

function layoutRecord(id) {
  if (!id) return null;
  const shared = sharedLayouts().find(x => x.layout_id === id);
  if (shared) return { template: activeTemplate(), layout: shared };
  for (const t of galleryData.templates) {
    const layout = (t.layouts || []).find(x => x.layout_id === id);
    if (layout) return { template: t, layout };
  }
  return null;
}

function activeTemplate() {
  return galleryTemplate(appliedThemeId()) || galleryData.templates[0] || null;
}

function syncAppliedTheme(id) {
  const nextId = String(id || '');
  if (!nextId) return;
  const changed = appliedThemeId() !== nextId;
  galleryData.applied_theme_id = nextId;
  galleryData.applied_template_id = nextId;
  for (const t of galleryData.templates || []) t.applied = themeIdOf(t) === nextId;
  if (changed) {
    updateTemplateButtons();
    if ($('#templateGalleryDialog')?.open) drawTemplateGallery();
    if ($('#layoutGalleryPanel') && !$('#layoutGalleryPanel').hidden) drawLayoutGallery();
  }
}

function resolveCssVarValue(raw, tokenMap) {
  const input = String(raw ?? '');
  if (!input.includes('var(')) return input;
  let resolved = input;
  for (let pass = 0; pass < 10 && resolved.includes('var('); pass++) {
    let changed = false;
    let out = '';
    let cursor = 0;
    while (cursor < resolved.length) {
      const idx = resolved.indexOf('var(', cursor);
      if (idx < 0) { out += resolved.slice(cursor); break; }
      const rest = resolved.slice(idx + 4);
      const tokenMatch = rest.match(/^\s*(--[A-Za-z0-9_-]+)\s*/);
      if (!tokenMatch) {
        out += resolved.slice(cursor, idx + 4);
        cursor = idx + 4;
        continue;
      }
      const token = tokenMatch[1];
      let pos = idx + 4 + tokenMatch[0].length;
      let end = -1;
      let fallback = null;
      if (resolved[pos] === ')') {
        end = pos + 1;
      } else if (resolved[pos] === ',') {
        const fbStart = pos + 1;
        let depth = 1;
        let quote = null;
        let i = fbStart;
        while (i < resolved.length && depth > 0) {
          const ch = resolved[i];
          if (quote) {
            if (ch === '\\' && i + 1 < resolved.length) { i += 2; continue; }
            if (ch === quote) quote = null;
          } else if (ch === '\'' || ch === '"') {
            quote = ch;
          } else if (ch === '(') {
            depth++;
          } else if (ch === ')') {
            depth--;
            if (depth === 0) {
              end = i + 1;
              fallback = resolved.slice(fbStart, i).trim();
              break;
            }
          }
          i++;
        }
      }
      if (end < 0) {
        out += resolved.slice(cursor, idx + 4);
        cursor = idx + 4;
        continue;
      }
      out += resolved.slice(cursor, idx);
      if (tokenMap.has(token)) {
        out += tokenMap.get(token);
        changed = true;
      } else if (fallback) {
        out += fallback;
        changed = true;
      } else {
        out += resolved.slice(idx, end);
      }
      cursor = end;
    }
    resolved = out;
    if (!changed) break;
  }
  return resolved;
}

function parseThemeTokens(tokensCss) {
  const key = String(tokensCss || '');
  if (parsedThemeTokenCache.has(key)) return parsedThemeTokenCache.get(key);
  const map = new Map();
  const stripped = key.replace(/\/\*[\s\S]*?\*\//g, '');
  const declRe = /(--[A-Za-z0-9_-]+)\s*:\s*([^;{}]+);?/g;
  let match;
  while ((match = declRe.exec(stripped)) !== null) {
    const val = match[2].trim();
    if (val) map.set(match[1], val);
  }
  for (let pass = 0; pass < 10; pass++) {
    let changed = false;
    for (const [k, v] of map.entries()) {
      if (!v.includes('var(')) continue;
      const next = resolveCssVarValue(v, map);
      if (next !== v) {
        map.set(k, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  parsedThemeTokenCache.set(key, map);
  return map;
}

function parsedSharedLayoutSvg(layout) {
  const markup = String(layout?.svg || '');
  if (!markup.trim()) return null;
  const cacheKey = String(layout?.layout_id || '') + '\u0000' + markup.length;
  if (parsedLayoutSvgCache.has(cacheKey)) return parsedLayoutSvgCache.get(cacheKey);
  const doc = new DOMParser().parseFromString(markup, 'image/svg+xml');
  const root = doc.documentElement;
  if (!root || root.localName !== 'svg' || doc.querySelector('parsererror')) return null;
  parsedLayoutSvgCache.set(cacheKey, root);
  return root;
}

function buildLiveVectorThumb(layout, theme, fallbackDataUri, altName) {
  const templateSvg = parsedSharedLayoutSvg(layout);
  if (templateSvg) {
    const svg = document.importNode(templateSvg, true);
    const tokenMap = parseThemeTokens(theme?.tokens_css || '');
    for (const bad of [...svg.querySelectorAll('script, style, foreignObject')]) bad.remove();
    const walk = [svg, ...svg.querySelectorAll('*')];
    for (const node of walk) {
      for (const attr of [...node.attributes]) {
        const lower = attr.name.toLowerCase();
        if (lower.startsWith('on') || lower === 'id') {
          node.removeAttribute(attr.name);
          continue;
        }
        if (attr.value.includes('var(')) {
          node.setAttribute(attr.name, resolveCssVarValue(attr.value, tokenMap));
        }
      }
    }
    if (!svg.getAttribute('viewBox')) {
      const w = svg.getAttribute('width') || '1920';
      const h = svg.getAttribute('height') || '1080';
      svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    }
    svg.removeAttribute('width');
    svg.removeAttribute('height');
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    svg.setAttribute('class', 'gallery-live-svg');
    if (theme) svg.dataset.themeId = themeIdOf(theme);
    if (layout?.layout_id) svg.dataset.layoutId = layout.layout_id;
    return svg;
  }
  if (typeof fallbackDataUri === 'string' && fallbackDataUri.startsWith('data:image/svg+xml')) {
    const img = document.createElement('img');
    img.alt = altName || '';
    img.src = fallbackDataUri;
    return img;
  }
  return null;
}

function layoutShort(id) {
  const found = layoutRecord(id);
  if (!found) return '已选';
  return found.layout.number || found.layout.name || '已选';
}

function updateTemplateButtons() {
  const s = state[page()?.key] || {};
  const layoutBadge = $('#pageLayoutBadge');
  if (layoutBadge) {
    const current = s.layout_staged || s.layout_requested || s.layout_id || '';
    const pending = !!(s.layout_staged || (s.layout_requested && s.layout_requested !== s.layout_id));
    layoutBadge.hidden = !current;
    layoutBadge.classList.toggle('pending', pending);
    layoutBadge.classList.toggle('applied', !pending && !!s.layout_id);
    layoutBadge.textContent = current ? layoutShort(current) : '';
  }
  const pageBtn = $('#pageLayoutBtn');
  if (pageBtn) {
    const found = layoutRecord(s.layout_staged || s.layout_requested || s.layout_id);
    pageBtn.title = found ? ('本页版式：' + found.layout.name + '（参考）') : '为本页选择参考版式';
  }
  const deckBtn = $('#deckTemplateBtn');
  if (deckBtn) {
    const t = activeTemplate();
    deckBtn.title = t ? ('切换整套主题（当前：' + t.name + '）') : '切换整套主题';
  }
}

function openTemplateGallery() {
  drawTemplateGallery();
  $('#templateGalleryDialog').showModal();
}

function drawTemplateGallery() {
  const grid = $('#templateGalleryGrid');
  if (!grid) return;
  grid.replaceChildren();
  const current = appliedThemeId();
  const coverLayout = sharedLayouts()[0] || null;
  const layoutCount = sharedLayouts().length;
  const forceBtn = $('#forceRecompileSlotsBtn');
  if (forceBtn) {
    forceBtn.hidden = !lastDirtyProtectedSlots.length || themeApplyBusy;
    forceBtn.disabled = themeApplyBusy;
  }
  if (!galleryData.templates.length) {
    const empty = document.createElement('p');
    empty.className = 'gallery-empty';
    empty.textContent = '还没有可用的整套主题。先用 theme apply 应用一套主题。';
    grid.append(empty);
    return;
  }
  for (const t of galleryData.templates) {
    const tid = themeIdOf(t);
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'gallery-card' + (tid === current ? ' selected' : '');
    card.disabled = !t.selectable || themeApplyBusy;
    card.setAttribute('aria-pressed', tid === current ? 'true' : 'false');
    const thumb = document.createElement('div');
    thumb.className = 'thumb';
    const previewNode = buildLiveVectorThumb(coverLayout, t, t.cover, t.name);
    if (previewNode) {
      thumb.append(previewNode);
    } else {
      const num = document.createElement('span');
      num.className = 'num';
      const count = layoutCount || (t.layouts && t.layouts.length) || 0;
      num.textContent = count ? count + ' 个版式' : '';
      thumb.append(num);
    }
    if (t.applied || tid === current) {
      const flag = document.createElement('span');
      flag.className = 'flag';
      flag.textContent = '当前';
      thumb.append(flag);
    }
    const name = document.createElement('div');
    name.className = 'name';
    name.textContent = t.name;
    const sub = document.createElement('div');
    sub.className = 'sub';
    const count = layoutCount || (t.layouts && t.layouts.length) || 0;
    sub.textContent = (count ? count + ' 个版式' : '') + (t.selectable ? '' : ' · 仅参考');
    card.append(thumb, name);
    if (t.description) {
      const desc = document.createElement('div');
      desc.className = 'desc';
      desc.textContent = t.description;
      card.append(desc);
    }
    card.append(sub);
    if (t.selectable) card.onclick = () => { void applyThemeInstant(tid); };
    grid.append(card);
  }
}

async function applyThemeInstant(id) {
  if (themeApplyBusy) return;
  if (!id || id === appliedThemeId()) {
    closeGallery('template');
    return;
  }
  if (!canCommand) {
    note('当前环境不支持即时换肤', 'error');
    return;
  }
  themeApplyBusy = true;
  drawTemplateGallery();
  try {
    if (typeof flushWorkbench === 'function') {
      const flushed = await flushWorkbench();
      if (!flushed) {
        note('存在未解决冲突：先同步或重试保存后再切换主题', 'error');
        return;
      }
    }
    const receipt = await workbenchCommand({
      op: 'apply_theme',
      operation_id: 'theme_' + uid(),
      theme_id: id,
    });
    lastDirtyProtectedSlots = Array.isArray(receipt.dirty_slots_protected) ? receipt.dirty_slots_protected : [];
    syncAppliedTheme(id);
    await syncFromHost(true);
    updateTemplateButtons();
    updateRail();
    closeGallery('template');
    const tpl = galleryTemplate(id);
    const protectedText = lastDirtyProtectedSlots.length
      ? ('（已保护 ' + lastDirtyProtectedSlots.length + ' 个手改插槽）')
      : '';
    note('已切换主题：' + (tpl ? tpl.name : id) + protectedText, 'ok');
  } catch (error) {
    note('切换主题失败：' + error.message, 'error');
  } finally {
    themeApplyBusy = false;
    drawTemplateGallery();
  }
}

async function forceRecompileProtectedSlots() {
  if (themeApplyBusy || !lastDirtyProtectedSlots.length || !canCommand) return;
  themeApplyBusy = true;
  drawTemplateGallery();
  try {
    for (const ref of lastDirtyProtectedSlots) {
      const idx = String(ref).indexOf('/');
      if (idx <= 0) continue;
      const pageKey = ref.slice(0, idx);
      const slotId = ref.slice(idx + 1);
      await workbenchCommand({
        op: 'force_recompile_slot',
        operation_id: 'fslot_' + uid(),
        page_key: pageKey,
        slot_id: slotId,
      });
    }
    lastDirtyProtectedSlots = [];
    await syncFromHost(true);
    updateRail();
    closeGallery('template');
    note('已按当前主题重编受保护插槽', 'ok');
  } catch (error) {
    note('重编插槽失败：' + error.message, 'error');
  } finally {
    themeApplyBusy = false;
    drawTemplateGallery();
  }
}

function closeGallery(which) {
  if (which === 'template') $('#templateGalleryDialog').close();
  else {
    $('#layoutGalleryPanel').hidden = true;
    $('#reviewPanel').classList.remove('gallery-open');
    togglePanel(true);
  }
}

function openLayoutGallery() {
  if (panelCollapsed) togglePanel(true);
  $('#reviewPanel').classList.add('gallery-open');
  $('#layoutGalleryPanel').hidden = false;
  layoutFilter = '';
  if ($('#layoutSearch')) $('#layoutSearch').value = '';
  drawLayoutGallery();
}

function drawLayoutGallery() {
  const grid = $('#layoutGalleryGrid');
  if (!grid) return;
  grid.replaceChildren();
  const t = activeTemplate();
  $('#layoutGalleryTitle').textContent = '本页版式';
  const hint = $('#layoutGalleryHint');
  if (hint) hint.textContent = (t ? ('当前主题：' + t.name + '。') : '') + '版式只作参考：模型按它组织页面，不会为套骨架删掉这页的主张和证据。';
  const catalog = sharedLayouts();
  if (!catalog.length) {
    const empty = document.createElement('p');
    empty.className = 'gallery-empty';
    empty.textContent = '暂无可用黄金版式。';
    grid.append(empty);
    return;
  }
  const s = state[page().key];
  const current = s.layout_staged || s.layout_id || '';
  const query = layoutFilter.toLowerCase();
  const layouts = catalog.filter(layout => {
    if (!query) return true;
    return [layout.layout_id, layout.name, layout.number, layout.description].some(value => String(value || '').toLowerCase().includes(query));
  });
  if (!layouts.length) {
    const empty = document.createElement('p');
    empty.className = 'gallery-empty';
    empty.textContent = '没有匹配的版式。';
    grid.append(empty);
    return;
  }
  for (const layout of layouts) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'gallery-card' + (layout.layout_id === current ? ' selected' : '');
    card.setAttribute('aria-pressed', layout.layout_id === current ? 'true' : 'false');
    const thumb = document.createElement('div');
    thumb.className = 'thumb';
    const themedFallback = (t?.layouts || []).find(item => item.layout_id === layout.layout_id)?.preview || layout.preview || '';
    const previewNode = buildLiveVectorThumb(layout, t, themedFallback, layout.name);
    if (previewNode) {
      thumb.append(previewNode);
    } else {
      const num = document.createElement('span');
      num.className = 'num';
      num.textContent = layout.number || '—';
      thumb.append(num);
    }
    const name = document.createElement('div');
    name.className = 'name';
    name.textContent = layout.name || layout.number || '参考版式';
    const sub = document.createElement('div');
    sub.className = 'sub';
    sub.textContent = layout.description || (layout.number ? ('版式 ' + layout.number) : '');
    card.append(thumb, name);
    if (sub.textContent) card.append(sub);
    card.onclick = () => stageLayout(layout.layout_id);
    grid.append(card);
  }
}

function stageLayout(id) {
  if (!id) return;
  const s = state[page().key];
  if (id === s.layout_id) s.layout_staged = null;
  else s.layout_staged = s.layout_staged === id ? null : id;
  drawLayoutGallery();
  updateTemplateButtons();
  updateRail();
  scheduleDraft();
}

function resetLayoutChoice() {
  state[page().key].layout_staged = null;
  drawLayoutGallery();
  updateTemplateButtons();
  updateRail();
  scheduleDraft();
}

if ($('#layoutSearch')) {
  $('#layoutSearch').oninput = e => { layoutFilter = String(e.target.value || '').trim(); drawLayoutGallery(); };
}
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !$('#layoutGalleryPanel').hidden) { e.preventDefault(); closeGallery('layout'); }
});

/* Compact reference-image attachment chips (attached for AI redesign beside #feedback) */
const refFileNames = new Map();

function refDisplayName(asset) {
  if (asset?.path && refFileNames.has(asset.path)) return refFileNames.get(asset.path);
  const base = String(asset?.path || '').split('/').pop() || '参考图';
  return base.replace(/-[0-9a-f]{10}(\.[A-Za-z0-9]+)$/i, '$1');
}

function drawAssets() {
  const wrap = $('#refAttachments');
  if (!wrap) return;
  wrap.replaceChildren();
  const p = page();
  const list = (state[p.key]?.assets || []).filter(a => a.operation === 'add');
  wrap.hidden = !list.length;
  for (const item of list) {
    const chip = document.createElement('div');
    chip.className = 'ref-chip';
    const img = document.createElement('img');
    img.className = 'ref-chip-thumb';
    img.alt = refDisplayName(item);
    assetFor(item.path, assetVersion(item)).then(url => { if (url) img.src = url; });
    const name = document.createElement('span');
    name.className = 'ref-chip-name';
    name.textContent = refDisplayName(item);
    name.title = name.textContent;
    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'ref-chip-remove';
    removeBtn.textContent = '×';
    removeBtn.title = '移除参考图';
    removeBtn.setAttribute('aria-label', '移除参考图 ' + name.textContent);
    removeBtn.onclick = () => {
      state[p.key].assets = state[p.key].assets.filter(x => x.asset_key !== item.asset_key);
      drawAssets();
      autoState();
    };
    chip.append(img, name, removeBtn);
    wrap.append(chip);
  }
}

function applyUploadCapability() {
  const can = hasCapability('asset-upload');
  canUpload = can;
  if ($('#attachRefBtn')) $('#attachRefBtn').hidden = !can;
  if (!can) note('当前环境不支持上传图片：可填写修改意见与批注', '');
  return can;
}

function extOf(name) { const match = String(name || '').match(/\.[A-Za-z0-9]+$/); return match ? match[0].toLowerCase() : '.png'; }
function safeStem(name) { return String(name || 'image').replace(/\.[^.]+$/, '').replace(/[^\p{L}\p{N}._-]+/gu, '-').slice(0, 80) || 'image'; }

async function upload(file, key, isNew) {
  if (!canUpload) { note('当前环境不支持上传图片', 'error'); return; }
  if (!file || !String(file.type || '').startsWith('image/')) { note('只支持 PNG / JPEG / WEBP / GIF 图片', 'error'); return; }
  if (file.size > 12 * 1024 * 1024) { note('图片大小需小于 12MB', 'error'); return; }
  const targetKey = page().key, existing = state[targetKey].assets.find(x => x.asset_key === key);
  uploads++;
  note('参考图上传中…');
  try {
    const suffix = uid().replace(/-/g, '').slice(0, 10);
    const rel = '_internal/uploads/' + targetKey + '/' + safeStem(file.name) + '-' + suffix + extOf(file.name);
    const result = await review.upload(file, rel);
    const sha = String((result && result.sha256) || '');
    if (file.name) refFileNames.set(rel, file.name);
    state[targetKey].assets = state[targetKey].assets.filter(x => x.asset_key !== key);
    state[targetKey].assets.push({
      asset_key: key, operation: (isNew || existing?.operation === 'add') ? 'add' : 'replace',
      path: rel, sha256: sha, fit: 'contain', ratio: 'original', anchor: 'center'
    });
    note('参考图已附上；提交修改意见时将一并发给模型', 'ok');
    if (page().key === targetKey) drawAssets();
    updateRail();
    status();
  } catch (error) {
    note('上传失败：' + error.message, 'error');
  } finally {
    uploads--;
  }
}

function handleDroppedFiles(files) {
  const file = files && [...files].find(f => String(f.type || '').startsWith('image/'));
  if (file) upload(file, 'new_' + uid(), true);
}

function handlePasteFiles(e) {
  const file = [...(e.clipboardData?.items || [])].find(x => x.kind === 'file' && String(x.type || '').startsWith('image/'))?.getAsFile();
  if (file) {
    e.preventDefault();
    upload(file, 'new_' + uid(), true);
  }
}

if ($('#attachRefBtn')) {
  $('#attachRefBtn').onclick = () => $('#newFile')?.click();
  $('#attachRefBtn').ondragover = e => e.preventDefault();
  $('#attachRefBtn').ondrop = e => { e.preventDefault(); handleDroppedFiles(e.dataTransfer?.files); };
  $('#attachRefBtn').onpaste = handlePasteFiles;
}
if ($('#feedbackComposer')) {
  $('#feedbackComposer').ondragover = e => {
    if (canUpload) { e.preventDefault(); $('#feedbackComposer').classList.add('drag-over'); }
  };
  $('#feedbackComposer').ondragleave = () => $('#feedbackComposer').classList.remove('drag-over');
  $('#feedbackComposer').ondrop = e => {
    e.preventDefault();
    $('#feedbackComposer').classList.remove('drag-over');
    handleDroppedFiles(e.dataTransfer?.files);
  };
  $('#feedbackComposer').onpaste = handlePasteFiles;
}
if ($('#newFile')) {
  $('#newFile').onchange = e => {
    if (e.target.files[0]) upload(e.target.files[0], 'new_' + uid(), true);
    e.target.value = '';
  };
}

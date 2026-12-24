'use strict';

const THEME_STORAGE_KEY = 'ailog-theme';
const SIDEBAR_STORAGE_KEY = 'ailog-sidebar';

const WORKSPACE_TITLES = {
  'tab-incidents': ['Giám sát Sự cố & Khoanh vùng RCA', '100% Offline · Thuần CPU'],
  'tab-logs': ['Luồng Nhật ký Tập trung & Drain3', 'Che mờ PII · Lưu trữ PostgreSQL & Redis'],
  'tab-diagnostics': ['Công cụ Kiểm thử Kỹ thuật', 'Sanitizer · Topology RCA · Drain3 RAM'],
};

function getSvgNs() {
  const svg = document.getElementById('topology-svg');
  return svg ? svg.namespaceURI : null;
}

const state = {
  theme: 'dark',
  sidebarCollapsed: false,
  topology: { nodes: [], edges: [] },
  incidents: [],
  selectedIncidentId: null,
  selectedDetail: null,
  activeTab: 'tab-incidents',
  activeDetailTab: 'detail-tab-overview',
  drawerOpen: false,
  advicePollTimer: null,
  adviceEventSource: null,
  adviceStreamTimer: null,
  adviceStreamStartedAt: 0,
};

function el(tag, attrs = {}, text = null) {
  const node = document.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (key === 'className') {
      node.className = val;
    } else if (val !== null && val !== undefined) {
      node.setAttribute(key, String(val));
    }
  }
  if (text !== null && text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}

function svgEl(tag, attrs = {}, text = null) {
  const ns = getSvgNs();
  const node = ns ? document.createElementNS(ns, tag) : document.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (key === 'className') {
      node.setAttribute('class', val);
    } else if (val !== null && val !== undefined) {
      node.setAttribute(key, String(val));
    }
  }
  if (text !== null && text !== undefined) {
    node.textContent = String(text);
  }
  return node;
}

function createThemeIcon(isLight) {
  const icon = svgEl('svg', {
    viewBox: '0 0 24 24',
    width: '15',
    height: '15',
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': '2',
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    'aria-hidden': 'true',
  });
  if (isLight) {
    icon.appendChild(svgEl('path', { d: 'M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z' }));
  } else {
    icon.appendChild(svgEl('circle', { cx: '12', cy: '12', r: '4' }));
    icon.appendChild(svgEl('path', { d: 'M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41' }));
  }
  return icon;
}

function applyTheme(theme) {
  const resolved = theme === 'light' ? 'light' : 'dark';
  state.theme = resolved;
  document.documentElement.setAttribute('data-theme', resolved);
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, resolved);
  } catch (_err) {
    // Bỏ qua nếu trình duyệt chặn localStorage ở chế độ riêng tư
  }

  const toggleBtn = document.getElementById('btn-theme-toggle');
  if (toggleBtn) {
    const isLight = resolved === 'light';
    toggleBtn.replaceChildren(
      createThemeIcon(isLight),
      el('span', { className: 'theme-label' }, isLight ? 'Chế độ Tối' : 'Chế độ Sáng')
    );
  }
}

function initTheme() {
  let saved = 'dark';
  try {
    saved = window.localStorage.getItem(THEME_STORAGE_KEY) || 'dark';
  } catch (_err) {
    saved = 'dark';
  }
  applyTheme(saved);
}

function toggleTheme() {
  applyTheme(state.theme === 'light' ? 'dark' : 'light');
}

function applySidebarState(collapsed) {
  state.sidebarCollapsed = Boolean(collapsed);
  const layout = document.getElementById('arc-layout');
  if (layout) {
    layout.classList.toggle('sidebar-collapsed', state.sidebarCollapsed);
  }
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, state.sidebarCollapsed ? '1' : '0');
  } catch (_err) {
    // Bỏ qua nếu localStorage bị chặn
  }
}

function initSidebar() {
  let saved = false;
  try {
    saved = window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1';
  } catch (_err) {
    saved = false;
  }
  applySidebarState(saved);
}

function toggleSidebar() {
  applySidebarState(!state.sidebarCollapsed);
}

function formatLatency(ms) {
  if (ms === null || ms === undefined || Number.isNaN(Number(ms))) return '-';
  const num = Number(ms);
  if (num >= 1000) {
    return `${(num / 1000).toFixed(1)}s`;
  }
  return `${Math.round(num)}ms`;
}

function stripLeadingStepNumber(text) {
  let cleaned = String(text || '').trim();
  cleaned = cleaned.replace(/^\*{1,2}\s*(?=\d+[.)])/, '');
  cleaned = cleaned.replace(/^\d+[.)]\s*/, '');
  const boldMatches = cleaned.match(/\*\*/g) || [];
  if (boldMatches.length % 2 === 1) {
    if (cleaned.endsWith('**')) {
      cleaned = cleaned.slice(0, -2).trim();
    } else if (cleaned.startsWith('**')) {
      cleaned = cleaned.slice(2).trim();
    }
  }
  return cleaned.trim();
}

function appendInlineMarkdown(parent, text) {
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\[(?:SOP|GUIDE)-\d+#sec-\d+\])/g;
  let lastIdx = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > lastIdx) {
      parent.appendChild(document.createTextNode(text.slice(lastIdx, match.index)));
    }
    const token = match[0];
    if (token.startsWith('`') && token.endsWith('`')) {
      parent.appendChild(el('code', { className: 'inline-code' }, token.slice(1, -1)));
    } else if (token.startsWith('**') && token.endsWith('**')) {
      const strongEl = el('strong');
      appendInlineMarkdown(strongEl, token.slice(2, -2));
      parent.appendChild(strongEl);
    } else {
      parent.appendChild(el('span', { className: 'inline-cite' }, token));
    }
    lastIdx = pattern.lastIndex;
  }
  if (lastIdx < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIdx)));
  }
}

function renderFormattedMarkdown(container, rawText) {
  container.replaceChildren();
  const text = String(rawText || '').trim();
  if (!text) {
    container.textContent = '-';
    return;
  }

  let currentList = null;
  let inCodeBlock = false;
  let codeLines = [];

  function flushCodeBlock() {
    if (!codeLines.length) return;
    container.appendChild(el('pre', { className: 'step-code' }, codeLines.join('\n')));
    codeLines = [];
  }

  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (line.startsWith('```')) {
      currentList = null;
      if (!inCodeBlock) {
        inCodeBlock = true;
        codeLines = [];
      } else {
        inCodeBlock = false;
        flushCodeBlock();
      }
      continue;
    }

    if (inCodeBlock) {
      codeLines.push(rawLine);
      continue;
    }

    if (!line || line === '**') {
      currentList = null;
      continue;
    }

    const bulletMatch = line.match(/^[-*•]\s+(.+)$/);
    if (bulletMatch) {
      if (!currentList) {
        currentList = el('ul', { className: 'md-list' });
        container.appendChild(currentList);
      }
      const li = el('li');
      appendInlineMarkdown(li, bulletMatch[1]);
      currentList.appendChild(li);
      continue;
    }

    currentList = null;
    const p = el('p', { className: 'md-p' });
    appendInlineMarkdown(p, line);
    container.appendChild(p);
  }

  if (codeLines.length) {
    flushCodeBlock();
  }

  if (!container.childNodes.length) {
    container.textContent = '-';
  }
}

function renderStepItem(li, stepText) {
  li.replaceChildren();
  const lines = String(stepText || '').split(/\r?\n/);
  let inCodeBlock = false;
  let codeLines = [];
  let isFirstText = true;

  function flushCode() {
    if (!codeLines.length) return;
    li.appendChild(el('pre', { className: 'step-code' }, codeLines.join('\n')));
    codeLines = [];
  }

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (trimmed.startsWith('```')) {
      if (!inCodeBlock) {
        inCodeBlock = true;
        codeLines = [];
      } else {
        inCodeBlock = false;
        flushCode();
      }
      continue;
    }

    if (inCodeBlock) {
      codeLines.push(rawLine);
      continue;
    }

    if (!trimmed || trimmed === '**') continue;

    if (isFirstText) {
      const headSpan = el('span');
      appendInlineMarkdown(headSpan, stripLeadingStepNumber(trimmed));
      li.appendChild(headSpan);
      isFirstText = false;
    } else {
      const subLine = el('div', { className: 'step-subline' });
      appendInlineMarkdown(subLine, trimmed);
      li.appendChild(subLine);
    }
  }

  if (codeLines.length) {
    flushCode();
  }
}

function setBadge(target, mode, nameText, stateText, tooltipText = '') {
  if (!target) return;
  target.classList.remove('warn', 'error');
  if (mode === 'warn' || mode === 'error') {
    target.classList.add(mode);
  }
  target.title = tooltipText || `${nameText}: ${stateText}`;
  target.replaceChildren(
    el('span', { className: 'status-dot' }),
    el('span', { className: 'health-name' }, nameText),
    el('span', { className: 'health-state' }, stateText)
  );
}

function setNotice(id, message, kind = '') {
  const box = document.getElementById(id);
  if (!box) return;
  box.classList.remove('error', 'ok', 'warn');
  if (kind === 'error' || kind === 'ok' || kind === 'warn') {
    box.classList.add(kind);
  }
  box.textContent = message;
}

function renderEmptyRow(tbody, colSpan, message) {
  tbody.replaceChildren();
  const tr = el('tr');
  const td = el('td', { colspan: colSpan }, message);
  tr.appendChild(td);
  tbody.appendChild(tr);
}

function switchTab(tabId) {
  state.activeTab = tabId;
  for (const btn of document.querySelectorAll('.tab-btn')) {
    btn.classList.toggle('active', btn.dataset.tab === tabId);
  }
  for (const panel of document.querySelectorAll('.tab-panel')) {
    panel.classList.toggle('hidden', panel.id !== tabId);
  }
  const meta = WORKSPACE_TITLES[tabId];
  if (meta) {
    const titleEl = document.getElementById('workspace-title');
    const subEl = document.getElementById('workspace-subtitle');
    if (titleEl) titleEl.textContent = meta[0];
    if (subEl) subEl.textContent = meta[1];
  }
}

function switchDetailTab(subtabId) {
  state.activeDetailTab = subtabId;
  for (const btn of document.querySelectorAll('.subtab-btn')) {
    btn.classList.toggle('active', btn.dataset.subtab === subtabId);
  }
  for (const panel of document.querySelectorAll('.subtab-panel')) {
    panel.classList.toggle('hidden', panel.id !== subtabId);
  }
}

function updateDrawerNavButtons() {
  const prevBtn = document.getElementById('btn-prev-incident');
  const nextBtn = document.getElementById('btn-next-incident');
  if (!prevBtn || !nextBtn) return;
  const idx = state.incidents.findIndex((item) => item.incident_id === state.selectedIncidentId);
  prevBtn.disabled = idx <= 0;
  nextBtn.disabled = idx < 0 || idx >= state.incidents.length - 1;
}

function openIncidentDrawer() {
  const drawer = document.getElementById('incident-drawer');
  const backdrop = document.getElementById('drawer-backdrop');
  if (!drawer || !backdrop) return;
  state.drawerOpen = true;
  backdrop.classList.remove('hidden');
  drawer.classList.add('open');
  drawer.setAttribute('aria-hidden', 'false');
  updateDrawerNavButtons();
}

function closeIncidentDrawer() {
  const drawer = document.getElementById('incident-drawer');
  const backdrop = document.getElementById('drawer-backdrop');
  if (!drawer || !backdrop) return;
  stopAdviceStream();
  state.drawerOpen = false;
  drawer.classList.remove('open');
  drawer.setAttribute('aria-hidden', 'true');
  backdrop.classList.add('hidden');
}

function navigateIncident(delta) {
  if (!state.incidents.length) return;
  const idx = state.incidents.findIndex((item) => item.incident_id === state.selectedIncidentId);
  const nextIdx = idx + delta;
  if (nextIdx >= 0 && nextIdx < state.incidents.length) {
    selectIncident(state.incidents[nextIdx].incident_id, { openDrawer: true });
  }
}

async function checkHealth() {
  const badge = document.getElementById('status-badge');
  const kpiServices = document.getElementById('kpi-services');
  try {
    const res = await fetch('/api/v1/health');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const count = (data.registered_services || []).length;
    kpiServices.textContent = String(count);
    setBadge(
      badge,
      'ok',
      'API',
      data.offline_mode ? `Offline (${count})` : `Online (${count})`,
      data.offline_mode
        ? `Máy chủ API đang vận hành 100% Offline (${count} dịch vụ)`
        : `Máy chủ API đang hoạt động (${count} dịch vụ)`
    );
    syncServiceOptions(data.registered_services || []);
  } catch (err) {
    setBadge(badge, 'error', 'API', 'Lỗi', `API mất kết nối: ${err.message}`);
  }
}

function syncServiceOptions(services) {
  const select = document.getElementById('filter-service');
  if (!select || !services.length) return;
  const current = select.value;
  select.replaceChildren(el('option', { value: '' }, 'Tất cả dịch vụ'));
  for (const svc of services) {
    select.appendChild(el('option', { value: svc }, svc));
  }
  select.value = current;
}

async function checkStorageHealth() {
  const dbBadge = document.getElementById('db-badge');
  const redisBadge = document.getElementById('redis-badge');
  try {
    const res = await fetch('/api/v1/system/storage-health');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    setBadge(
      dbBadge,
      data.database_connected ? 'ok' : 'error',
      'PostgreSQL',
      data.database_connected ? 'Sẵn sàng' : 'Mất kết nối',
      data.database_connected ? 'PostgreSQL: Sẵn sàng' : 'PostgreSQL: Chưa kết nối'
    );
    setBadge(
      redisBadge,
      data.redis_connected ? 'ok' : 'warn',
      'Redis',
      data.redis_connected ? 'Sẵn sàng' : 'Chưa kết nối',
      data.redis_connected ? 'Redis: Sẵn sàng' : 'Redis: Chưa kết nối'
    );
  } catch (_err) {
    setBadge(dbBadge, 'error', 'PostgreSQL', 'Lỗi', 'PostgreSQL: Lỗi kiểm tra');
    setBadge(redisBadge, 'error', 'Redis', 'Lỗi', 'Redis: Lỗi kiểm tra');
  }
}

async function checkAdvisorStatus() {
  const badge = document.getElementById('advisor-badge');
  if (!badge) return;
  try {
    const res = await fetch('/api/v1/advisor/status');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (data.active_mode === 'local_gguf') {
      setBadge(
        badge,
        'ok',
        'AI',
        `GGUF (${data.knowledge_documents})`,
        `AI Advisor: Local GGUF (${data.knowledge_documents} tài liệu, ${data.knowledge_chunks} phân đoạn)`
      );
    } else {
      setBadge(
        badge,
        'warn',
        'AI',
        `RAG (${data.knowledge_documents})`,
        `AI Advisor: Structured RAG Fallback (${data.knowledge_documents} tài liệu, lý do: ${data.reason})`
      );
    }
  } catch (_err) {
    setBadge(badge, 'error', 'AI', 'Lỗi', 'AI Advisor: Lỗi kiểm tra trạng thái');
  }
}

async function loadTopology() {
  try {
    const res = await fetch('/api/v1/topology');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.topology = await res.json();
    renderTopologySvg(state.topology, state.selectedDetail);
  } catch (err) {
    setNotice('incident-notice', `Không thể tải sơ đồ dịch vụ: ${err.message}`, 'error');
  }
}

function computeNodePositions(nodes, edges) {
  const tierGroups = {
    edge: [],
    middle: [],
    infra: [],
  };
  for (const node of nodes) {
    if (node.tier === 'edge') {
      tierGroups.edge.push(node);
    } else if (node.tier === 'infrastructure') {
      tierGroups.infra.push(node);
    } else {
      tierGroups.middle.push(node);
    }
  }

  const positions = {};
  const leftMargin = 78;
  const usableWidth = 664;

  function placeRow(items, y) {
    const count = items.length;
    if (!count) return;
    items.forEach((node, idx) => {
      positions[node.name] = {
        x: Math.round(leftMargin + (usableWidth * (idx + 0.5)) / count),
        y,
        node,
      };
    });
  }

  placeRow(tierGroups.edge, 62);
  placeRow(tierGroups.middle, 178);

  // Sắp xếp các nút tầng INFRA theo vị trí trung bình (barycenter) của các dịch vụ gọi tới nó để tránh cắt cạnh
  const incomingCallers = {};
  for (const edge of edges || []) {
    if (!incomingCallers[edge.callee]) {
      incomingCallers[edge.callee] = [];
    }
    incomingCallers[edge.callee].push(edge.caller);
  }

  tierGroups.infra.sort((a, b) => {
    function barycenter(name) {
      const callers = (incomingCallers[name] || []).filter((c) => positions[c]);
      if (!callers.length) return 0;
      const sum = callers.reduce((acc, c) => acc + positions[c].x, 0);
      return sum / callers.length;
    }
    const diff = barycenter(a.name) - barycenter(b.name);
    return diff !== 0 ? diff : a.name.localeCompare(b.name);
  });

  placeRow(tierGroups.infra, 294);
  return positions;
}

function cubicBezierPoint(t, p0, p1, p2, p3) {
  const u = 1 - t;
  const tt = t * t;
  const uu = u * u;
  const uuu = uu * u;
  const ttt = tt * t;
  return {
    x: uuu * p0.x + 3 * uu * t * p1.x + 3 * u * tt * p2.x + ttt * p3.x,
    y: uuu * p0.y + 3 * uu * t * p1.y + 3 * u * tt * p2.y + ttt * p3.y,
  };
}

function renderTopologySvg(topology, incident) {
  const svg = document.getElementById('topology-svg');
  if (!svg) return;
  svg.replaceChildren();

  const defs = svgEl('defs');
  const markerNormal = svgEl('marker', {
    id: 'arrow-normal',
    viewBox: '0 0 10 10',
    refX: '9',
    refY: '5',
    markerWidth: '6',
    markerHeight: '6',
    orient: 'auto-start-reverse',
  });
  markerNormal.appendChild(svgEl('path', { d: 'M 0 1.5 L 10 5 L 0 8.5 z', className: 'topo-marker-normal' }));

  const markerAlert = svgEl('marker', {
    id: 'arrow-alert',
    viewBox: '0 0 10 10',
    refX: '9',
    refY: '5',
    markerWidth: '7',
    markerHeight: '7',
    orient: 'auto-start-reverse',
  });
  markerAlert.appendChild(svgEl('path', { d: 'M 0 1.5 L 10 5 L 0 8.5 z', className: 'topo-marker-alert' }));

  defs.appendChild(markerNormal);
  defs.appendChild(markerAlert);
  svg.appendChild(defs);

  const bands = [
    { label: 'EDGE', y: 8, h: 108, textY: 66, cls: 'topo-band-even' },
    { label: 'APP', y: 122, h: 110, textY: 180, cls: 'topo-band-odd' },
    { label: 'INFRA', y: 238, h: 114, textY: 296, cls: 'topo-band-even' },
  ];
  for (const band of bands) {
    svg.appendChild(svgEl('rect', { x: 8, y: band.y, width: 744, height: band.h, rx: 4, className: band.cls }));
    svg.appendChild(svgEl('text', { x: 20, y: band.textY, className: 'topo-tier-label' }, band.label));
  }
  svg.appendChild(svgEl('line', { x1: 16, y1: 119, x2: 744, y2: 119, className: 'topo-tier-line' }));
  svg.appendChild(svgEl('line', { x1: 16, y1: 235, x2: 744, y2: 235, className: 'topo-tier-line' }));

  const nodes = topology.nodes || [];
  const edges = topology.edges || [];
  if (!nodes.length) {
    svg.appendChild(
      svgEl('text', { x: 380, y: 180, 'text-anchor': 'middle', className: 'topo-tier-label' }, 'Chưa có dữ liệu sơ đồ')
    );
    return;
  }

  const pos = computeNodePositions(nodes, edges);
  const rootSvc = incident ? incident.root_cause_service : null;
  const impactedSet = new Set(incident ? incident.impacted_services || [] : []);
  const blastSet = new Set(incident ? incident.blast_radius || [] : []);
  const activeSet = new Set(impactedSet);
  if (rootSvc) activeSet.add(rootSvc);

  const boxW = 156;
  const boxH = 54;

  edges.forEach((edge, idx) => {
    const from = pos[edge.caller];
    const to = pos[edge.callee];
    if (!from || !to) return;

    const x1 = from.x;
    const y1 = from.y + boxH / 2;
    const x2 = to.x;
    const y2 = to.y - boxH / 2;
    const cy = Math.round((y1 + y2) / 2);
    const d = `M ${x1} ${y1} C ${x1} ${cy}, ${x2} ${cy}, ${x2} ${y2}`;
    const isHot = activeSet.has(edge.caller) && activeSet.has(edge.callee);

    svg.appendChild(
      svgEl('path', {
        d,
        className: isHot ? 'topo-edge-active' : 'topo-edge',
        'marker-end': isHot ? 'url(#arrow-alert)' : 'url(#arrow-normal)',
      })
    );

    const t = idx % 2 === 0 ? 0.45 : 0.55;
    const pt = cubicBezierPoint(
      t,
      { x: x1, y: y1 },
      { x: x1, y: cy },
      { x: x2, y: cy },
      { x: x2, y: y2 }
    );
    svg.appendChild(
      svgEl(
        'text',
        {
          x: Math.round(pt.x),
          y: Math.round(pt.y + 3.5),
          'text-anchor': 'middle',
          className: isHot ? 'topo-edge-label topo-edge-label-active' : 'topo-edge-label',
        },
        edge.dependency_type
      )
    );
  });

  for (const node of nodes) {
    const p = pos[node.name];
    if (!p) continue;

    let cls = 'topo-node topo-node-healthy';
    let roleLabel = 'Ổn định';
    if (rootSvc && node.name === rootSvc) {
      cls = 'topo-node topo-node-root';
      roleLabel = 'Lỗi gốc';
    } else if (impactedSet.has(node.name)) {
      cls = 'topo-node topo-node-impacted';
      roleLabel = 'Ảnh hưởng trực tiếp';
    } else if (blastSet.has(node.name)) {
      cls = 'topo-node topo-node-blast';
      roleLabel = 'Nguy cơ lan truyền';
    }

    const left = p.x - boxW / 2;
    const top = p.y - boxH / 2;
    const g = svgEl('g', { className: cls });
    g.appendChild(svgEl('title', {}, `${node.name} (${node.tier}): ${node.description || roleLabel}`));

    g.appendChild(
      svgEl('rect', {
        x: left,
        y: top,
        width: boxW,
        height: boxH,
        rx: 6,
        className: 'topo-node-box',
      })
    );
    g.appendChild(
      svgEl('text', { x: p.x, y: p.y - 4, 'text-anchor': 'middle', className: 'topo-node-title' }, node.name)
    );
    g.appendChild(
      svgEl('text', { x: p.x, y: p.y + 14, 'text-anchor': 'middle', className: 'topo-node-role' }, roleLabel)
    );

    g.addEventListener('click', () => {
      const filterSelect = document.getElementById('filter-service');
      if (filterSelect) {
        filterSelect.value = node.name;
      }
      switchTab('tab-logs');
      loadStoredLogs();
    });

    svg.appendChild(g);
  }
}

async function updateOpenIncidentsKpi() {
  const kpiOpen = document.getElementById('kpi-open-incidents');
  if (!kpiOpen) return;
  try {
    const [openRes, invRes] = await Promise.all([
      fetch('/api/v1/incidents?status=OPEN&limit=500'),
      fetch('/api/v1/incidents?status=INVESTIGATING&limit=500'),
    ]);
    if (!openRes.ok || !invRes.ok) return;
    const [openData, invData] = await Promise.all([openRes.json(), invRes.json()]);
    const totalActive =
      (Array.isArray(openData) ? openData.length : 0) +
      (Array.isArray(invData) ? invData.length : 0);
    kpiOpen.textContent = String(totalActive);
  } catch (_err) {
    // Giữ nguyên giá trị KPI nếu API tạm thời chưa sẵn sàng
  }
}

async function loadIncidents() {
  const tbody = document.getElementById('incidents-tbody');
  const statusFilter = document.getElementById('filter-incident-status').value;
  const params = new URLSearchParams({ limit: '50' });
  if (statusFilter) params.set('status', statusFilter);

  try {
    const res = await fetch(`/api/v1/incidents?${params.toString()}`);
    const data = await res.json();
    if (!res.ok) {
      setNotice('incident-notice', data.detail || `Lỗi HTTP ${res.status}`, 'error');
      renderEmptyRow(tbody, 5, 'Chưa thể truy vấn danh sách sự cố từ PostgreSQL.');
      return;
    }

    state.incidents = Array.isArray(data) ? data : [];
    await updateOpenIncidentsKpi();

    if (!state.incidents.length) {
      state.selectedIncidentId = null;
      state.selectedDetail = null;
      renderTopologySvg(state.topology, null);
      renderEmptyDetail();
      renderEmptyRow(tbody, 5, 'Chưa có ca sự cố nào được ghi nhận.');
      return;
    }

    tbody.replaceChildren();
    for (const inc of state.incidents) {
      const tr = el('tr', {
        className: `clickable ${inc.incident_id === state.selectedIncidentId ? 'selected' : ''}`,
      });
      tr.appendChild(el('td', { className: 'mono' }, inc.incident_id));

      const sevTd = el('td');
      sevTd.appendChild(el('span', { className: `pill sev-${inc.severity}` }, inc.severity));
      tr.appendChild(sevTd);

      tr.appendChild(el('td', { className: 'mono' }, inc.root_cause_service || '-'));

      const stTd = el('td');
      stTd.appendChild(el('span', { className: `pill st-${inc.status}` }, inc.status));
      tr.appendChild(stTd);

      tr.appendChild(el('td', { className: 'mono' }, inc.error_category || '-'));

      tr.addEventListener('click', () => {
        selectIncident(inc.incident_id, { openDrawer: true });
      });
      tbody.appendChild(tr);
    }

    const targetId =
      state.selectedIncidentId &&
      state.incidents.some((item) => item.incident_id === state.selectedIncidentId)
        ? state.selectedIncidentId
        : state.incidents[0].incident_id;
    await selectIncident(targetId, { openDrawer: state.drawerOpen });
  } catch (err) {
    setNotice('incident-notice', `Lỗi kết nối khi tải danh sách sự cố: ${err.message}`, 'error');
    renderEmptyRow(tbody, 5, 'Không thể kết nối tới API sự cố.');
  }
}

function updateStatusActionButtons(status) {
  const map = {
    INVESTIGATING: 'btn-status-investigating',
    RESOLVED: 'btn-status-resolved',
    OPEN: 'btn-status-reopen',
  };
  for (const [key, btnId] of Object.entries(map)) {
    const btn = document.getElementById(btnId);
    if (btn) {
      btn.classList.toggle('is-active', status === key);
    }
  }
}

function renderEmptyDetail() {
  const card = document.getElementById('incident-detail-card');
  if (!card) return;
  document.getElementById('detail-title').textContent = 'Chi tiết Ca Sự cố';
  document.getElementById('detail-grid').replaceChildren();
  updateStatusActionButtons('');
  document.getElementById('anomaly-bars').replaceChildren(
    el('div', { className: 'hint' }, 'Chọn một ca sự cố hoặc mở mục Kịch bản giả lập để xem chi tiết.')
  );
  document.getElementById('sop-title').textContent = 'Quy trình Xử lý Chuẩn (SOP)';
  document.getElementById('sop-steps').replaceChildren(
    el('li', { className: 'hint' }, 'Chưa có quy trình SOP được liên kết.')
  );
  document.getElementById('sop-content').textContent = 'Chưa có quy trình SOP được liên kết.';
  clearAdvicePolling();
  stopAdviceStream();
  renderEmptyAdvice(
    'Chọn sự cố và bấm "Đề xuất AI" để tra cứu SOP và sinh hướng xử lý theo luồng trực tiếp.'
  );
  updateDrawerNavButtons();
}

function clearAdvicePolling() {
  if (state.advicePollTimer !== null) {
    window.clearTimeout(state.advicePollTimer);
    state.advicePollTimer = null;
  }
}

function stopAdviceStream() {
  if (state.adviceEventSource !== null) {
    state.adviceEventSource.close();
    state.adviceEventSource = null;
  }
  if (state.adviceStreamTimer !== null) {
    window.clearInterval(state.adviceStreamTimer);
    state.adviceStreamTimer = null;
  }
  const btnGen = document.getElementById('btn-generate-advice');
  const btnRef = document.getElementById('btn-refresh-advice');
  const btnStop = document.getElementById('btn-stop-advice');
  if (btnGen) btnGen.disabled = false;
  if (btnRef) btnRef.disabled = false;
  if (btnStop) btnStop.classList.add('hidden');
}

function renderEmptyAdvice(message) {
  const pill = document.getElementById('advisor-mode-pill');
  const meta = document.getElementById('advisor-meta');
  const body = document.getElementById('advisor-body');
  const streamBox = document.getElementById('advisor-stream-box');
  if (!pill || !meta || !body) return;
  pill.className = 'pill mode-pending';
  pill.textContent = 'Chưa phân tích';
  meta.textContent = message;
  body.classList.add('hidden');
  if (streamBox) {
    streamBox.classList.add('hidden');
    document.getElementById('advisor-stream-text').replaceChildren();
  }
  document.getElementById('advisor-summary').replaceChildren();
  document.getElementById('advisor-explanation').replaceChildren();
  document.getElementById('advisor-steps').replaceChildren();
  document.getElementById('advisor-citations').replaceChildren();
}

function renderAdvice(advice) {
  if (!advice) {
    renderEmptyAdvice(
      'Chưa có kết quả tư vấn AI cho ca sự cố này. Bấm "Đề xuất AI" để khởi chạy bất đồng bộ.'
    );
    return;
  }

  const pill = document.getElementById('advisor-mode-pill');
  const meta = document.getElementById('advisor-meta');
  const body = document.getElementById('advisor-body');
  if (!pill || !meta || !body) return;

  if (advice.status === 'PENDING') {
    pill.className = 'pill mode-pending';
    pill.textContent = 'ĐANG XỬ LÝ (PENDING)';
    meta.textContent = `Đang chạy truy hồi RAG + phân tích trên nền (${advice.advisor_mode})...`;
    body.classList.add('hidden');
    return;
  }

  if (advice.status === 'FAILED') {
    pill.className = 'pill mode-failed';
    pill.textContent = 'THẤT BẠI (FAILED)';
    meta.textContent = `Không thể sinh tư vấn AI: ${advice.error_message || 'Lỗi không xác định'}`;
    body.classList.add('hidden');
    return;
  }

  const isGguf = advice.advisor_mode === 'local_gguf';
  pill.className = `pill ${isGguf ? 'mode-gguf' : 'mode-fallback'}`;
  pill.textContent = isGguf ? `LOCAL GGUF (${advice.model_name})` : `RAG FALLBACK (${advice.model_name})`;

  const latencyLabel = formatLatency(advice.latency_ms);
  const cacheLabel = advice.cached ? 'từ bộ đệm DB' : 'mới phân tích';
  const fallbackInfo = advice.fallback_reason ? ` · lý do fallback: ${advice.fallback_reason}` : '';
  meta.textContent = `Hoàn tất (${cacheLabel}) · Thời gian: ${latencyLabel}${fallbackInfo}`;

  renderFormattedMarkdown(document.getElementById('advisor-summary'), advice.summary || '-');
  renderFormattedMarkdown(
    document.getElementById('advisor-explanation'),
    advice.root_cause_explanation || '-'
  );

  const stepsEl = document.getElementById('advisor-steps');
  stepsEl.replaceChildren();
  for (const step of advice.recommended_steps || []) {
    const li = el('li');
    renderStepItem(li, step);
    stepsEl.appendChild(li);
  }

  const citEl = document.getElementById('advisor-citations');
  citEl.replaceChildren();
  const citations = advice.citations || [];
  if (!citations.length) {
    citEl.appendChild(el('span', { className: 'hint' }, 'Không có trích dẫn SOP đi kèm.'));
  } else {
    for (const cit of citations) {
      citEl.appendChild(
        el(
          'span',
          { className: 'citation-chip', title: cit.title },
          `[${cit.chunk_id}] ${cit.section_heading} (${cit.score})`
        )
      );
    }
  }

  body.classList.remove('hidden');
}

function pollAdviceResult(incidentId, attempt = 0) {
  clearAdvicePolling();
  if (attempt >= 15 || state.selectedIncidentId !== incidentId) {
    if (attempt >= 15) {
      setNotice('incident-notice', 'Tác vụ AI vẫn đang chạy nền, vui lòng bấm "Tải lại" sau ít giây.', 'warn');
    }
    return;
  }
  state.advicePollTimer = window.setTimeout(async () => {
    try {
      const res = await fetch(`/api/v1/incidents/${encodeURIComponent(incidentId)}/advice`);
      if (!res.ok) {
        pollAdviceResult(incidentId, attempt + 1);
        return;
      }
      const advice = await res.json();
      if (state.selectedIncidentId !== incidentId) return;
      renderAdvice(advice);
      if (advice.status === 'PENDING') {
        pollAdviceResult(incidentId, attempt + 1);
      }
    } catch (_err) {
      pollAdviceResult(incidentId, attempt + 1);
    }
  }, 1000);
}

function requestIncidentAdvice(forceRefresh = false) {
  if (!state.selectedIncidentId) {
    setNotice('incident-notice', 'Vui lòng chọn một ca sự cố trước khi chạy Trợ lý AI.', 'error');
    return;
  }

  const targetId = state.selectedIncidentId;
  clearAdvicePolling();
  stopAdviceStream();

  const btnGen = document.getElementById('btn-generate-advice');
  const btnRef = document.getElementById('btn-refresh-advice');
  const btnStop = document.getElementById('btn-stop-advice');
  const pill = document.getElementById('advisor-mode-pill');
  const meta = document.getElementById('advisor-meta');
  const body = document.getElementById('advisor-body');
  const streamBox = document.getElementById('advisor-stream-box');
  const streamText = document.getElementById('advisor-stream-text');

  btnGen.disabled = true;
  btnRef.disabled = true;
  if (btnStop) btnStop.classList.remove('hidden');

  pill.className = 'pill mode-streaming';
  pill.textContent = 'ĐANG KẾT NỐI...';
  state.adviceStreamStartedAt = Date.now();
  meta.textContent = 'Đang truy hồi kho SOP nội bộ và khởi tạo luồng AI...';
  body.classList.add('hidden');
  streamText.replaceChildren();
  streamBox.classList.remove('hidden');

  const url =
    `/api/v1/incidents/${encodeURIComponent(targetId)}/advise/stream` +
    `?force_refresh=${forceRefresh ? 'true' : 'false'}`;
  const source = new EventSource(url);
  state.adviceEventSource = source;
  let activeModelLabel = 'local_gguf';

  state.adviceStreamTimer = window.setInterval(() => {
    const elapsedSec = ((Date.now() - state.adviceStreamStartedAt) / 1000).toFixed(0);
    meta.textContent = `Đang sinh phân tích trực tiếp (${activeModelLabel}) · ${elapsedSec}s...`;
  }, 1000);

  source.addEventListener('start', (event) => {
    if (state.selectedIncidentId !== targetId) {
      stopAdviceStream();
      return;
    }
    try {
      const info = JSON.parse(event.data);
      activeModelLabel = info.model_name || info.advisor_mode || 'AI';
      pill.className = 'pill mode-streaming';
      pill.textContent =
        info.advisor_mode === 'local_gguf'
          ? `STREAMING (${activeModelLabel})`
          : `RAG (${activeModelLabel})`;
      meta.textContent = `Đang sinh phân tích trực tiếp (${activeModelLabel})...`;
    } catch (_err) {
      // Bỏ qua lỗi parse metadata phụ
    }
  });

  source.addEventListener('chunk', (event) => {
    if (state.selectedIncidentId !== targetId) {
      stopAdviceStream();
      return;
    }
    try {
      const payload = JSON.parse(event.data);
      renderFormattedMarkdown(streamText, payload.text || '');
    } catch (_err) {
      // Bỏ qua chunk lỗi định dạng
    }
  });

  source.addEventListener('done', (event) => {
    stopAdviceStream();
    streamBox.classList.add('hidden');
    if (state.selectedIncidentId !== targetId) return;
    try {
      const finalAdvice = JSON.parse(event.data);
      renderAdvice(finalAdvice);
    } catch (err) {
      meta.textContent = `Không đọc được kết quả tư vấn AI: ${err.message}`;
    }
  });

  source.addEventListener('error', (event) => {
    stopAdviceStream();
    streamBox.classList.add('hidden');
    if (state.selectedIncidentId !== targetId) return;
    pill.className = 'pill mode-failed';
    pill.textContent = 'GIÁN ĐOẠN';
    let detail = 'Mất kết nối luồng tư vấn AI. Vui lòng thử lại.';
    if (event && typeof event.data === 'string' && event.data) {
      try {
        const parsed = JSON.parse(event.data);
        if (parsed.detail) detail = parsed.detail;
      } catch (_err) {
        // Dùng thông báo mặc định
      }
    }
    meta.textContent = detail;
  });
}

async function selectIncident(incidentId, { openDrawer = false } = {}) {
  stopAdviceStream();
  state.selectedIncidentId = incidentId;
  for (const row of document.querySelectorAll('#incidents-tbody tr')) {
    const firstCell = row.firstChild ? row.firstChild.textContent : '';
    row.classList.toggle('selected', firstCell === incidentId);
  }
  updateDrawerNavButtons();

  try {
    const res = await fetch(`/api/v1/incidents/${encodeURIComponent(incidentId)}`);
    if (state.selectedIncidentId !== incidentId) return;
    const detail = await res.json();
    if (state.selectedIncidentId !== incidentId) return;
    if (!res.ok) {
      setNotice('incident-notice', detail.detail || `Lỗi HTTP ${res.status}`, 'error');
      return;
    }
    state.selectedDetail = detail;
    renderTopologySvg(state.topology, detail);
    renderIncidentDetail(detail);
    if (openDrawer) {
      openIncidentDrawer();
    }
  } catch (err) {
    if (state.selectedIncidentId !== incidentId) return;
    setNotice('incident-notice', `Không thể tải chi tiết sự cố ${incidentId}: ${err.message}`, 'error');
  }
}

function renderIncidentDetail(detail) {
  document.getElementById('detail-title').textContent =
    `${detail.incident_id} — ${detail.title} (${detail.status})`;
  updateStatusActionButtons(detail.status);

  const grid = document.getElementById('detail-grid');
  grid.replaceChildren();

  const pairs = [
    ['Dịch vụ gây lỗi gốc', detail.root_cause_service || '-', true],
    ['Nhóm lỗi & Mức độ', `${detail.error_category || '-'} (${detail.severity})`, true],
    ['Quy trình khuyến nghị', detail.runbook_id || 'Chưa ánh xạ', true],
    ['Dịch vụ bị ảnh hưởng', (detail.impacted_services || []).join(', ') || 'Không có', true],
    ['Phạm vi tiềm tàng (Blast Radius)', (detail.blast_radius || []).join(', ') || 'Không có', true],
    ['Nguyên nhân nghi ngờ', detail.suspected_cause || '-', false],
  ];

  for (const [label, value, isMono] of pairs) {
    const box = el('div', { className: 'detail-box' });
    box.appendChild(el('div', { className: 'label' }, label));
    box.appendChild(el('div', { className: isMono ? 'val mono' : 'val' }, value));
    grid.appendChild(box);
  }

  const bars = document.getElementById('anomaly-bars');
  bars.replaceChildren();
  const events = detail.anomaly_events || [];
  if (!events.length) {
    bars.appendChild(el('div', { className: 'hint' }, 'Không có sự kiện bất thường đi kèm.'));
  } else {
    for (const ev of events) {
      const item = el('div', { className: 'score-item' });
      const pct = Math.round(Math.min(1, Math.max(0, ev.anomaly_score)) * 100);
      const head = el('div', { className: 'score-head' });
      head.appendChild(el('span', {}, `${ev.service} (${ev.detector_mode})`));
      head.appendChild(el('span', {}, `${pct}% (${ev.anomaly_score})`));
      item.appendChild(head);

      const track = el('div', { className: 'score-bar-track' });
      const barTier =
        ev.anomaly_score >= 0.85
          ? 'bar-critical'
          : ev.anomaly_score >= 0.7
            ? 'bar-high'
            : 'bar-medium';
      const fill = el('div', { className: `score-bar-fill ${barTier}` });
      fill.style.width = `${pct}%`;
      track.appendChild(fill);
      item.appendChild(track);

      const feats = ev.features || {};
      const metaText =
        `error_rate=${feats.error_rate ?? 0} · p95_latency=${feats.p95_latency_ms ?? 0}ms · ` +
        `tín hiệu=${(ev.reasons || []).join(', ') || '-'}`;
      item.appendChild(el('div', { className: 'score-meta' }, metaText));
      bars.appendChild(item);
    }
  }

  const sopTitle = document.getElementById('sop-title');
  const sopSteps = document.getElementById('sop-steps');
  const sopContent = document.getElementById('sop-content');
  sopSteps.replaceChildren();

  if (detail.runbook) {
    sopTitle.textContent = `${detail.runbook.runbook_id}: ${detail.runbook.title}`;
    const steps = detail.runbook.summary_steps || [];
    if (steps.length) {
      for (const step of steps) {
        const li = el('li');
        renderStepItem(li, step);
        sopSteps.appendChild(li);
      }
    } else {
      sopSteps.appendChild(el('li', { className: 'hint' }, 'Xem chi tiết trong tab Toàn văn Quy trình SOP.'));
    }
    sopContent.textContent = detail.runbook.content;
  } else {
    sopTitle.textContent = 'Quy trình Xử lý Chuẩn (SOP)';
    sopSteps.appendChild(el('li', { className: 'hint' }, 'Chưa có quy trình SOP tương ứng.'));
    sopContent.textContent = 'Chưa có quy trình SOP tương ứng.';
  }

  clearAdvicePolling();
  stopAdviceStream();
  const streamBox = document.getElementById('advisor-stream-box');
  if (streamBox) {
    streamBox.classList.add('hidden');
    document.getElementById('advisor-stream-text').replaceChildren();
  }
  renderAdvice(detail.latest_advice || null);
  if (detail.latest_advice && detail.latest_advice.status === 'PENDING') {
    pollAdviceResult(detail.incident_id, 0);
  }
}

async function updateSelectedIncidentStatus(newStatus) {
  if (!state.selectedIncidentId) {
    setNotice('incident-notice', 'Vui lòng chọn một ca sự cố trước khi đổi trạng thái.', 'error');
    return;
  }
  try {
    const res = await fetch(
      `/api/v1/incidents/${encodeURIComponent(state.selectedIncidentId)}/status`,
      {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: newStatus }),
      }
    );
    const data = await res.json();
    if (!res.ok) {
      setNotice('incident-notice', data.detail || `Lỗi HTTP ${res.status}`, 'error');
      return;
    }
    setNotice(
      'incident-notice',
      `Đã cập nhật trạng thái sự cố ${data.incident_id} thành ${data.status}.`,
      'ok'
    );
    await loadIncidents();
  } catch (err) {
    setNotice('incident-notice', `Lỗi cập nhật trạng thái: ${err.message}`, 'error');
  }
}

async function runAnalysisNow() {
  const btn = document.getElementById('btn-run-analysis');
  btn.disabled = true;
  try {
    const res = await fetch('/api/v1/analysis/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lookback_minutes: 60 }),
    });
    const data = await res.json();
    if (!res.ok) {
      setNotice('incident-notice', data.detail || `Lỗi HTTP ${res.status}`, 'error');
      return;
    }
    setNotice(
      'incident-notice',
      `Đã phân tích ${data.logs_analyzed} nhật ký (${data.windows_evaluated} cửa sổ), phát hiện ${data.anomalies_detected} bất thường, tạo mới ${data.incidents_created} và cập nhật ${data.incidents_updated} ca sự cố.`,
      'ok'
    );
    if (data.incidents && data.incidents.length) {
      state.selectedIncidentId = data.incidents[0].incident_id;
    }
    await loadIncidents();
  } catch (err) {
    setNotice('incident-notice', `Lỗi khi chạy phân tích sự cố: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

function buildScenarioDemoRecords(scenario) {
  const nowIso = new Date().toISOString();
  const traceId = `tr-${Math.floor(100000 + Math.random() * 900000)}`;
  const baseline = [
    {
      timestamp: nowIso,
      service: 'api-gateway',
      level: 'INFO',
      trace_id: traceId,
      raw_message: `GET /api/v1/verify status=200 latency_ms=14 trace_id=${traceId}`,
    },
    {
      timestamp: nowIso,
      service: 'auth-service',
      level: 'INFO',
      trace_id: traceId,
      raw_message: `Token verified for client_unit=UNIT_12 latency_ms=18 trace_id=${traceId}`,
    },
    {
      timestamp: nowIso,
      service: 'query-service',
      level: 'INFO',
      trace_id: traceId,
      raw_message: `Record lookup id=001200112233 cache_hit=true latency_ms=21 trace_id=${traceId}`,
    },
  ];

  const scenarioMap = {
    db_pool_exhaustion: [
      {
        timestamp: nowIso,
        service: 'core-database',
        level: 'ERROR',
        raw_message: 'FATAL: remaining connection slots are reserved (active_conn=100/100, wait_lock_ms=7200)',
      },
      {
        timestamp: nowIso,
        service: 'core-database',
        level: 'ERROR',
        raw_message: 'FATAL: remaining connection slots are reserved (active_conn=100/100, wait_lock_ms=8400)',
      },
      {
        timestamp: nowIso,
        service: 'query-service',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `PoolTimeoutException: failed acquiring DB connection after 5000ms for id=001200889911 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'sync-worker',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `Batch sync aborted: OperationalError connection pool exhausted on core-database api_key=sec_8899 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'api-gateway',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `HTTP 504 Gateway Timeout upstream=query-service duration_ms=5012 trace_id=${traceId}`,
      },
    ],
    auth_keystore_error: [
      {
        timestamp: nowIso,
        service: 'auth-service',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `SignatureVerificationError: certificate keystore expired or unreadable api_key=sec_4455 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'auth-service',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `SignatureVerificationError: certificate keystore expired or unreadable api_key=sec_4456 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'api-gateway',
        level: 'WARN',
        trace_id: traceId,
        raw_message: `HTTP 502 Bad Gateway upstream=auth-service verify_failed trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'api-gateway',
        level: 'WARN',
        trace_id: traceId,
        raw_message: `HTTP 502 Bad Gateway upstream=auth-service verify_failed trace_id=${traceId}`,
      },
    ],
    redis_oom_eviction: [
      {
        timestamp: nowIso,
        service: 'redis-cache',
        level: 'ERROR',
        raw_message: 'OOM command not allowed when used memory > maxmemory (used_mb=128/128, evicted_keys=780)',
      },
      {
        timestamp: nowIso,
        service: 'redis-cache',
        level: 'ERROR',
        raw_message: 'OOM command not allowed when used memory > maxmemory (used_mb=128/128, evicted_keys=910)',
      },
      {
        timestamp: nowIso,
        service: 'auth-service',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `RedisTimeoutError: session cache read failed after 1500ms client_unit=UNIT_24 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'query-service',
        level: 'WARN',
        trace_id: traceId,
        raw_message: `CacheFallbackWarning: redis-cache unavailable, falling back to core-database id=001200778899 latency_ms=680 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'api-gateway',
        level: 'WARN',
        trace_id: traceId,
        raw_message: `SlowUpstreamWarning: elevated response latency upstream=query-service duration_ms=3120 trace_id=${traceId}`,
      },
    ],
    query_upstream_timeout: [
      {
        timestamp: nowIso,
        service: 'query-service',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `WorkerPoolStarvedError: query execution exceeded deadline 4500ms cpu_pct=98 id=001200334455 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'query-service',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `WorkerPoolStarvedError: query execution exceeded deadline 4500ms cpu_pct=99 id=001200334456 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'api-gateway',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `HTTP 504 Gateway Timeout upstream=query-service duration_ms=5140 trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'api-gateway',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `HTTP 504 Gateway Timeout upstream=query-service duration_ms=5190 trace_id=${traceId}`,
      },
    ],
    network_partition_error: [
      {
        timestamp: nowIso,
        service: 'sync-worker',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `ConnectionRefusedError: connection refused while dialing core-database:5432 socket timeout trace_id=${traceId}`,
      },
      {
        timestamp: nowIso,
        service: 'sync-worker',
        level: 'ERROR',
        trace_id: traceId,
        raw_message: `BrokenPipeError: connection reset by peer dns lookup failed network unreachable batch_id=BATCH_14 trace_id=${traceId}`,
      },
    ],
  };

  return [...baseline, ...(scenarioMap[scenario] || scenarioMap.db_pool_exhaustion)];
}

async function ingestAndAnalyzeScenario() {
  const btn = document.getElementById('btn-demo-scenario');
  const scenario = document.getElementById('demo-scenario').value;
  btn.disabled = true;
  try {
    const records = buildScenarioDemoRecords(scenario);
    const ingestRes = await fetch('/api/v1/logs/ingest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ records }),
    });
    const ingestData = await ingestRes.json();
    if (!ingestRes.ok) {
      setNotice('incident-notice', ingestData.detail || `Lỗi HTTP ${ingestRes.status}`, 'error');
      return;
    }

    const analysisRes = await fetch('/api/v1/analysis/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lookback_minutes: 60 }),
    });
    const analysisData = await analysisRes.json();
    if (!analysisRes.ok) {
      setNotice('incident-notice', analysisData.detail || `Lỗi HTTP ${analysisRes.status}`, 'error');
      return;
    }

    if (analysisData.incidents && analysisData.incidents.length) {
      state.selectedIncidentId = analysisData.incidents[0].incident_id;
    }
    setNotice(
      'incident-notice',
      `Kịch bản "${scenario}": đã thu thập ${ingestData.ingested_count} bản ghi (ẩn ${ingestData.masked_total} PII), phát hiện ${analysisData.anomalies_detected} bất thường.`,
      'ok'
    );
    await Promise.all([
      loadIncidents(),
      loadStoredLogs(),
      loadStoredTemplates(),
      checkStorageHealth(),
    ]);
  } catch (err) {
    setNotice('incident-notice', `Lỗi khi mô phỏng & phân tích sự cố: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

async function loadStoredLogs() {
  const tbody = document.getElementById('logs-tbody');
  const kpiLogs = document.getElementById('kpi-logs');
  const params = new URLSearchParams({ limit: '50' });
  const service = document.getElementById('filter-service').value;
  const level = document.getElementById('filter-level').value;
  const traceId = document.getElementById('filter-trace').value.trim();
  if (service) params.set('service', service);
  if (level) params.set('level', level);
  if (traceId) params.set('trace_id', traceId);

  try {
    const res = await fetch(`/api/v1/logs?${params.toString()}`);
    const data = await res.json();
    if (!res.ok) {
      setNotice(
        'stream-notice',
        `${data.detail || `HTTP ${res.status}`} Hãy bật docker compose và chạy alembic upgrade head.`,
        'error'
      );
      renderEmptyRow(tbody, 6, 'Chưa thể truy vấn nhật ký từ PostgreSQL.');
      return;
    }
    const items = data.items || [];
    kpiLogs.textContent = String(data.total_count ?? items.length);
    if (!items.length) {
      renderEmptyRow(tbody, 6, 'Chưa có bản ghi nhật ký phù hợp bộ lọc.');
      return;
    }
    tbody.replaceChildren();
    for (const item of items) {
      const tr = el('tr');
      tr.appendChild(el('td', { className: 'mono' }, item.timestamp));
      tr.appendChild(el('td', { className: 'mono' }, item.service));

      const lvlTd = el('td');
      lvlTd.appendChild(el('span', { className: `pill lvl-${item.level}` }, item.level));
      tr.appendChild(lvlTd);

      tr.appendChild(el('td', { className: 'mono' }, item.template_id));
      tr.appendChild(el('td', { className: 'mono' }, item.trace_id || '-'));
      tr.appendChild(el('td', { className: 'mono' }, item.sanitized_message));
      tbody.appendChild(tr);
    }
  } catch (err) {
    setNotice('stream-notice', `Lỗi kết nối khi tải nhật ký: ${err.message}`, 'error');
    renderEmptyRow(tbody, 6, 'Không thể kết nối tới API tra cứu nhật ký.');
  }
}

async function loadStoredTemplates() {
  const tbody = document.getElementById('templates-tbody');
  const kpiTemplates = document.getElementById('kpi-templates');
  try {
    const res = await fetch('/api/v1/templates?limit=500');
    const data = await res.json();
    if (!res.ok) {
      renderEmptyRow(tbody, 4, data.detail || 'Chưa thể tải danh mục mẫu từ PostgreSQL.');
      return;
    }
    if (!Array.isArray(data) || !data.length) {
      kpiTemplates.textContent = '0';
      renderEmptyRow(tbody, 4, 'Chưa có mẫu nhật ký nào được lưu trong cơ sở dữ liệu.');
      return;
    }
    kpiTemplates.textContent = String(data.length);
    tbody.replaceChildren();
    for (const tpl of data) {
      const tr = el('tr');
      tr.appendChild(el('td', { className: 'mono' }, tpl.template_id));
      tr.appendChild(el('td', { className: 'mono' }, tpl.service));
      tr.appendChild(el('td', { className: 'mono' }, String(tpl.occurrence_count)));
      tr.appendChild(el('td', { className: 'mono' }, tpl.template_pattern));
      tbody.appendChild(tr);
    }
  } catch (err) {
    renderEmptyRow(tbody, 4, `Lỗi kết nối khi tải mẫu: ${err.message}`);
  }
}

async function ingestSampleIncidentBatch() {
  const btn = document.getElementById('btn-ingest-sample');
  btn.disabled = true;
  try {
    const records = buildScenarioDemoRecords('db_pool_exhaustion');
    const res = await fetch('/api/v1/logs/ingest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ records }),
    });
    const data = await res.json();
    if (!res.ok) {
      setNotice('stream-notice', data.detail || `Lỗi HTTP ${res.status}`, 'error');
      return;
    }
    const redisNote = data.window_updated
      ? 'Đã cập nhật bộ đệm cửa sổ trượt Redis.'
      : 'Lưu ý: Redis chưa sẵn sàng nên bỏ qua cập nhật bộ đệm.';
    setNotice(
      'stream-notice',
      `Đã thu thập ${data.ingested_count} bản ghi (${data.unique_templates} mẫu Drain3), che mờ ${data.masked_total} dữ liệu nhạy cảm. ${redisNote}`,
      'ok'
    );
    await Promise.all([loadStoredLogs(), loadStoredTemplates(), checkStorageHealth()]);
  } catch (err) {
    setNotice('stream-notice', `Lỗi kết nối khi bơm lô mẫu: ${err.message}`, 'error');
  } finally {
    btn.disabled = false;
  }
}

async function postJson(url, payload, outputId) {
  const outEl = document.getElementById(outputId);
  outEl.textContent = 'Đang xử lý...';
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      outEl.textContent = `Lỗi HTTP ${res.status}:\n` + JSON.stringify(data, null, 2);
      return;
    }
    outEl.textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    outEl.textContent = `Lỗi kết nối tới máy chủ API: ${err.message}`;
  }
}

async function testSanitize() {
  const rawMessage = document.getElementById('raw-log').value;
  await postJson(
    '/api/v1/logs/sanitize-preview',
    { service: 'query-service', level: 'ERROR', raw_message: rawMessage },
    'sanitize-out'
  );
}

async function testRca() {
  const services = document
    .getElementById('anomalous-list')
    .value.split(',')
    .map((s) => s.trim())
    .filter(Boolean);
  await postJson('/api/v1/rca/localize-preview', { anomalous_services: services }, 'rca-out');
}

async function testParse() {
  const service = document.getElementById('parse-service').value.trim() || 'query-service';
  const rawMessage = document.getElementById('parse-log').value;
  await postJson(
    '/api/v1/logs/parse-preview',
    { service, level: 'INFO', raw_message: rawMessage },
    'parse-out'
  );
}

async function loadMemoryTemplates() {
  const outEl = document.getElementById('parse-out');
  outEl.textContent = 'Đang tải danh mục mẫu nhật ký...';
  try {
    const res = await fetch('/api/v1/logs/templates');
    const data = await res.json();
    if (!res.ok) {
      outEl.textContent = `Lỗi HTTP ${res.status}:\n` + JSON.stringify(data, null, 2);
      return;
    }
    outEl.textContent = JSON.stringify(data, null, 2);
  } catch (err) {
    outEl.textContent = `Lỗi kết nối tới máy chủ API: ${err.message}`;
  }
}

initTheme();

document.addEventListener('DOMContentLoaded', () => {
  initTheme();
  initSidebar();

  document.getElementById('btn-theme-toggle').addEventListener('click', toggleTheme);
  document.getElementById('btn-sidebar-toggle').addEventListener('click', toggleSidebar);

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && state.drawerOpen) {
      closeIncidentDrawer();
      return;
    }
    if (event.key !== '[' || event.ctrlKey || event.metaKey || event.altKey) return;
    const tag = event.target && event.target.tagName ? event.target.tagName.toUpperCase() : '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    toggleSidebar();
  });

  document.getElementById('btn-open-detail').addEventListener('click', () => {
    if (state.selectedIncidentId) {
      openIncidentDrawer();
    } else {
      setNotice('incident-notice', 'Chưa có ca sự cố nào được chọn.', 'warn');
    }
  });
  document.getElementById('btn-close-drawer').addEventListener('click', closeIncidentDrawer);
  document.getElementById('drawer-backdrop').addEventListener('click', closeIncidentDrawer);
  document.getElementById('btn-prev-incident').addEventListener('click', () => navigateIncident(-1));
  document.getElementById('btn-next-incident').addEventListener('click', () => navigateIncident(1));
  document.getElementById('btn-stop-advice').addEventListener('click', stopAdviceStream);

  for (const btn of document.querySelectorAll('.tab-btn')) {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  }
  for (const btn of document.querySelectorAll('.subtab-btn')) {
    btn.addEventListener('click', () => switchDetailTab(btn.dataset.subtab));
  }

  document.getElementById('btn-demo-scenario').addEventListener('click', ingestAndAnalyzeScenario);
  document.getElementById('btn-run-analysis').addEventListener('click', runAnalysisNow);
  document.getElementById('btn-refresh-incidents').addEventListener('click', loadIncidents);
  document.getElementById('filter-incident-status').addEventListener('change', loadIncidents);

  document
    .getElementById('btn-status-investigating')
    .addEventListener('click', () => updateSelectedIncidentStatus('INVESTIGATING'));
  document
    .getElementById('btn-status-resolved')
    .addEventListener('click', () => updateSelectedIncidentStatus('RESOLVED'));
  document
    .getElementById('btn-status-reopen')
    .addEventListener('click', () => updateSelectedIncidentStatus('OPEN'));
  document
    .getElementById('btn-generate-advice')
    .addEventListener('click', () => requestIncidentAdvice(false));
  document
    .getElementById('btn-refresh-advice')
    .addEventListener('click', () => requestIncidentAdvice(true));

  document.getElementById('btn-refresh-logs').addEventListener('click', loadStoredLogs);
  document.getElementById('filter-service').addEventListener('change', loadStoredLogs);
  document.getElementById('filter-level').addEventListener('change', loadStoredLogs);
  document.getElementById('filter-trace').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      loadStoredLogs();
    }
  });
  document.getElementById('btn-ingest-sample').addEventListener('click', ingestSampleIncidentBatch);
  document.getElementById('btn-refresh-templates').addEventListener('click', loadStoredTemplates);

  document.getElementById('btn-sanitize').addEventListener('click', testSanitize);
  document.getElementById('btn-rca').addEventListener('click', testRca);
  document.getElementById('btn-parse').addEventListener('click', testParse);
  document.getElementById('btn-templates').addEventListener('click', loadMemoryTemplates);

  checkHealth();
  checkStorageHealth();
  checkAdvisorStatus();
  loadTopology();
  loadIncidents();
  loadStoredLogs();
  loadStoredTemplates();
});

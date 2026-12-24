'use strict';

function getSvgNs() {
  const svg = document.getElementById('topology-svg');
  return svg ? svg.namespaceURI : null;
}

const state = {
  topology: { nodes: [], edges: [] },
  incidents: [],
  selectedIncidentId: null,
  selectedDetail: null,
  activeTab: 'tab-incidents',
  advicePollTimer: null,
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

function setBadge(target, mode, text) {
  target.classList.remove('warn', 'error');
  if (mode === 'warn' || mode === 'error') {
    target.classList.add(mode);
  }
  target.textContent = text;
}

function setNotice(id, message, kind = '') {
  const box = document.getElementById(id);
  if (!box) return;
  box.classList.remove('error', 'ok');
  if (kind === 'error' || kind === 'ok') {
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
      data.offline_mode
        ? `API: 100% Offline (${count} dịch vụ)`
        : `API: Trực tuyến (${count} dịch vụ)`
    );
    syncServiceOptions(data.registered_services || []);
  } catch (err) {
    setBadge(badge, 'error', `API: Mất kết nối (${err.message})`);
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
      data.database_connected ? 'PostgreSQL: Sẵn sàng' : 'PostgreSQL: Chưa kết nối'
    );
    setBadge(
      redisBadge,
      data.redis_connected ? 'ok' : 'warn',
      data.redis_connected ? 'Redis: Sẵn sàng' : 'Redis: Chưa kết nối'
    );
  } catch (err) {
    setBadge(dbBadge, 'error', 'PostgreSQL: Lỗi kiểm tra');
    setBadge(redisBadge, 'error', 'Redis: Lỗi kiểm tra');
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
        `AI Advisor: Local GGUF (${data.knowledge_documents} tài liệu)`
      );
    } else {
      setBadge(
        badge,
        'warn',
        `AI Advisor: RAG Fallback (${data.knowledge_documents} tài liệu)`
      );
    }
  } catch (err) {
    setBadge(badge, 'error', 'AI Advisor: Lỗi kiểm tra');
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

function computeNodePositions(nodes) {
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
  const width = 680;
  const rows = [
    { items: tierGroups.edge, y: 58 },
    { items: tierGroups.middle, y: 170 },
    { items: tierGroups.infra, y: 282 },
  ];

  for (const row of rows) {
    const count = row.items.length;
    if (count === 0) continue;
    const step = width / (count + 1);
    row.items.forEach((node, idx) => {
      positions[node.name] = {
        x: Math.round(step * (idx + 1)),
        y: row.y,
        node,
      };
    });
  }
  return positions;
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
  markerNormal.appendChild(svgEl('path', { d: 'M 0 1 L 10 5 L 0 9 z', fill: '#475569' }));

  const markerAlert = svgEl('marker', {
    id: 'arrow-alert',
    viewBox: '0 0 10 10',
    refX: '9',
    refY: '5',
    markerWidth: '7',
    markerHeight: '7',
    orient: 'auto-start-reverse',
  });
  markerAlert.appendChild(svgEl('path', { d: 'M 0 1 L 10 5 L 0 9 z', fill: '#fb923c' }));

  defs.appendChild(markerNormal);
  defs.appendChild(markerAlert);
  svg.appendChild(defs);

  const nodes = topology.nodes || [];
  const edges = topology.edges || [];
  if (!nodes.length) {
    svg.appendChild(
      svgEl('text', { x: 340, y: 170, 'text-anchor': 'middle', fill: '#94a3b8' }, 'Chưa có dữ liệu sơ đồ')
    );
    return;
  }

  const pos = computeNodePositions(nodes);
  const rootSvc = incident ? incident.root_cause_service : null;
  const impactedSet = new Set(incident ? incident.impacted_services || [] : []);
  const blastSet = new Set(incident ? incident.blast_radius || [] : []);
  const activeSet = new Set(impactedSet);
  if (rootSvc) activeSet.add(rootSvc);

  const boxW = 148;
  const boxH = 52;

  for (const edge of edges) {
    const from = pos[edge.caller];
    const to = pos[edge.callee];
    if (!from || !to) continue;

    const x1 = from.x;
    const y1 = from.y + boxH / 2;
    const x2 = to.x;
    const y2 = to.y - boxH / 2;
    const isHot = activeSet.has(edge.caller) && activeSet.has(edge.callee);

    svg.appendChild(
      svgEl('line', {
        x1,
        y1,
        x2,
        y2,
        className: isHot ? 'topo-edge-active' : 'topo-edge',
        'marker-end': isHot ? 'url(#arrow-alert)' : 'url(#arrow-normal)',
      })
    );

    const midX = Math.round((x1 + x2) / 2) + 6;
    const midY = Math.round((y1 + y2) / 2);
    svg.appendChild(
      svgEl('text', { x: midX, y: midY, className: 'topo-edge-label' }, edge.dependency_type)
    );
  }

  for (const node of nodes) {
    const p = pos[node.name];
    if (!p) continue;

    let cls = 'topo-node topo-node-healthy';
    let roleLabel = `${node.tier} • BÌNH THƯỜNG`;
    if (rootSvc && node.name === rootSvc) {
      cls = 'topo-node topo-node-root';
      roleLabel = 'LỖI GỐC (ROOT CAUSE)';
    } else if (impactedSet.has(node.name)) {
      cls = 'topo-node topo-node-impacted';
      roleLabel = 'BỊ ẢNH HƯỞNG';
    } else if (blastSet.has(node.name)) {
      cls = 'topo-node topo-node-blast';
      roleLabel = 'NGUY CƠ LAN TRUYỀN';
    }

    const g = svgEl('g', { className: cls });
    g.appendChild(svgEl('title', {}, `${node.name}: ${node.description || node.tier}`));
    g.appendChild(
      svgEl('rect', {
        x: p.x - boxW / 2,
        y: p.y - boxH / 2,
        width: boxW,
        height: boxH,
        rx: 10,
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
        selectIncident(inc.incident_id);
      });
      tbody.appendChild(tr);
    }

    const targetId =
      state.selectedIncidentId &&
      state.incidents.some((item) => item.incident_id === state.selectedIncidentId)
        ? state.selectedIncidentId
        : state.incidents[0].incident_id;
    await selectIncident(targetId);
  } catch (err) {
    setNotice('incident-notice', `Lỗi kết nối khi tải danh sách sự cố: ${err.message}`, 'error');
    renderEmptyRow(tbody, 5, 'Không thể kết nối tới API sự cố.');
  }
}

function renderEmptyDetail() {
  const card = document.getElementById('incident-detail-card');
  if (!card) return;
  document.getElementById('detail-title').textContent = 'Chi tiết Ca Sự cố (Chưa chọn)';
  document.getElementById('detail-grid').replaceChildren();
  document.getElementById('anomaly-bars').replaceChildren(
    el('div', { className: 'hint' }, 'Chọn một ca sự cố hoặc bấm "Bơm Lô Sự cố & Phân tích ngay" để xem chi tiết.')
  );
  document.getElementById('sop-title').textContent = 'Quy trình Xử lý Chuẩn (SOP)';
  document.getElementById('sop-steps').replaceChildren();
  document.getElementById('sop-content').textContent = 'Chưa có quy trình SOP được liên kết.';
  clearAdvicePolling();
  renderEmptyAdvice(
    'Chọn một ca sự cố và bấm "Đề xuất hướng xử lý AI" để sinh phân tích kèm trích dẫn SOP nội bộ.'
  );
}

function clearAdvicePolling() {
  if (state.advicePollTimer !== null) {
    window.clearTimeout(state.advicePollTimer);
    state.advicePollTimer = null;
  }
}

function renderEmptyAdvice(message) {
  const pill = document.getElementById('advisor-mode-pill');
  const meta = document.getElementById('advisor-meta');
  const body = document.getElementById('advisor-body');
  if (!pill || !meta || !body) return;
  pill.className = 'pill mode-pending';
  pill.textContent = 'Chưa phân tích';
  meta.textContent = message;
  body.classList.add('hidden');
  document.getElementById('advisor-summary').textContent = '';
  document.getElementById('advisor-explanation').textContent = '';
  document.getElementById('advisor-steps').replaceChildren();
  document.getElementById('advisor-citations').replaceChildren();
}

function renderAdvice(advice) {
  if (!advice) {
    renderEmptyAdvice(
      'Chưa có kết quả tư vấn AI cho ca sự cố này. Bấm "Đề xuất hướng xử lý AI" để khởi chạy bất đồng bộ.'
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

  const latencyLabel = advice.latency_ms !== null && advice.latency_ms !== undefined ? `${advice.latency_ms}ms` : '-';
  const cacheLabel = advice.cached ? 'từ bộ đệm DB' : 'mới phân tích';
  const fallbackInfo = advice.fallback_reason ? ` | lý do fallback: ${advice.fallback_reason}` : '';
  meta.textContent = `Trạng thái: COMPLETED (${cacheLabel}) | Thời gian: ${latencyLabel}${fallbackInfo}`;

  document.getElementById('advisor-summary').textContent = advice.summary || '-';
  document.getElementById('advisor-explanation').textContent = advice.root_cause_explanation || '-';

  const stepsEl = document.getElementById('advisor-steps');
  stepsEl.replaceChildren();
  for (const step of advice.recommended_steps || []) {
    stepsEl.appendChild(el('li', {}, step));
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
          `[${cit.chunk_id}] ${cit.section_heading} (score=${cit.score})`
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
      setNotice('incident-notice', 'Tác vụ AI vẫn đang chạy nền, vui lòng bấm "Tải lại Sự cố" sau ít giây.', 'warn');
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

async function requestIncidentAdvice(forceRefresh = false) {
  if (!state.selectedIncidentId) {
    setNotice('incident-notice', 'Vui lòng chọn một ca sự cố trước khi chạy Trợ lý AI.', 'error');
    return;
  }
  const btnGen = document.getElementById('btn-generate-advice');
  const btnRef = document.getElementById('btn-refresh-advice');
  btnGen.disabled = true;
  btnRef.disabled = true;
  const targetId = state.selectedIncidentId;
  clearAdvicePolling();

  try {
    const res = await fetch(
      `/api/v1/incidents/${encodeURIComponent(targetId)}/advise`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force_refresh: Boolean(forceRefresh) }),
      }
    );
    const data = await res.json();
    if (!res.ok) {
      setNotice('incident-notice', data.detail || `Lỗi HTTP ${res.status}`, 'error');
      return;
    }
    renderAdvice(data);
    if (data.status === 'PENDING') {
      pollAdviceResult(targetId, 0);
    }
  } catch (err) {
    setNotice('incident-notice', `Lỗi khi gọi API tư vấn AI: ${err.message}`, 'error');
  } finally {
    btnGen.disabled = false;
    btnRef.disabled = false;
  }
}

async function selectIncident(incidentId) {
  state.selectedIncidentId = incidentId;
  for (const row of document.querySelectorAll('#incidents-tbody tr')) {
    const firstCell = row.firstChild ? row.firstChild.textContent : '';
    row.classList.toggle('selected', firstCell === incidentId);
  }

  try {
    const res = await fetch(`/api/v1/incidents/${encodeURIComponent(incidentId)}`);
    const detail = await res.json();
    if (!res.ok) {
      setNotice('incident-notice', detail.detail || `Lỗi HTTP ${res.status}`, 'error');
      return;
    }
    state.selectedDetail = detail;
    renderTopologySvg(state.topology, detail);
    renderIncidentDetail(detail);
  } catch (err) {
    setNotice('incident-notice', `Không thể tải chi tiết sự cố ${incidentId}: ${err.message}`, 'error');
  }
}

function renderIncidentDetail(detail) {
  document.getElementById('detail-title').textContent =
    `${detail.incident_id} — ${detail.title} (${detail.status})`;

  const grid = document.getElementById('detail-grid');
  grid.replaceChildren();

  const pairs = [
    ['Dịch vụ gây lỗi gốc', detail.root_cause_service || '-'],
    ['Nhóm lỗi & Mức độ', `${detail.error_category || '-'} (${detail.severity})`],
    ['Quy trình khuyến nghị', detail.runbook_id || 'Chưa ánh xạ'],
    ['Dịch vụ bị ảnh hưởng', (detail.impacted_services || []).join(', ') || 'Không có'],
    ['Phạm vi tiềm tàng (Blast Radius)', (detail.blast_radius || []).join(', ') || 'Không có'],
    ['Nguyên nhân nghi ngờ', detail.suspected_cause || '-'],
  ];

  for (const [label, value] of pairs) {
    const box = el('div', { className: 'detail-box' });
    box.appendChild(el('div', { className: 'label' }, label));
    box.appendChild(el('div', { className: 'val' }, value));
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
      head.appendChild(el('span', {}, `Điểm bất thường: ${pct}% (${ev.anomaly_score})`));
      item.appendChild(head);

      const track = el('div', { className: 'score-bar-track' });
      const fill = el('div', { className: 'score-bar-fill' });
      fill.style.width = `${pct}%`;
      track.appendChild(fill);
      item.appendChild(track);

      const feats = ev.features || {};
      const metaText =
        `error_rate=${feats.error_rate ?? 0} | p95_latency=${feats.p95_latency_ms ?? 0}ms | ` +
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
    for (const step of detail.runbook.summary_steps || []) {
      sopSteps.appendChild(el('li', {}, step));
    }
    sopContent.textContent = detail.runbook.content;
  } else {
    sopTitle.textContent = 'Quy trình Xử lý Chuẩn (SOP)';
    sopContent.textContent = 'Chưa có quy trình SOP tương ứng.';
  }

  clearAdvicePolling();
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

document.addEventListener('DOMContentLoaded', () => {
  for (const btn of document.querySelectorAll('.tab-btn')) {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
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

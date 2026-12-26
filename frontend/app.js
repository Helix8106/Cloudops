/* ===== DATA LAYER (real API) ===== */

async function api(path, options) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let detail = 'Request failed';
    try {
      const body = await res.json();
      if (body && body.detail) {
        detail = typeof body.detail === 'string' ? body.detail : 'Invalid request';
      }
    } catch (e) {}
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }
  return res;
}

async function currentUser() {                                   // GET /api/v1/auth/me
  try {
    const res = await fetch('/api/v1/auth/me');
    if (!res.ok) return null;
    return await res.json();
  } catch (e) {
    return null;
  }
}

async function login(username, password) {                       // POST /api/v1/auth/login
  if (!username || !password) throw new Error('Enter your username and password.');
  const res = await fetch('/api/v1/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || 'Login failed');
  return body;
}

async function logout() {                                        // POST /api/v1/auth/logout
  try {
    await fetch('/api/v1/auth/logout', { method: 'POST' });
  } catch (e) {}
}

async function fetchServers() {                                  // GET /servers
  return (await api('/servers')).json();
}

async function fetchAlerts() {                                   // GET /alerts
  return (await api('/alerts')).json();
}

const historyCache = {};
async function fetchHistory(server, range) {                     // GET /history/{server}?range=
  const key = server + '|' + range;
  const cached = historyCache[key];
  const maxAge = range === '10m' ? 4000 : 30000;
  if (cached && Date.now() - cached.at < maxAge) return cached.points;
  const url = '/history/' + encodeURIComponent(server) + '?range=' + encodeURIComponent(range);
  const points = await (await api(url)).json();
  historyCache[key] = { points, at: Date.now() };
  return points;
}

const auditCache = {};
async function fetchAudit(server) {                              // GET /audit/{server}
  const cached = auditCache[server];
  if (cached && Date.now() - cached.at < 10000) return cached.data;
  const res = await fetch('/audit/' + encodeURIComponent(server));
  let data = null;
  if (res.status === 404) {
    data = null;                                                 // no audit received yet
  } else if (!res.ok) {
    throw Object.assign(new Error('Could not load audit'), { status: res.status });
  } else {
    data = await res.json();
  }
  auditCache[server] = { data, at: Date.now() };
  return data;
}

/* ===== UI ===== */
const $ = id => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);
const nowFloat = () => Date.now() / 1000;
const METRICS = [
  ['cpu', 'CPU', '%', '#23851a'],
  ['ram', 'RAM', '%', '#2563c9'],
  ['disk', 'Disk', '%', '#7a4bc2'],
  ['net_in', 'Network in', 'KB/s', '#b35c00'],
  ['net_out', 'Network out', 'KB/s', '#b0305c'],
];
function decodeHash() {
  try { return decodeURIComponent(location.hash.slice(1)) || null; } catch (e) { return null; }
}

let selected = decodeHash(), enterTimer, pollTimer;
let tab = 'monitor', auditShown = '', shown = '', alertsShownKey = '', lastOnlineSig = '';
let turn = 0;
let serversState = {};
let alertsState = { active: [], recent: [] };
let alertsUpdatedAt = 0;
let auditState = { server: null, data: null, error: '' };
let eventSource = null, eventsConnectedOnce = false;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  e.className = cls || '';
  if (text != null) e.textContent = text;
  return e;
}
function ago(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return s < 60 ? s + 's' : s < 3600 ? Math.floor(s / 60) + 'm' : Math.floor(s / 3600) + 'h';
}

function makeServer(s) {
  return {
    ...s,
    online: !!s.online,
    lastAt: nowFloat() - Math.max(0, Number(s.seconds_ago) || 0),
    live: false,
  };
}
function isOnline(s) {
  return !!(s && s.online && (nowFloat() - s.lastAt) < 15);
}
function secondsAgo(s) {
  return Math.max(0, nowFloat() - s.lastAt);
}
function onlineSig() {
  return Object.keys(serversState).map(n => n + (isOnline(serversState[n]) ? '1' : '0')).join(',');
}

function meterColor(key, value, base) {
  if (key === 'net_in' || key === 'net_out') return base;
  if (value >= 90) return '#d64545';
  if (value >= 70) return '#d98a12';
  return base;
}

function chart(rows, key, unit, color, label) {
  if (!rows.length) return '<p class="muted">No history for this range yet.</p>';
  const max = unit === '%' ? 100 : Math.ceil(Math.max(1, ...rows.map(r => r[key])) * 1.2);
  const t0 = rows[0].saved_at, dt = rows.at(-1).saved_at - t0;
  const n = rows.length;
  const pos = rows.map((r, i) => {
    const x = n === 1 ? 265 : 40 + (dt > 0 ? (r.saved_at - t0) / dt : i / (n - 1)) * 450;
    return [+x.toFixed(1), +(130 - r[key] / max * 115).toFixed(1)];
  });
  const pts = pos.map(([x, y]) => `${x},${y}`).join(' ');
  const grid = [0, .5, 1].map(f => `<line x1="40" x2="490" y1="${130 - f * 115}" y2="${130 - f * 115}" stroke="#e4e1d6"/><text x="0" y="${134 - f * 115}">${+(max * f).toFixed(1)}</text>`).join('');
  const fmt = t => new Date(t * 1000).toLocaleString([], $('range').value === '30d'
    ? { day: 'numeric', month: 'short' } : { hour: '2-digit', minute: '2-digit' });
  const series = n === 1
    ? `<circle cx="${pos[0][0]}" cy="${pos[0][1]}" r="3.5" fill="${color}"/>`
    : `<polygon points="40,130 ${pts} ${pos[n - 1][0]},130" fill="${color}" opacity=".12"/>
  <polyline pathLength="1" points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`;
  return `<svg viewBox="0 0 500 150" role="img" aria-label="${label} history">${grid}
  ${series}
  <text x="40" y="147">${fmt(t0)}</text><text x="490" y="147" text-anchor="end">${fmt(t0 + (dt > 0 ? dt : 0))}</text></svg>`;
}

/* ---- read-only audit rendering (all agent data is inserted as text) ---- */
function asObj(v) {
  return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
}
function asList(v) {
  return Array.isArray(v) ? v : [];
}
function str(v, fallback) {
  if (v === null || v === undefined) return fallback === undefined ? '' : fallback;
  return typeof v === 'object' ? '' : String(v);
}
function pill(text, kind) {
  return el('span', 'pill ' + (kind || ''), text);
}
function chip(text, kind) {
  return el('span', 'chip ' + (kind || ''), text);
}
function auditBig(...parts) {
  const row = el('div', 'audit-big');
  row.append(...parts.filter(Boolean));
  return row;
}
function sub(text) {
  return el('p', 'audit-sub', text);
}
function uptimeText(seconds) {
  let s = Math.max(0, Math.floor(Number(seconds) || 0));
  const d = Math.floor(s / 86400); s -= d * 86400;
  const h = Math.floor(s / 3600); s -= h * 3600;
  const m = Math.floor(s / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}
function chipList(items, kind) {
  const wrap = el('div', 'audit-scroll');
  wrap.append(...items.map(x => chip(x, kind)));
  return wrap;
}
function auditCard(title, nodes, span) {
  const card = el('article', 'card audit-card' + (span ? ' span-2' : ''));
  card.append(el('h2', '', title));
  for (const node of nodes) if (node) card.append(node);
  return card;
}
function dockerTable(containers) {
  const wrap = el('div', 'audit-table-wrap');
  const table = el('table', 'audit-table');
  const thead = el('thead'), headRow = el('tr');
  for (const title of ['Container', 'State', 'Status']) headRow.append(el('th', '', title));
  thead.append(headRow);
  const tbody = el('tbody');
  for (const raw of containers) {
    const c = asObj(raw);
    if (!Object.keys(c).length) continue;
    const row = el('tr');
    const nameCell = el('td');
    nameCell.append(el('strong', '', str(c.name, '?')), el('small', 'audit-image', str(c.image, '')));
    const state = str(c.state, 'unknown').toLowerCase();
    const kind = state === 'running' ? 'ok' : ['exited', 'dead', 'removing'].includes(state) ? 'bad' : 'warn';
    const stateCell = el('td');
    stateCell.append(pill(state, kind));
    row.append(nameCell, stateCell, el('td', 'muted', str(c.status, '')));
    tbody.append(row);
  }
  table.append(thead, tbody);
  wrap.append(table);
  return wrap;
}

function renderAudit(server, audit, error) {
  const updated = $('audit-updated');
  const grid = $('audit-grid');
  const key = server + '|' + (error ? 'err:' + error : audit ? String(audit.collected_at) : 'none');
  if (!error && audit) {
    const collected = Number(audit.collected_at) || 0;
    updated.textContent = collected
      ? `Updated ${ago(Math.max(0, now() - Math.round(collected)))} ago` : '';
  } else {
    updated.textContent = '';
  }
  if (key === auditShown) return;
  auditShown = key;

  if (error) {
    grid.replaceChildren(el('p', 'card audit-error', 'Could not load the audit. Retrying shortly.'));
    return;
  }
  if (!audit) {
    const card = el('div', 'card audit-empty-card');
    card.append(
      el('h2', '', 'No audit received yet'),
      sub('The agent collects read-only server checks every couple of minutes. Check that the agent is running and up to date.'),
    );
    grid.replaceChildren(card);
    return;
  }

  const osSec = asObj(audit.os);
  const systemNodes = [];
  if (osSec.ok === false) {
    systemNodes.push(sub(str(osSec.note, 'System information unavailable.')));
  } else {
    systemNodes.push(el('div', 'audit-name', str(osSec.name, 'Unknown system')));
    const bits = [[str(osSec.system), str(osSec.release)].filter(Boolean).join(' '), str(osSec.arch)].filter(Boolean);
    if (bits.length) systemNodes.push(sub(bits.join(' · ')));
    systemNodes.push(sub(`Uptime: ${uptimeText(osSec.uptime)}`));
  }

  const up = asObj(audit.updates);
  const updateNodes = [];
  if (up.ok === false) {
    updateNodes.push(auditBig(pill('Unavailable', 'warn')));
    updateNodes.push(sub(str(up.note, 'Update check failed.')));
  } else {
    const count = Number(up.count) || 0;
    if (count === 0) {
      updateNodes.push(auditBig(pill('Up to date', 'ok')));
    } else {
      updateNodes.push(auditBig(
        el('span', 'num', String(count)),
        el('span', '', count === 1 ? 'update available' : 'updates available'),
      ));
    }
    if (up.source) updateNodes.push(sub(`Checked with ${str(up.source)}`));
    const packages = asList(up.packages).map(x => str(x)).filter(Boolean);
    if (packages.length) updateNodes.push(chipList(packages, 'warn'));
    if (up.note) updateNodes.push(sub(str(up.note)));
  }

  const fw = asObj(audit.firewall);
  const fwNodes = [];
  const fwKnown = fw.ok !== false && (fw.active === true || fw.active === false);
  const fwActive = fw.active === true;
  const fwLabel = fwKnown ? (fwActive ? 'Active' : 'Inactive') : 'Unknown';
  const fwKind = !fwKnown ? 'warn' : fwActive ? 'ok' : 'bad';
  fwNodes.push(auditBig(pill(fwLabel, fwKind), fw.provider ? el('span', 'audit-provider', str(fw.provider)) : null));
  const fwDetail = str(fw.detail, '') || str(fw.note, '');
  if (fwDetail) fwNodes.push(sub(fwDetail));

  const sv = asObj(audit.services);
  const serviceNodes = [];
  if (sv.ok === false) {
    serviceNodes.push(auditBig(pill('Unavailable', 'warn')));
    if (sv.note) serviceNodes.push(sub(str(sv.note)));
  } else {
    const manager = str(sv.manager, '').toLowerCase();
    const isWin = manager === 'windows';
    const runCount = Number(sv.running_count) || 0;
    const failed = asList(sv.failed).map(x => str(x)).filter(Boolean);
    const failCount = Number(sv.failed_count) || failed.length;
    serviceNodes.push(auditBig(
      el('span', 'num', String(runCount)),
      el('span', '', 'running'),
      failCount > 0
        ? pill(isWin ? `${failCount} stopped (auto)` : `${failCount} failed`, isWin ? 'warn' : 'bad')
        : pill('No failures', 'ok'),
    ));
    if (failed.length) serviceNodes.push(chipList(failed, isWin ? 'warn' : 'bad'));
    const running = asList(sv.running).map(x => str(x)).filter(Boolean);
    if (running.length) {
      const details = el('details', 'audit-more');
      const shownCount = running.length < runCount ? `showing ${running.length} of ${runCount}` : `${running.length}`;
      details.append(el('summary', '', `View running services (${shownCount})`), chipList(running, ''));
      serviceNodes.push(details);
    }
    const notes = [
      manager ? `Manager: ${isWin ? 'Windows services' : str(sv.manager)}` : '',
      str(sv.note),
    ].filter(Boolean);
    if (notes.length) serviceNodes.push(sub(notes.join(' · ')));
  }

  const dk = asObj(audit.docker);
  const dockerNodes = [];
  if (dk.available === false) {
    dockerNodes.push(auditBig(pill('Not installed', 'warn')));
    dockerNodes.push(sub(str(dk.note, 'Docker was not found on this server.')));
  } else if (dk.ok === false) {
    dockerNodes.push(auditBig(pill('Unavailable', 'warn')));
    dockerNodes.push(sub(str(dk.note, 'Could not reach the Docker daemon.')));
  } else {
    const running = Number(dk.running) || 0;
    const stopped = Number(dk.stopped) || 0;
    dockerNodes.push(auditBig(
      el('span', 'num', String(running)),
      el('span', '', 'running'),
      stopped > 0 ? pill(`${stopped} stopped`, 'warn') : null,
    ));
    const containers = asList(dk.containers).map(asObj).filter(c => Object.keys(c).length);
    if (containers.length) dockerNodes.push(dockerTable(containers));
    else dockerNodes.push(sub('No containers found.'));
    if (dk.note) dockerNodes.push(sub(str(dk.note)));
  }

  const lg = asObj(audit.logs);
  const logNodes = [];
  const lines = asList(lg.lines).map(x => str(x)).filter(Boolean);
  if (lg.ok === false) {
    logNodes.push(auditBig(pill('Unavailable', 'warn')));
    logNodes.push(sub(str(lg.note, 'Could not read system logs.')));
  } else if (!lines.length) {
    const source = lg.source ? ` · ${str(lg.source)}` : '';
    logNodes.push(sub(`No recent errors reported${source}`));
  } else {
    const list = el('ul', 'log-list');
    for (const line of lines) list.append(el('li', '', line));
    logNodes.push(list);
    const bits = [lg.source ? `Source: ${str(lg.source)}` : '', str(lg.note)].filter(Boolean);
    if (bits.length) logNodes.push(sub(bits.join(' · ')));
  }

  grid.replaceChildren(
    auditCard('System', systemNodes),
    auditCard('OS updates', updateNodes),
    auditCard('Firewall', fwNodes),
    auditCard('Services', serviceNodes),
    auditCard('Docker', dockerNodes, true),
    auditCard('Recent errors', logNodes, true),
  );
}

function renderAuditLoading() {
  const key = 'loading|' + selected;
  if (key === auditShown) return;
  auditShown = key;
  $('audit-updated').textContent = '';
  const card = el('div', 'card audit-empty-card');
  card.append(el('h2', '', 'Loading audit...'), sub('Fetching the latest read-only checks for this server.'));
  $('audit-grid').replaceChildren(card);
}

function applyTab() {
  $('tab-monitor').setAttribute('aria-selected', String(tab === 'monitor'));
  $('tab-audit').setAttribute('aria-selected', String(tab === 'audit'));
  $('range-label').hidden = tab !== 'monitor';
  $('monitor-view').hidden = tab !== 'monitor';
  $('audit-view').hidden = tab !== 'audit';
}

/* ---- rendering from state ---- */
function renderServersNav() {
  const names = Object.keys(serversState);
  const list = $('server-list');
  const focused = document.activeElement?.closest('.server')?.dataset.name;
  const existing = [...list.children];
  const same = existing.length === names.length && existing.every((b, i) => b.dataset.name === names[i]);
  if (!same) {
    list.replaceChildren(...names.map(n => {
      const b = el('button', 'server');
      b.type = 'button';
      b.dataset.name = n;
      b.append(el('span', 'dot'), el('strong', ''), el('small', 'num'));
      b.onclick = () => {
        if (selected === n) return;
        selected = n;
        history.replaceState(null, '', '#' + encodeURIComponent(n));
        refresh();
      };
      return b;
    }));
  }
  names.forEach((n, i) => {
    const s = serversState[n], b = list.children[i];
    const online = isOnline(s);
    b.className = 'server' + (online ? ' on' : '');
    b.setAttribute('aria-current', String(n === selected));
    b.children[1].textContent = n;
    b.children[2].textContent = online
      ? `CPU ${Number(s.cpu).toFixed(1)}%  RAM ${Number(s.ram).toFixed(1)}%`
      : 'Offline';
  });
  if (focused) [...list.children].find(b => b.dataset.name === focused)?.focus();
}

function renderHeader() {
  if (!selected || !serversState[selected]) return;
  const s = serversState[selected];
  const online = isOnline(s);
  $('title').textContent = selected;
  $('badge').textContent = online ? 'ONLINE' : 'OFFLINE';
  $('badge').className = 'badge' + (online ? ' on' : ' off');
  $('last').textContent = `Last reading ${ago(secondsAgo(s))} ago`;
}

function updateAlertAges() {
  const t = now();
  document.querySelectorAll('.alert-age').forEach(span => {
    span.textContent = ago(Math.max(0, t - Number(span.dataset.started)));
  });
}

function renderAlerts() {
  const active = (alertsState && alertsState.active) || [];
  $('alerts').hidden = !active.length;
  const key = active.map(a => `${a.id}|${a.severity}|${a.message}`).join('||');
  if (key === alertsShownKey) {
    updateAlertAges();
    return;
  }
  alertsShownKey = key;
  $('alerts').replaceChildren(...active.map(a => {
    const div = el('div', 'alert ' + a.severity);
    const ageSpan = el('span', 'alert-age');
    ageSpan.dataset.started = String(a.started_at);
    div.append(
      document.createTextNode(`${a.severity === 'critical' ? 'Critical' : 'Warning'}: ${a.message}. Started `),
      ageSpan,
      document.createTextNode(' ago.'),
    );
    return div;
  }));
  updateAlertAges();
}

function renderStats(s, online) {
  const stats = $('stats');
  if (stats.children.length !== METRICS.length) {
    stats.replaceChildren(...METRICS.map(([k, label, unit]) => {
      const c = el('article', 'card');
      c.dataset.metric = k;
      c.append(el('h2', '', label), el('div', 'value num', ''));
      if (unit === '%') {
        const meter = el('div', 'meter'), fill = el('i');
        meter.append(fill);
        c.append(meter);
      } else {
        c.append(el('small', 'muted', unit));
      }
      return c;
    }));
  }
  METRICS.forEach(([k, label, unit, color], i) => {
    const card = stats.children[i];
    const value = Number(s[k]);
    const safe = Number.isFinite(value) ? value : 0;
    card.className = 'card' + (online ? '' : ' stale');
    card.querySelector('.value').textContent = safe.toFixed(1) + (unit === '%' ? '%' : '');
    if (unit === '%') {
      const fill = card.querySelector('.meter i');
      fill.style.width = Math.min(100, Math.max(0, safe)) + '%';
      fill.style.background = meterColor(k, safe, color);
    }
  });
}

function cachedRows() {
  if (!selected) return [];
  const cached = historyCache[selected + '|' + $('range').value];
  return cached ? cached.points : [];
}

function renderCharts(rows) {
  const charts = $('charts');
  if (charts.dataset.built !== '1') {
    charts.replaceChildren(...METRICS.map(([k, label, unit]) => {
      const c = el('article', 'card');
      c.append(el('h2', '', `${label} (${unit})`), el('div', 'chart-body'));
      return c;
    }));
    charts.dataset.built = '1';
  }
  METRICS.forEach(([k, label, unit, color], i) => {
    charts.children[i].querySelector('.chart-body').innerHTML = chart(rows, k, unit, color, label);
  });
}

function renderMonitor() {
  if (!selected || !serversState[selected]) return;
  const s = serversState[selected];
  const online = isOnline(s);
  $('offline').hidden = online;
  renderStats(s, online);
  renderCharts(cachedRows());
}

function renderAll() {
  const names = Object.keys(serversState);
  if (!serversState[selected]) selected = names[0] || null;
  if (selected) history.replaceState(null, '', '#' + encodeURIComponent(selected));
  else history.replaceState(null, '', location.pathname);
  $('problem').hidden = true;
  $('empty').hidden = !!selected;
  $('detail').style.display = selected ? 'grid' : 'none';
  applyTab();
  renderServersNav();
  lastOnlineSig = onlineSig();
  if (!selected) return;
  const view = selected + '|' + tab + '|' + $('range').value;
  if (view !== shown) {          // animate only when the server, tab or range changes
    shown = view; clearTimeout(enterTimer);
    $('detail').classList.remove('enter'); void $('detail').offsetWidth;
    $('detail').classList.add('enter');
    enterTimer = setTimeout(() => $('detail').classList.remove('enter'), 1100);
  }
  renderHeader();
  renderAlerts();
  if (tab === 'audit') {
    if (auditState.server === selected) renderAudit(selected, auditState.data, auditState.error);
    else renderAuditLoading();
    return;
  }
  renderMonitor();
}

/* ---- live updates over server-sent events ---- */
function setLive(state) {
  const node = $('live');
  if (state === 'off') {
    node.hidden = true;
    return;
  }
  node.hidden = false;
  node.classList.toggle('wait', state !== 'live');
  $('live-text').textContent = state === 'live' ? 'Live' : 'Connecting';
}

function appendLivePoint(name, savedAt, data) {
  if (tab !== 'monitor' || selected !== name || $('range').value !== '10m') return;
  const cache = historyCache[name + '|10m'];
  if (!cache) return;
  const t = Number(savedAt);
  if (!Number.isFinite(t)) return;
  const last = cache.points[cache.points.length - 1];
  if (!last || last.saved_at < t) {
    cache.points.push({
      server: name, saved_at: t, cpu: data.cpu, ram: data.ram, disk: data.disk,
      net_in: data.net_in, net_out: data.net_out,
    });
    const cutoff = t - 620;
    if (cache.points.length > 800) cache.points = cache.points.filter(p => p.saved_at >= cutoff);
    if (cache.points.length > 800) cache.points = cache.points.slice(-800);
  }
}

function handleLiveEvent(msg) {
  if (!msg || typeof msg !== 'object') return;
  if (msg.type === 'snapshot') {
    const next = {};
    for (const [name, s] of Object.entries(asObj(msg.servers))) next[name] = makeServer(s);
    serversState = next;
    alertsState = asObj(msg.alerts);
    alertsUpdatedAt = Date.now();
    renderAll();
    return;
  }
  if (msg.type === 'metrics' && msg.server) {
    const name = msg.server;
    const data = { ...asObj(msg.data), server: name };
    if (typeof data.cpu !== 'number') return;
    serversState[name] = { ...data, online: true, lastAt: nowFloat(), live: true };
    appendLivePoint(name, msg.saved_at, data);
    lastOnlineSig = onlineSig();
    renderServersNav();
    renderHeader();
    if (tab === 'monitor' && selected === name) renderMonitor();
    return;
  }
  if (msg.type === 'alerts') {
    alertsState = asObj(msg.data);
    alertsUpdatedAt = Date.now();
    renderAlerts();
  }
}

function stopEvents() {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
  setLive('off');
}

function startEvents() {
  stopEvents();
  if (!window.EventSource) return;
  setLive('wait');
  eventSource = new EventSource('/events');
  eventSource.onopen = () => {
    setLive('live');
    if (eventsConnectedOnce) refresh();   // resync after a reconnect
    eventsConnectedOnce = true;
  };
  eventSource.onmessage = event => {
    let msg;
    try { msg = JSON.parse(event.data); } catch (e) { return; }
    try { handleLiveEvent(msg); } catch (e) { console.error(e); }
  };
  eventSource.onerror = () => {
    if (eventSource) setLive('wait');
  };
}

function tick() {
  if ($('app').hidden || !selected || !serversState[selected]) return;
  updateAlertAges();
  renderHeader();
  const sig = onlineSig();
  if (sig !== lastOnlineSig) {
    lastOnlineSig = sig;
    renderServersNav();
    if (tab === 'monitor') renderMonitor();
  }
  if (tab === 'audit' && auditState.server === selected && !auditState.error) {
    renderAudit(selected, auditState.data, auditState.error);
  }
}

async function refresh() {
  const mine = ++turn;            // ignore replies that arrive after a newer request
  const reqAt = nowFloat();
  const alertsAtReq = alertsUpdatedAt;
  try {
    const [servers, alerts] = await Promise.all([fetchServers(), fetchAlerts()]);
    const next = {};
    for (const [name, s] of Object.entries(servers)) {
      const prev = serversState[name];
      next[name] = (prev && prev.live && prev.lastAt >= reqAt) ? prev : makeServer(s);
    }
    serversState = next;
    if (alertsUpdatedAt <= alertsAtReq) alertsState = alerts;
    let auditData = null;
    let auditError = '';
    if (selected && tab === 'monitor') {
      try {
        await fetchHistory(selected, $('range').value);
      } catch (e) {
        if (e.status === 401) throw e;
      }
    } else if (selected && tab === 'audit') {
      try {
        auditData = await fetchAudit(selected);
      } catch (e) {
        if (e.status === 401) throw e;
        auditError = e.message || 'Request failed';
      }
    }
    if (mine !== turn) return;
    if (tab === 'audit' && selected) {
      auditState = { server: selected, data: auditData, error: auditError };
    }
    renderAll();
  } catch (e) {
    if (e.status === 401) return showLogin();
    $('problem').textContent = 'Could not load data. Check that the hub is running. Retrying shortly.';
    $('problem').hidden = false;
  }
}

function showLogin() {
  clearInterval(pollTimer);
  turn++;
  shown = '';
  stopEvents();
  $('app').hidden = true;
  $('login').hidden = false;
}

function showApp(user) {
  $('login').hidden = true;
  $('app').hidden = false;
  $('who').textContent = user.username;
  clearInterval(pollTimer);
  refresh();
  startEvents();
  pollTimer = setInterval(refresh, window.EventSource ? 30000 : 5000);
}

$('login-form').onsubmit = async e => {
  e.preventDefault();
  $('login-error').textContent = '';
  try {
    showApp(await login($('username').value.trim(), $('password').value));
    $('password').value = '';
  } catch (err) {
    $('login-error').textContent = err.message;
  }
};

$('logout').onclick = async () => {
  await logout();
  for (const key in historyCache) delete historyCache[key];
  for (const key in auditCache) delete auditCache[key];
  serversState = {};
  alertsState = { active: [], recent: [] };
  alertsShownKey = '';
  auditState = { server: null, data: null, error: '' };
  auditShown = '';
  selected = null;
  tab = 'monitor';
  history.replaceState(null, '', location.pathname);
  showLogin();
};

$('range').onchange = refresh;
$('tab-monitor').onclick = () => {
  if (tab === 'monitor') return;
  tab = 'monitor';
  applyTab();
  renderAll();
  refresh();
};
$('tab-audit').onclick = () => {
  if (tab === 'audit') return;
  tab = 'audit';
  applyTab();
  renderAll();
  refresh();
};
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !$('app').hidden) refresh();
});

setInterval(tick, 1000);
currentUser().then(u => u ? showApp(u) : showLogin()).catch(showLogin);

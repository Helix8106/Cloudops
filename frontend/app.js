function graph(points, key, color, max) {
  if (!points.length) return '<p class="muted">No readings in this range</p>';
  const step = 300 / Math.max(points.length - 1, 1);
  const line = points.map((p, i) => {
    const value = Math.min(100, Math.max(0, ((p[key] || 0) / max) * 100));
    return `${i * step},${100 - value}`;
  }).join(' ');
  return `<svg viewBox="0 0 300 100" preserveAspectRatio="none" style="width:100%;height:90px"><polyline points="${line}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
}

const RANGE_LABELS = {
  '10m': 'last 10 minutes',
  '24h': 'last 24 hours',
  '30d': 'last 30 days',
};

const loginBox = document.getElementById('login');
const appBox = document.getElementById('app');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');
const serverNav = document.getElementById('server-nav');
const rangeSelect = document.getElementById('range');
const alertsBox = document.getElementById('alerts');
const alertList = document.getElementById('alert-list');
const serverName = document.getElementById('server-name');
const serverStatus = document.getElementById('server-status');
const lastSeen = document.getElementById('last-seen');
const emptyBox = document.getElementById('empty');
const emptyTitle = document.getElementById('empty-title');
const emptyText = document.getElementById('empty-text');
const detailBox = document.getElementById('detail');
const statsBox = document.getElementById('stats');
const chartsBox = document.getElementById('charts');

function initialServerFromHash() {
  try {
    return decodeURIComponent(location.hash.slice(1)) || null;
  } catch (e) {
    return null;
  }
}

let currentUser = '';
let currentRange = rangeSelect.value;
let historyCache = {};
let selectedServer = initialServerFromHash();
let loading = false;
let reloadQueued = false;

function showLogin() {
  appBox.hidden = true;
  loginBox.hidden = false;
}

async function showDashboard(username) {
  currentUser = username;
  loginBox.hidden = true;
  appBox.hidden = false;
  document.getElementById('who').textContent = username;
  await load();
}

async function api(path) {
  const res = await fetch(path);
  if (res.status === 401) {
    showLogin();
    throw new Error('Not logged in');
  }
  if (!res.ok) throw new Error('Request failed');
  return res;
}

async function getHistory(server) {
  const key = server + '|' + currentRange;
  const cached = historyCache[key];
  const maxAge = currentRange === '10m' ? 4000 : 30000;
  if (cached && Date.now() - cached.at < maxAge) return cached.points;
  const res = await api('/history/' + encodeURIComponent(server) + '?range=' + currentRange);
  const points = await res.json();
  historyCache[key] = { points, at: Date.now() };
  return points;
}

function renderAlerts(data) {
  const active = data.active || [];
  if (!active.length) {
    alertsBox.hidden = true;
    alertList.replaceChildren();
    return;
  }
  const now = Date.now() / 1000;
  alertList.replaceChildren(...active.map((a) => {
    const li = document.createElement('li');
    li.className = 'alert ' + a.severity;
    const age = Math.max(0, Math.round(now - a.started_at));
    li.textContent = `${a.message} (${age}s ago)`;
    return li;
  }));
  alertsBox.hidden = false;
}

function renderSidebar(servers) {
  const names = Object.keys(servers).sort((a, b) => a.localeCompare(b));
  if (!names.includes(selectedServer)) selectedServer = names[0] || null;
  if (!names.length) {
    serverNav.replaceChildren();
    return;
  }
  const buttons = names.map((name) => {
    const s = servers[name];
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'server-item' + (name === selectedServer ? ' selected' : '');

    const line = document.createElement('span');
    line.className = 'server-line';
    const dot = document.createElement('span');
    dot.className = 'dot ' + (s.online ? 'online' : 'offline');
    const label = document.createElement('span');
    label.className = 'server-item-name';
    label.textContent = name;
    line.append(dot, label);

    const metrics = document.createElement('span');
    metrics.className = 'server-item-metrics';
    metrics.textContent = s.online
      ? `CPU ${s.cpu}% | RAM ${s.ram}%`
      : `offline | ${s.seconds_ago}s ago`;

    button.append(line, metrics);
    button.addEventListener('click', () => {
      selectedServer = name;
      history.replaceState(null, '', '#' + encodeURIComponent(name));
      load();
    });
    return button;
  });
  serverNav.replaceChildren(...buttons);
}

function statCard(label, value, pct) {
  const card = document.createElement('div');
  card.className = 'stat';
  const name = document.createElement('span');
  name.className = 'stat-label';
  name.textContent = label;
  const number = document.createElement('span');
  number.className = 'stat-value';
  number.textContent = value;
  card.append(name, number);
  if (typeof pct === 'number') {
    const meter = document.createElement('div');
    meter.className = 'meter' + (pct >= 85 ? ' danger' : pct >= 70 ? ' warn' : '');
    const fill = document.createElement('span');
    fill.style.width = `${Math.min(100, Math.max(0, pct))}%`;
    meter.append(fill);
    card.append(meter);
  }
  return card;
}

function chartCard(title, points, key, color, max) {
  const card = document.createElement('div');
  card.className = 'chart';
  const heading = document.createElement('p');
  const dot = document.createElement('span');
  dot.className = 'chart-dot';
  dot.style.background = color;
  heading.append(dot, document.createTextNode(title));
  const body = document.createElement('div');
  body.innerHTML = graph(points, key, color, max);
  card.append(heading, body);
  return card;
}

function renderDetail(servers, points) {
  const s = selectedServer ? servers[selectedServer] : null;
  if (!s) {
    detailBox.hidden = true;
    statsBox.replaceChildren();
    chartsBox.replaceChildren();
    emptyBox.hidden = false;
    emptyTitle.textContent = 'Waiting for data...';
    emptyText.textContent = 'Start an agent to see a server here.';
    serverName.textContent = 'CloudOps';
    serverStatus.hidden = true;
    lastSeen.textContent = '';
    return;
  }
  emptyBox.hidden = true;
  detailBox.hidden = false;
  serverName.textContent = s.server || selectedServer;
  serverStatus.hidden = false;
  serverStatus.textContent = s.online ? 'ONLINE' : 'OFFLINE';
  serverStatus.className = 'badge ' + (s.online ? 'online' : 'offline');
  lastSeen.textContent = `Last reading ${s.seconds_ago}s ago`;

  statsBox.replaceChildren(
    statCard('CPU', `${s.cpu}%`, s.cpu),
    statCard('RAM', `${s.ram}%`, s.ram),
    statCard('Disk', `${s.disk}%`, s.disk),
    statCard('Network in', `${s.net_in} KB/s`),
    statCard('Network out', `${s.net_out} KB/s`),
  );

  const rangeLabel = RANGE_LABELS[currentRange] || currentRange;
  const netMax = Math.max(1, points.reduce(
    (m, p) => Math.max(m, p.net_in || 0, p.net_out || 0), 0));
  chartsBox.replaceChildren(
    chartCard(`CPU - ${rangeLabel}`, points, 'cpu', '#35b729', 100),
    chartCard(`RAM - ${rangeLabel}`, points, 'ram', '#d98a12', 100),
    chartCard(`Disk - ${rangeLabel}`, points, 'disk', '#e05d3f', 100),
    chartCard(`Network in - ${rangeLabel}`, points, 'net_in', '#3b82f6', netMax),
    chartCard(`Network out - ${rangeLabel}`, points, 'net_out', '#8b5cf6', netMax),
  );
}

async function load() {
  if (loading) {
    reloadQueued = true;
    return;
  }
  loading = true;
  try {
    const [serversRes, alertsRes] = await Promise.all([api('/servers'), api('/alerts')]);
    const servers = await serversRes.json();
    renderAlerts(await alertsRes.json());
    renderSidebar(servers);

    let points = [];
    const requestedServer = selectedServer;
    if (requestedServer) {
      try {
        points = await getHistory(requestedServer);
      } catch (e) {
        if (e.message === 'Not logged in') throw e;
        points = [];
      }
    }
    if (requestedServer !== selectedServer) {
      reloadQueued = true;
      return;
    }
    renderDetail(servers, points);
  } catch (e) {
    if (e.message !== 'Not logged in') {
      detailBox.hidden = true;
      emptyBox.hidden = false;
      emptyTitle.textContent = 'Cannot reach the hub';
      emptyText.textContent = 'Check that the hub is running, then refresh.';
    }
  } finally {
    loading = false;
    if (reloadQueued) {
      reloadQueued = false;
      load();
    }
  }
}

rangeSelect.addEventListener('change', () => {
  currentRange = rangeSelect.value;
  historyCache = {};
  if (!appBox.hidden) load();
});

loginForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  loginError.textContent = '';
  try {
    const res = await fetch('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username: document.getElementById('username').value.trim(),
        password: document.getElementById('password').value,
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      loginError.textContent = body.detail || 'Login failed';
      return;
    }
    document.getElementById('password').value = '';
    await showDashboard(body.username);
  } catch (e) {
    loginError.textContent = 'Cannot reach the hub';
  }
});

document.getElementById('logout').addEventListener('click', async () => {
  await fetch('/api/v1/auth/logout', { method: 'POST' });
  currentUser = '';
  historyCache = {};
  selectedServer = null;
  history.replaceState(null, '', location.pathname);
  showLogin();
});

async function start() {
  try {
    const res = await fetch('/api/v1/auth/me');
    if (!res.ok) {
      showLogin();
      return;
    }
    const me = await res.json();
    await showDashboard(me.username);
  } catch (e) {
    showLogin();
  }
}

setInterval(() => { if (!appBox.hidden) load(); }, 5000);
start();

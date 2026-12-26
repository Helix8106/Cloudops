function graph(points, key, color, max) {
  if (!points.length) return '<p class="muted">No readings in this range</p>';
  const step = 300 / Math.max(points.length - 1, 1);
  const line = points.map((p, i) => {
    const value = Math.min(100, Math.max(0, ((p[key] || 0) / max) * 100));
    return `${i * step},${100 - value}`;
  }).join(' ');
  return `<svg viewBox="0 0 300 100" preserveAspectRatio="none" style="width:100%;height:80px;background:#f4f4f4"><polyline points="${line}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
}

const RANGE_LABELS = {
  '10m': 'last 10 minutes',
  '24h': 'last 24 hours',
  '30d': 'last 30 days',
};

const loginBox = document.getElementById('login');
const dashBox = document.getElementById('dashboard');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');
const list = document.getElementById('list');
const rangeSelect = document.getElementById('range');

let currentRange = rangeSelect.value;
let historyCache = {};

function showLogin() {
  dashBox.hidden = true;
  loginBox.hidden = false;
}

async function showDashboard(username) {
  loginBox.hidden = true;
  dashBox.hidden = false;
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

function chartBox(title, key, color, max, points, rangeLabel) {
  return `<div class="chart"><p>${title}, ${rangeLabel}</p>${graph(points, key, color, max)}</div>`;
}

async function load() {
  try {
    const data = await (await api('/servers')).json();
    const cards = [];
    const rangeLabel = RANGE_LABELS[currentRange] || currentRange;
    for (const s of Object.values(data)) {
      const points = await getHistory(s.server);
      const card = document.createElement('div');
      const color = s.online ? 'green' : 'red';
      card.style.cssText = `border:2px solid ${color};border-radius:8px;padding:16px;margin-bottom:16px`;
      const text = document.createElement('pre');
      text.textContent = `${s.server}  [${s.online ? 'ONLINE' : 'OFFLINE'}]\nCPU:  ${s.cpu}%\nRAM:  ${s.ram}%\nDisk: ${s.disk}%\nIn:   ${s.net_in} KB/s\nOut:  ${s.net_out} KB/s\nLast seen: ${s.seconds_ago}s ago`;
      const netMax = Math.max(1, points.reduce(
        (m, p) => Math.max(m, p.net_in || 0, p.net_out || 0), 0));
      const charts = document.createElement('div');
      charts.className = 'charts';
      charts.innerHTML = [
        ['CPU', 'cpu', '#2563eb', 100],
        ['RAM', 'ram', '#9333ea', 100],
        ['Disk', 'disk', '#ea580c', 100],
        ['Network in', 'net_in', '#16a34a', netMax],
        ['Network out', 'net_out', '#dc2626', netMax],
      ].map(([title, key, stroke, max]) =>
        chartBox(title, key, stroke, max, points, rangeLabel)).join('');
      card.append(text, charts);
      cards.push(card);
    }
    if (cards.length) list.replaceChildren(...cards);
    else list.textContent = 'Waiting for data...';
  } catch (e) {
    if (e.message !== 'Not logged in') list.textContent = 'Cannot reach the hub';
  }
}

rangeSelect.addEventListener('change', () => {
  currentRange = rangeSelect.value;
  historyCache = {};
  if (!dashBox.hidden) load();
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
  historyCache = {};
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

setInterval(() => { if (!dashBox.hidden) load(); }, 5000);
start();

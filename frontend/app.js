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

/* ===== UI ===== */
const $ = id => document.getElementById(id);
const now = () => Math.floor(Date.now() / 1000);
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
let selected = decodeHash(), turn = 0, timer, shown = '', enterTimer;
const widths = {};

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

async function refresh() {
  const mine = ++turn;            // ignore replies that arrive after a newer request
  try {
    const [servers, alerts] = await Promise.all([fetchServers(), fetchAlerts()]);
    const names = Object.keys(servers);
    if (!servers[selected]) selected = names[0] || null;
    if (selected) history.replaceState(null, '', '#' + encodeURIComponent(selected));
    else history.replaceState(null, '', location.pathname);
    const rows = selected ? await fetchHistory(selected, $('range').value) : [];
    if (mine !== turn) return;
    $('problem').hidden = true;
    $('empty').hidden = !!selected;
    $('detail').style.display = selected ? 'grid' : 'none';
    const focused = document.activeElement?.closest('.server')?.dataset.name;
    $('server-list').replaceChildren(...names.map(n => {
      const s = servers[n], b = el('button', 'server' + (s.online ? ' on' : ''));
      b.type = 'button';
      b.setAttribute('aria-current', n === selected);
      b.append(el('span', 'dot'), el('strong', '', n), el('small', 'num', s.online ? `CPU ${s.cpu}%  RAM ${s.ram}%` : 'Offline'));
      b.dataset.name = n;
      b.onclick = () => {
        selected = n;
        history.replaceState(null, '', '#' + encodeURIComponent(n));
        refresh();
      };
      return b;
    }));
    [...$('server-list').children].find(b => b.dataset.name === focused)?.focus();
    if (!selected) return;
    const view = selected + $('range').value;
    if (view !== shown) {          // animate only when the server or range changes
      shown = view; clearTimeout(enterTimer);
      $('detail').classList.remove('enter'); void $('detail').offsetWidth;
      $('detail').classList.add('enter');
      enterTimer = setTimeout(() => $('detail').classList.remove('enter'), 1100);
    }
    const s = servers[selected];
    $('title').textContent = selected;
    $('badge').textContent = s.online ? 'ONLINE' : 'OFFLINE';
    $('badge').className = 'badge' + (s.online ? ' on' : ' off');
    $('last').textContent = `Last reading ${ago(s.seconds_ago)} ago`;
    $('offline').hidden = s.online;
    const activeAlerts = alerts.active || [];
    $('alerts').hidden = !activeAlerts.length;
    $('alerts').replaceChildren(...activeAlerts.map(a => el(
      'div', 'alert ' + a.severity,
      `${a.severity === 'critical' ? 'Critical' : 'Warning'}: ${a.message}. Started ${ago(Math.max(0, now() - a.started_at))} ago.`
    )));
    $('stats').replaceChildren(...METRICS.map(([k, label, unit, color]) => {
      const c = el('article', 'card' + (s.online ? '' : ' stale'));
      c.append(el('h2', '', label), el('div', 'value num', s[k].toFixed(1) + (unit === '%' ? '%' : '')));
      if (unit === '%') {
        const m = el('div', 'meter'), i = el('i');
        const colorNow = meterColor(k, s[k], color);
        i.style.cssText = `width:${Math.min(100, s[k])}%;background:${colorNow}`;
        m.append(i); c.append(m);
        const id = selected + k, old = widths[id], next = Math.min(100, s[k]); widths[id] = next;
        if (old != null && old !== next && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
          requestAnimationFrame(() => i.animate([{ width: old + '%' }, { width: next + '%' }], { duration: 600, easing: 'ease-out' }));
        }
      } else {
        c.append(el('small', 'muted', unit));
      }
      return c;
    }));
    $('charts').replaceChildren(...METRICS.map(([k, label, unit, color]) => {
      const c = el('article', 'card');
      c.innerHTML = `<h2>${label} (${unit})</h2>` + chart(rows, k, unit, color, label);
      return c;
    }));
  } catch (e) {
    if (e.status === 401) return showLogin();
    $('problem').textContent = 'Could not load data. Check that the hub is running. Retrying shortly.';
    $('problem').hidden = false;
  }
}

function showLogin() {
  clearInterval(timer);
  turn++;
  shown = '';
  $('app').hidden = true;
  $('login').hidden = false;
}
function showApp(user) {
  $('login').hidden = true;
  $('app').hidden = false;
  $('who').textContent = user.username;
  clearInterval(timer);
  refresh();
  timer = setInterval(refresh, 5000);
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
  selected = null;
  history.replaceState(null, '', location.pathname);
  showLogin();
};
$('range').onchange = refresh;
currentUser().then(u => u ? showApp(u) : showLogin()).catch(showLogin);

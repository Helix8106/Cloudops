function graph(points, key, color) {
  const step = 300 / Math.max(points.length - 1, 1);
  const line = points.map((p, i) => `${i * step},${100 - p[key]}`).join(' ');
  return `<svg viewBox="0 0 300 100" preserveAspectRatio="none" style="width:100%;height:80px;background:#f4f4f4"><polyline points="${line}" fill="none" stroke="${color}" stroke-width="2"/></svg>`;
}

const loginBox = document.getElementById('login');
const dashBox = document.getElementById('dashboard');
const loginForm = document.getElementById('login-form');
const loginError = document.getElementById('login-error');
const list = document.getElementById('list');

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
  return res;
}

async function load() {
  try {
    const data = await (await api('/servers')).json();
    const cards = [];
    for (const s of Object.values(data)) {
      const points = await (await api('/history/' + encodeURIComponent(s.server))).json();
      const card = document.createElement('div');
      const color = s.online ? 'green' : 'red';
      card.style.cssText = `border:2px solid ${color};border-radius:8px;padding:16px;margin-bottom:16px`;
      const text = document.createElement('pre');
      text.textContent = `${s.server}  [${s.online ? 'ONLINE' : 'OFFLINE'}]\nCPU:  ${s.cpu}%\nRAM:  ${s.ram}%\nDisk: ${s.disk}%\nIn:   ${s.net_in} KB/s\nOut:  ${s.net_out} KB/s\nLast seen: ${s.seconds_ago}s ago`;
      const charts = document.createElement('div');
      charts.innerHTML = '<p>CPU, last 10 minutes</p>' + graph(points, 'cpu', 'blue')
        + '<p>RAM, last 10 minutes</p>' + graph(points, 'ram', 'purple');
      card.append(text, charts);
      cards.push(card);
    }
    if (cards.length) list.replaceChildren(...cards);
    else list.textContent = 'Waiting for data...';
  } catch (e) {
    if (e.message !== 'Not logged in') list.textContent = 'Cannot reach the hub';
  }
}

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
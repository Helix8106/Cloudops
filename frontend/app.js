function graph(points, key, color) {
  const step = 300 / Math.max(points.length - 1, 1);
  const line = points.map((p, i) => `${i * step},${100 - p[key]}`).join(' ');
  return `<svg viewBox="0 0 300 100" preserveAspectRatio="none" style="width:100%;height:80px;background:#f4f4f4"><polyline points="${line}" fill="none" stroke="${color}" stroke-width="2"/></svg>`;
}

async function load() {
  const list = document.getElementById('list');
  try {
    const data = await (await fetch('/servers')).json();
    const cards = [];
    for (const s of Object.values(data)) {
      const points = await (await fetch('/history/' + encodeURIComponent(s.server))).json();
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
  } catch (e) {
    list.textContent = 'Cannot reach the hub';
  }
}
load();
setInterval(load, 5000);

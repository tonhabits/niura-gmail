"""Deterministic local panel HTML (self-contained, no external assets)."""
from __future__ import annotations

from . import __version__

PANEL_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Niura Gmail — Panel</title>
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<style>
  :root { --bg:#f4f4f5; --card:#ffffff; --line:#e4e4e7; --ink:#18181b; --muted:#71717a; --accent:#18181b; --ok:#16a34a; --warn:#d97706; --bad:#dc2626; }
  * { box-sizing: border-box; }
  body { margin:0; padding:20px; background:var(--bg); color:var(--ink); font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif; }
  .brand { display:flex; align-items:center; gap:10px; margin-bottom:4px; }
  .brand img { width:36px; height:36px; border-radius:9px; box-shadow:0 2px 8px rgba(49,46,129,.22); }
  h1 { font-size:20px; margin:0; }
  .sub { color:var(--muted); font-size:13px; margin-bottom:16px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:12px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:14px; padding:16px; }
  .card h2 { font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); margin:0 0 10px; }
  .big { font-size:26px; font-weight:700; }
  .row { display:flex; justify-content:space-between; font-size:13px; padding:3px 0; border-bottom:1px dashed #f0f0f2; }
  .row:last-child { border-bottom:0; }
  .pill { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:700; }
  .ok { background:#dcfce7; color:#166534; }
  .warn { background:#fef3c7; color:#92400e; }
  .bad { background:#fee2e2; color:#991b1b; }
  button { border:1px solid var(--line); background:var(--card); border-radius:10px; padding:8px 12px; font-weight:600; cursor:pointer; margin-right:6px; }
  button.primary { background:var(--accent); color:#fff; border-color:var(--accent); }
  input { border:1px solid var(--line); border-radius:8px; padding:6px 8px; font-size:13px; }
  pre { background:#fafafa; border:1px solid var(--line); border-radius:10px; padding:10px; overflow:auto; font-size:12px; max-height:180px; }
  .muted { color:var(--muted); font-size:12px; }
  table { width:100%; border-collapse:collapse; font-size:12px; }
  td, th { text-align:left; padding:4px 6px; border-bottom:1px solid #f0f0f2; }
  th { color:var(--muted); font-weight:600; }
</style>
</head>
<body>
  <div class="brand"><img src="/assets/icon-256.png" alt="Niura Gmail" width="36" height="36"><h1>Niura Gmail</h1></div>
  <div class="sub">Local control panel · v__VERSION__ · deterministic gateway</div>
  <div class="card" style="margin-bottom:12px;">
    <label class="muted" for="token">API token (only if NIURA_API_TOKEN is set): </label>
    <input id="token" type="password" placeholder="bearer token" onchange="saveToken()">
    <button class="primary" onclick="refresh()">Refresh</button>
    <button onclick="action('/v1/flush', {max_batches: 10})">Flush queue</button>
    <button onclick="action('/v1/replay', {statuses: ['failed','deferred']})">Replay failed/deferred</button>
    <button onclick="action('/v1/spool/cleanup', {})">Cleanup orphan spool</button>
    <button onclick="purgeSpool()">Purge spool (ZDR)</button>
    <label class="muted" for="autoRefresh">Auto-refresh:</label>
    <select id="autoRefresh" onchange="setAutoRefresh()">
      <option value="0">off</option>
      <option value="10" selected>10s</option>
      <option value="30">30s</option>
      <option value="60">60s</option>
    </select>
    <button onclick="exportJson('/v1/status','niura-status.json')">Export status</button>
    <button onclick="exportJson('/v1/uptime','niura-uptime.json')">Export uptime</button>
    <button onclick="exportJson('/v1/audit?limit=200','niura-audit.json')">Export audit</button>
    <span id="msg" class="muted"></span>
  </div>
  <div class="grid">
    <div class="card"><h2>Health &amp; transport</h2><div id="health">loading…</div></div>
    <div class="card"><h2>Quota</h2><div id="quota">loading…</div></div>
    <div class="card"><h2>Queue</h2><div id="queue">loading…</div></div>
    <div class="card"><h2>Alerts</h2><div id="alerts">loading…</div></div>
    <div class="card"><h2>Gmail labels (Niura/*)</h2><div id="labels">loading…</div></div>
    <div class="card"><h2>ZDR spool</h2><div id="spool">loading…</div></div>
    <div class="card"><h2>Quota history</h2><div id="quotaHistory">loading…</div></div>
    <div class="card"><h2>Recent audit (metadata only)</h2><div id="audit">loading…</div></div>
  </div>
  <div class="card" style="margin-top:12px;">
    <h2>Recent events (metadata only)</h2>
    <div style="margin-bottom:8px;">
      <label class="muted" for="evStatus">Status:</label>
      <select id="evStatus" onchange="refreshEvents()">
        <option value="">all</option>
        <option value="queued">queued</option>
        <option value="sent">sent</option>
        <option value="failed">failed</option>
        <option value="deferred">deferred</option>
      </select>
      <label class="muted" for="evKind">Kind:</label>
      <select id="evKind" onchange="refreshEvents()">
        <option value="">all</option>
        <option value="request">request</option>
        <option value="summary">summary</option>
        <option value="report">report</option>
      </select>
      <button onclick="refreshEvents()">Apply</button>
      <span id="evCount" class="muted"></span>
    </div>
    <div id="events">loading…</div>
  </div>
<script>
const $ = (id) => document.getElementById(id);
function token() { return localStorage.getItem('niura_token') || ''; }
function saveToken() { localStorage.setItem('niura_token', $('token').value.trim()); refresh(); }
function headers(extra) {
  const h = Object.assign({}, extra || {});
  const t = token();
  if (t) h['Authorization'] = 'Bearer ' + t;
  return h;
}
async function api(path, opts) {
  const res = await fetch(path, Object.assign({ headers: headers() }, opts || {}));
  const text = await res.text();
  let data; try { data = JSON.parse(text); } catch (e) { data = { raw: text }; }
  if (!res.ok) throw new Error((data && (data.error || data.message)) || ('http_' + res.status));
  return data;
}
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function row(k, v) { return '<div class="row"><span>' + esc(k) + '</span><b>' + esc(v) + '</b></div>'; }
function badge(ok, text) { return '<span class="pill ' + (ok ? 'ok' : 'warn') + '">' + esc(text) + '</span>'; }
async function refresh() {
  try {
    const st = await api('/v1/status');
    try { const inf = await api('/v1/info'); st.info = inf; } catch (e) {}
    $('health').innerHTML = row('version', st.version) + row('uptime (s)', st.uptime_s) + row('transport', st.transport) +
      row('transport ready', st.transport_ready ? 'yes' : 'no') + row('daemon', 'up') +
      row('last tick', st.worker.last_tick || '—') + row('oldest pending', st.oldest_pending_at || '—') +
      row('account profile', st.profile || 'default') + row('inbound poll', ((st.inbound || {}).last_poll || {}).source || '—') +
      row('inbound errors', ((st.inbound || {}).last_poll || {}).errors || 0) +
      row('provider errors', ((st.provider_errors || {}).rate_limit_403 || 0) + ' 403 / ' + ((st.provider_errors || {}).quota_exceeded || 0) + ' quota');
    const q = st.quota;
    $('quota').innerHTML = '<div class="big">' + esc(q.remaining) + ' / ' + esc(q.limit) + '</div>' +
      row('profile', (st.info && st.info.limits && st.info.limits.quota_profile) || '—') +
      row('used', q.used) + row('day', q.day) + row('reset', q.reset_at) + row('exhausted', q.exhausted ? 'yes' : 'no');
    const b = st.queue.by_status;
    $('queue').innerHTML = row('queued', b.queued) + row('deferred', b.deferred) + row('sent', b.sent) + row('failed', b.failed) +
      row('pending', st.queue.pending) + row('spool files', st.spool_files) + row('spool bytes', st.spool_bytes);
    const al = st.alerts || [];
    $('alerts').innerHTML = al.length ? al.map((a) => '<div class="row"><span>' + badge(a.severity === 'info', a.severity) + ' ' + esc(a.code) + '</span><span class="muted">' + esc(a.message) + '</span></div>').join('') : badge(true, 'no alerts');
    $('spool').innerHTML = row('files', st.spool_files) + row('bytes', st.spool_bytes) +
      row('max files', st.spool_limits.max_files) + row('max bytes', st.spool_limits.max_bytes);
    try {
      const lb = await api('/v1/labels');
      $('labels').innerHTML = lb.labels.map((l) => '<div class="row"><span>' + esc(l.name) + '</span>' + badge(l.present, l.present ? 'present' : 'missing') + '</div>').join('') +
        (lb.error ? '<div class="muted">note: ' + esc(lb.error) + '</div>' : '');
    } catch (e) { $('labels').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
    try {
      const qh = await api('/v1/quota/history?limit=7');
      $('quotaHistory').innerHTML = qh.days.length ? '<table><tr><th>day</th><th>used</th><th>remaining</th><th>exhausted</th></tr>' +
        qh.days.map((d) => '<tr><td>' + esc(d.day) + '</td><td>' + esc(d.used) + '</td><td>' + esc(d.remaining) + '</td><td>' + esc(d.exhausted ? 'yes' : 'no') + '</td></tr>').join('') + '</table>' : '<span class="muted">no quota usage yet</span>';
    } catch (e) { $('quotaHistory').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
    try {
      const au = await api('/v1/audit?limit=20');
      $('audit').innerHTML = au.entries.length ? '<table><tr><th>ts</th><th>action</th><th>event</th><th>status</th></tr>' +
        au.entries.slice().reverse().map((a) => '<tr><td>' + esc(a.ts || '') + '</td><td>' + esc(a.action || '') + '</td><td>' + esc(a.event_id || '') + '</td><td>' + esc(a.status || '') + '</td></tr>').join('') + '</table>' : '<span class="muted">no audit entries yet</span>';
    } catch (e) { $('audit').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
    await refreshEvents();
    $('msg').textContent = 'updated';
  } catch (e) { $('msg').textContent = 'error: ' + e.message; }
}
async function refreshEvents() {
  try {
    const params = new URLSearchParams({limit: '15'});
    if ($('evStatus').value) params.set('status', $('evStatus').value);
    if ($('evKind').value) params.set('kind', $('evKind').value);
    const ev = await api('/v1/events?' + params.toString());
    $('evCount').textContent = ev.count + ' shown';
    $('events').innerHTML = '<table><tr><th>id</th><th>kind</th><th>status</th><th>attempts</th><th>last_error</th><th>batch</th></tr>' +
      ev.events.map((e) => '<tr><td>' + esc(e.id) + '</td><td>' + esc(e.kind) + '</td><td>' + esc(e.status) + '</td><td>' + esc(e.attempts) + '</td><td>' + esc(e.last_error || '') + '</td><td>' + esc(e.batch_id || '') + '</td></tr>').join('') + '</table>';
  } catch (e) { $('events').innerHTML = '<span class="muted">' + esc(e.message) + '</span>'; }
}
async function action(path, body) {
  try {
    const res = await api(path, { method: 'POST', headers: headers({'Content-Type': 'application/json'}), body: JSON.stringify(body || {}) });
    $('msg').textContent = JSON.stringify(res).slice(0, 180);
    refresh();
  } catch (e) { $('msg').textContent = 'error: ' + e.message; }
}
function purgeSpool() {
  if (!confirm('Shred all pending spool payloads and mark queued events failed?')) return;
  action('/v1/spool/purge', {});
}
let refreshTimer = null;
function setAutoRefresh() {
  const v = parseInt($('autoRefresh').value, 10) || 0;
  localStorage.setItem('niura_auto_refresh', String(v));
  if (refreshTimer) clearInterval(refreshTimer);
  refreshTimer = v > 0 ? setInterval(refresh, v * 1000) : null;
}
async function exportJson(path, name) {
  try {
    const data = await api(path);
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    $('msg').textContent = 'exported ' + name;
  } catch (e) { $('msg').textContent = 'error: ' + e.message; }
}
const savedAuto = localStorage.getItem('niura_auto_refresh');
if (savedAuto !== null) $('autoRefresh').value = savedAuto;
$('token').value = token();
refresh();
setAutoRefresh();
</script>
</body>
</html>
""".replace("__VERSION__", __version__)


def panel_html() -> str:
    return PANEL_HTML

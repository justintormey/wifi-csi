/**
 * Calibration walk, run from a phone on the hub's own page.
 *
 * Tap a spot on the map, press Record, stand still: the hub records 10 s from
 * every receiver and keeps it as that spot's fingerprint. An empty-floor
 * recording tells the tracker what "nobody here" looks like.
 */

import { CONFIG } from './config.js';

const $ = (s) => document.querySelector(s);
const SPOT_DELAY_S = 5;
const EMPTY_DELAY_S = 30;
const SVG_NS = 'http://www.w3.org/2000/svg';

const ui = {
  floor: 1,
  svg: null,
  layer: null,
  picked: null,       // {x, y} in meters
  selected: null,     // spot id
  summary: null,
  sensors: [],
  lastState: null,
  doneUntil: 0,
  timer: null,
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

async function api(path, opts = {}) {
  const r = await fetch(path, { cache: 'no-store', headers: { 'Content-Type': 'application/json' }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail || `HTTP ${r.status}`);
  return body;
}

// ── Map ──────────────────────────────────────────────────────

async function loadMap() {
  const floor = CONFIG.floors.find(f => f.id === ui.floor);
  const map = $('#map');
  map.style.setProperty('--aspect', floor.width / floor.height);
  try {
    const text = await (await fetch(floor.svgPath, { cache: 'no-store' })).text();
    const doc = new DOMParser().parseFromString(text, 'image/svg+xml');
    doc.querySelectorAll('script').forEach(n => n.remove());
    map.innerHTML = '';
    map.appendChild(document.importNode(doc.documentElement, true));
  } catch {
    map.innerHTML = `<svg viewBox="0 0 ${floor.width * 100} ${floor.height * 100}"></svg>`;
  }
  ui.svg = map.querySelector('svg');
  ui.svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  ui.layer = document.createElementNS(SVG_NS, 'g');
  ui.svg.appendChild(ui.layer);
  ui.svg.addEventListener('click', onMapTap);
  // Start the scroll near the middle on narrow screens
  const wrap = $('#map-wrap');
  wrap.scrollLeft = (wrap.scrollWidth - wrap.clientWidth) / 2;
  drawLayer();
}

function toMeters(evt) {
  const pt = ui.svg.createSVGPoint();
  pt.x = evt.clientX;
  pt.y = evt.clientY;
  const p = pt.matrixTransform(ui.svg.getScreenCTM().inverse());
  return { x: p.x / 100, y: p.y / 100 };
}

function onMapTap(evt) {
  if (busy()) return;
  const hit = evt.target.closest('[data-spot]');
  if (hit) {
    ui.selected = hit.dataset.spot;
    ui.picked = null;
  } else {
    const floor = CONFIG.floors.find(f => f.id === ui.floor);
    const m = toMeters(evt);
    if (m.x < 0 || m.y < 0 || m.x > floor.width || m.y > floor.height) return;
    ui.picked = { x: +m.x.toFixed(2), y: +m.y.toFixed(2) };
    ui.selected = null;
  }
  render();
}

function circle(x, y, r, attrs) {
  const c = document.createElementNS(SVG_NS, 'circle');
  c.setAttribute('cx', x * 100);
  c.setAttribute('cy', y * 100);
  c.setAttribute('r', r);
  for (const [k, v] of Object.entries(attrs)) c.setAttribute(k, v);
  return c;
}

function drawLayer() {
  if (!ui.layer) return;
  ui.layer.innerHTML = '';
  for (const s of ui.sensors.filter(s => s.floor === ui.floor && s.x != null)) {
    ui.layer.appendChild(circle(s.x, s.y, 12, {
      fill: 'none', stroke: s.role === 'tx' ? '#ffaa00' : '#00ffff', 'stroke-width': 4, opacity: 0.8,
    }));
  }
  for (const spot of ui.summary?.spots || []) {
    const sel = spot.id === ui.selected;
    const c = circle(spot.x, spot.y, sel ? 26 : 20, {
      fill: sel ? '#ff3366' : '#00ff88', 'fill-opacity': 0.8, stroke: '#0a0a1a', 'stroke-width': 4,
    });
    c.dataset.spot = spot.id;
    c.style.cursor = 'pointer';
    ui.layer.appendChild(c);
  }
  const rec = activeRecording();
  const target = rec && rec.kind === 'spot' ? rec : ui.picked;
  if (target) {
    ui.layer.appendChild(circle(target.x, target.y, 34, {
      fill: 'none', stroke: '#00ffff', 'stroke-width': 6, 'stroke-dasharray': '10 8',
    }));
    ui.layer.appendChild(circle(target.x, target.y, 8, { fill: '#00ffff' }));
  }
}

// ── State ────────────────────────────────────────────────────

function activeRecording() {
  const r = ui.summary?.recording;
  return r && (r.state === 'waiting' || r.state === 'recording') ? r : null;
}

const busy = () => !!activeRecording();

function roomOf(x, y) {
  const floor = CONFIG.floors.find(f => f.id === ui.floor);
  for (const [key, r] of Object.entries(floor.rooms)) {
    if (x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h) return key;
  }
  return null;
}

function render() {
  const sum = ui.summary;
  drawLayer();
  if (!sum) return;
  const rec = sum.recording;
  const active = activeRecording();

  // Status card
  const card = $('#status-card');
  card.hidden = !rec || rec.state === 'cancelled' || (rec.state === 'done' && Date.now() > ui.doneUntil);
  card.className = 'card ' + (rec?.state || '');
  if (rec) {
    const what = rec.kind === 'empty' ? 'Empty floor' : 'Spot';
    if (rec.state === 'waiting') {
      $('#status-big').textContent = Math.ceil(rec.starts_in_s);
      $('#status-small').textContent = rec.kind === 'empty'
        ? 'Leave the floor now. Recording starts at 0.'
        : 'Get to the dashed circle and stand still.';
    } else if (rec.state === 'recording') {
      $('#status-big').textContent = Math.ceil(rec.ends_in_s);
      $('#status-small').textContent = rec.kind === 'empty'
        ? 'Recording the empty floor. Stay away.'
        : 'Recording. Stand still.';
    } else if (rec.state === 'done') {
      $('#status-big').textContent = '✓';
      $('#status-small').textContent = `${what} saved.`;
    } else if (rec.state === 'failed') {
      $('#status-big').textContent = 'Not saved';
      $('#status-small').textContent = rec.message;
    }
  }
  $('#cancel-btn').hidden = !active;
  if (ui.lastState && ui.lastState !== rec?.state && (rec?.state === 'done' || rec?.state === 'failed')) {
    signal(rec.state === 'done');
    if (rec.state === 'done') {
      ui.picked = null;
      ui.doneUntil = Date.now() + 4000;
    }
  }
  ui.lastState = rec?.state || null;

  // Spots
  $('#record-spot').disabled = !ui.picked || !!active;
  $('#delete-spot').hidden = !ui.selected || !!active;
  $('#map-hint').textContent = ui.selected
    ? 'Spot selected. Delete it below, or tap the map to pick a new one.'
    : ui.picked ? `Picked ${ui.picked.x} m, ${ui.picked.y} m. Press Record spot.` : 'Tap the map where you will stand.';

  const floor = CONFIG.floors.find(f => f.id === ui.floor);
  const counts = Object.fromEntries(Object.keys(floor.rooms).map(k => [k, 0]));
  for (const s of sum.spots) {
    const k = roomOf(s.x, s.y);
    if (k) counts[k]++;
  }
  $('#coverage').innerHTML = `<div class="cov">${Object.entries(counts).map(([k, n]) => {
    const cls = n >= 3 ? 'ok' : n > 0 ? 'some' : 'none';
    return `<span>${esc(floor.rooms[k].label || k)}</span><span class="n ${cls}">${n}/3</span>`;
  }).join('')}</div>`;

  // Empty floor
  $('#record-empty').disabled = !!active;
  $('#empty-state').textContent = sum.empty
    ? `Recorded ${new Date(sum.empty.created * 1000).toLocaleString()}`
    : 'Not recorded yet';

  // Result
  const ready = $('#ready');
  if (!sum.ready) {
    const need = [];
    if (sum.spots.length < sum.min_spots) need.push(`${sum.min_spots - sum.spots.length} more spot(s)`);
    if (!sum.empty) need.push('the empty-floor recording');
    ready.className = '';
    ready.textContent = `Tracking is off. Still needed: ${need.join(' and ')}.`;
  } else if (sum.presence_reliable === false) {
    ready.className = 'warn';
    ready.textContent = 'Tracking is on, but standing in a spot barely changes the readings compared with the empty floor, so "someone here" may be wrong. Re-record the empty floor, or move a receiver.';
  } else {
    ready.className = 'on';
    ready.textContent = `Tracking is on with ${sum.spots.length} spots. More spots in thin rooms make positions better.`;
  }
  const label = Object.fromEntries(ui.sensors.map(s => [s.mac, s.label || s.name || s.mac]));
  const rxs = Object.entries(sum.receivers || {});
  $('#receivers').innerHTML = rxs.length
    ? 'Receivers: ' + rxs.map(([mac, pps]) =>
        `<span class="${pps < 15 ? 'rx-bad' : ''}">${esc(label[mac] || mac)} ${Math.round(pps)}/s</span>`).join(', ')
    : '<span class="rx-bad">No receiver is sending to this floor.</span>';
}

function signal(ok) {
  try { navigator.vibrate?.(ok ? [200, 100, 200] : [600]); } catch {}
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    osc.frequency.value = ok ? 880 : 220;
    osc.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.25);
  } catch {}
}

async function refresh() {
  try {
    ui.summary = await api(`/api/fingerprints/${ui.floor}`);
  } catch (err) {
    $('#ready').textContent = `Hub not reachable: ${err.message}`;
  }
  render();
  clearTimeout(ui.timer);
  ui.timer = setTimeout(refresh, busy() ? 500 : 3000);
}

async function act(fn) {
  try {
    ui.summary = await fn();
  } catch (err) {
    alert(err.message);
  }
  render();
  clearTimeout(ui.timer);
  ui.timer = setTimeout(refresh, 300);
}

// ── Controls ─────────────────────────────────────────────────

function bind() {
  $('#record-spot').onclick = () => act(() => api(`/api/fingerprints/${ui.floor}/record`, {
    method: 'POST', body: JSON.stringify({ kind: 'spot', ...ui.picked, delay_s: SPOT_DELAY_S }),
  }));
  $('#record-empty').onclick = () => act(() => api(`/api/fingerprints/${ui.floor}/record`, {
    method: 'POST', body: JSON.stringify({ kind: 'empty', delay_s: EMPTY_DELAY_S }),
  }));
  $('#cancel-btn').onclick = () => act(() => api(`/api/fingerprints/${ui.floor}/record/cancel`, { method: 'POST' }));
  $('#delete-spot').onclick = () => {
    const id = ui.selected;
    ui.selected = null;
    act(() => api(`/api/fingerprints/${ui.floor}/spots/${encodeURIComponent(id)}`, { method: 'DELETE' }));
  };
  $('#start-over').onclick = () => {
    if (!confirm('Delete every spot and the empty recording for this floor?')) return;
    act(() => api(`/api/fingerprints/${ui.floor}`, { method: 'DELETE' }));
  };
  const floors = $('#floors');
  floors.innerHTML = CONFIG.floors.map(f =>
    `<button data-floor="${f.id}" class="ghost">${esc(f.name.replace(/ Floor$/, ''))}</button>`).join('');
  floors.onclick = async (e) => {
    const b = e.target.closest('button[data-floor]');
    if (!b || busy()) return;
    selectFloor(+b.dataset.floor);
  };
}

async function selectFloor(id) {
  ui.floor = id;
  ui.picked = null;
  ui.selected = null;
  ui.lastState = null;
  document.querySelectorAll('#floors button').forEach(b => b.classList.toggle('active', +b.dataset.floor === id));
  await loadMap();
  await refresh();
}

async function init() {
  bind();
  try {
    ui.sensors = await api('/api/sensors');
  } catch {
    ui.sensors = [];
  }
  await selectFloor(+(new URLSearchParams(location.search).get('floor') || 1));
}

init();

/**
 * Hub mode: when the backend serves the page, made-up data must never appear
 * on its own, and "connected" must not read as "sensors are live".
 */

import { readFileSync } from 'node:fs';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { MockWebSocket, makePayload, makePerson } from './setup.js';

const INDEX = readFileSync('index.html', 'utf-8'); // vitest runs in dashboard/
const LIVE_META = '<head><meta name="csi-mode" content="live"><meta name="csi-version" content="1.2.3">';

async function boot({ live }) {
  const page = new DOMParser().parseFromString(
    live ? INDEX.replace('<head>', LIVE_META) : INDEX, 'text/html');
  document.head.innerHTML = page.head.innerHTML;
  document.body.innerHTML = page.body.innerHTML;
  vi.resetModules();
  // Run only this copy's init: earlier copies still listen on the document
  const listen = vi.spyOn(document, 'addEventListener');
  const { appState } = await import('../js/app.js');
  const init = listen.mock.calls.find(([type]) => type === 'DOMContentLoaded')[1];
  listen.mockRestore();
  init();
  await vi.advanceTimersByTimeAsync(50);
  return appState;
}

const badge = () => document.querySelector('#connection-status').textContent;
const dots = () => document.querySelectorAll('.tracking-dot').length;

describe('hub mode', () => {
  let app;

  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.reset();
  });

  afterEach(() => {
    app?.client.disconnect();
    vi.useRealTimers();
  });

  it('starts in demo mode without the live marker', async () => {
    app = await boot({ live: false });
    expect(app.client.status).toBe('simulator');
    expect(badge()).toBe('DEMO');
  });

  it('connects to the hub and leaves the demo off with the marker', async () => {
    app = await boot({ live: true });
    expect(app.client.status).toBe('connected');
    expect(document.querySelector('#demo-toggle').checked).toBe(false);
  });

  it('shows its own version, and offers a reload when the hub has a newer one', async () => {
    const hub = version => vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ version }), text: async () => '' })));
    const footer = () => document.querySelector('#status-version');
    hub('1.2.3');
    app = await boot({ live: true });
    expect(footer().hidden).toBe(false);
    expect(footer().textContent).toBe('v1.2.3');
    app.client.disconnect();
    hub('1.3.0');
    app = await boot({ live: true });
    expect(footer().textContent).toBe('v1.2.3 - reload for v1.3.0');
    vi.unstubAllGlobals();
  });

  it('labels each data source and clears readings when there are no sensors', async () => {
    app = await boot({ live: true });
    const ws = MockWebSocket.latest;

    ws.triggerMessage(makePayload({ source: 'simulated', people: [makePerson('p1')] }));
    expect(badge()).toBe('SIMULATED');
    expect(dots()).toBe(1);

    ws.triggerMessage(makePayload({ source: 'live', people: [makePerson('p1')] }));
    expect(badge()).toBe('LIVE');

    ws.triggerMessage(makePayload({ source: 'none' }));
    expect(badge()).toBe('NO SENSORS');
    expect(dots()).toBe(0);
    expect(document.querySelector('#occupancy-count').textContent).toBe('--');
  });

  it('shows no people from live data until the floor is calibrated', async () => {
    app = await boot({ live: true });
    const ws = MockWebSocket.latest;
    ws.triggerMessage(makePayload({ source: 'live', status: 'uncalibrated', people: [makePerson('p1')] }));
    expect(badge()).toBe('LIVE');
    expect(dots()).toBe(0);
    expect(document.querySelector('#occupancy-count').textContent).toBe('--');
    expect(document.querySelector('#occupancy-label').textContent).toBe('not calibrated');
    expect(document.querySelector('#vitals-list').textContent).toContain('Not calibrated');

    ws.triggerMessage(makePayload({ source: 'live', status: 'receiver_missing', missing_receivers: ['aa'] }));
    expect(document.querySelector('#vitals-list').textContent).toContain('Not sending: aa');

    ws.triggerMessage(makePayload({ source: 'live', status: 'tracking', presence: true, people: [] }));
    expect(document.querySelector('#occupancy-count').textContent).toBe('1+');
    expect(document.querySelector('#vitals-list').textContent).toContain('Position unknown');

    ws.triggerMessage(makePayload({ source: 'live', status: 'tracking', presence: false, people: [] }));
    expect(document.querySelector('#occupancy-count').textContent).toBe('0');
    expect(document.querySelector('#occupancy-label').textContent).toBe('nobody here');
  });

  it('clears readings and stays off the simulator when the hub goes away', async () => {
    app = await boot({ live: true });
    const ws = MockWebSocket.latest;
    ws.triggerMessage(makePayload({ source: 'live', status: 'tracking', presence: true, people: [makePerson('p1')] }));
    expect(dots()).toBe(1);

    MockWebSocket.nextBehavior = 'error';
    ws.triggerClose(1006, 'gone');
    await vi.advanceTimersByTimeAsync(20000);
    expect(app.client.isSimulating).toBe(false);
    expect(badge()).toBe('RECONNECTING');
    expect(dots()).toBe(0);
  });
});

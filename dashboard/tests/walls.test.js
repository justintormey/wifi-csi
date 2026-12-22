import { describe, it, expect } from 'vitest';
import { Walker, route, keepInRoom, roomAt, confidenceRadius } from '../js/walls.js';

// Two rooms side by side, one doorway at the bottom of the shared wall (x = 4)
const FLOOR = {
  rooms: { a: { x: 0, y: 0, w: 4, h: 5 }, b: { x: 4, y: 0, w: 4, h: 5 }, shed: { x: 20, y: 0, w: 2, h: 2 } },
  waypoints: {
    a_center: { x: 2, y: 2.5, connections: ['door'] },
    door: { x: 4, y: 4.5, connections: ['a_center', 'b_center'] },
    b_center: { x: 6, y: 2.5, connections: ['door'] },
  },
};

describe('walls', () => {
  it('puts a position outside every room into the nearest one', () => {
    const p = keepInRoom(FLOOR, { x: -2, y: 7 });
    expect(p).toEqual({ x: 0.25, y: 4.75 });
    expect(roomAt(FLOOR, p)).toBe('a');
  });

  it('crosses the shared wall only at the doorway', () => {
    const w = new Walker();
    let last = w.update(FLOOR, { x: 1, y: 1 }, 0);
    let crossed = 0;
    for (let t = 20; t <= 15000; t += 20) {
      const p = w.update(FLOOR, { x: 7, y: 1 }, t);
      if (last.x <= 4 && p.x > 4) {
        crossed++;
        const y = last.y + (p.y - last.y) * (4 - last.x) / (p.x - last.x);
        expect(y).toBeCloseTo(4.5, 1);
      }
      last = p;
    }
    expect(crossed).toBe(1);
    expect(last.x).toBeCloseTo(7);
    expect(last.y).toBeCloseTo(1);
  });

  it('goes straight within a room, at walking pace', () => {
    const w = new Walker();
    w.update(FLOOR, { x: 1, y: 1 }, 0);
    expect(w.update(FLOOR, { x: 3, y: 1 }, 1000).x).toBeCloseTo(2.5);
  });

  it('jumps, and says so, when no doorway leads there', () => {
    expect(route(FLOOR, { x: 1, y: 1 }, { x: 21, y: 1 })).toBeNull();
    const w = new Walker();
    w.update(FLOOR, { x: 1, y: 1 }, 0);
    expect(w.update(FLOOR, { x: 21, y: 1 }, 100)).toEqual({ x: 21, y: 1, jumped: true });
  });

  it('draws a smaller circle the surer it is', () => {
    expect(confidenceRadius(1)).toBeCloseTo(0.5);
    expect(confidenceRadius(0.1)).toBeCloseTo(4.55);
    expect(confidenceRadius(undefined)).toBeCloseTo(5);
  });
});

describe('walls on the demo floors', () => {
  it('reaches every room from every other room it has a route to', async () => {
    const { CONFIG } = await import('../js/config.js');
    const stuck = [];
    for (const [id, floor] of Object.entries(CONFIG.floors)) {
      const center = r => ({ x: r.x + r.w / 2, y: r.y + r.h / 2 });
      for (const [a, from] of Object.entries(floor.rooms)) {
        for (const [b, to] of Object.entries(floor.rooms)) {
          const w = new Walker();
          w.update(floor, center(from), 0);
          let p;
          for (let t = 100; t <= 30000; t += 100) p = w.update(floor, center(to), t);
          if (Math.hypot(p.x - center(to).x, p.y - center(to).y) > 0.3) stuck.push(`${id}: ${a} > ${b}`);
        }
      }
    }
    expect(stuck).toEqual([]);
  });
});

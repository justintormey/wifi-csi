/**
 * Keeps a person's dot inside rooms. Position estimates jump; people don't.
 * The dot walks towards the estimate, and only changes rooms along the
 * floor's waypoint graph (doorways), never straight through a wall.
 */

const MARGIN = 0.25;       // meters kept clear of a wall
const WALK_SPEED = 1.5;    // meters per second
const CATCH_UP_S = 3;      // a long route speeds up to take about this long
const EDGE = 0.05;         // a doorway on a shared wall belongs to both rooms

function gap(room, p) {
  const dx = Math.max(room.x - p.x, 0, p.x - room.x - room.w);
  const dy = Math.max(room.y - p.y, 0, p.y - room.y - room.h);
  return Math.hypot(dx, dy);
}

const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);

/** Key of the room holding a point, or of the nearest room. */
export function roomAt(floor, p) {
  let best = null, bestGap = Infinity;
  for (const [key, room] of Object.entries(floor.rooms)) {
    const g = gap(room, p);
    if (g < bestGap) { best = key; bestGap = g; }
  }
  return best;
}

/** Move a point off the walls and into its room. */
export function keepInRoom(floor, p) {
  const key = roomAt(floor, p);
  if (!key) return { x: p.x, y: p.y };
  const r = floor.rooms[key];
  const mx = Math.min(MARGIN, r.w / 2), my = Math.min(MARGIN, r.h / 2);
  return {
    x: Math.min(Math.max(p.x, r.x + mx), r.x + r.w - mx),
    y: Math.min(Math.max(p.y, r.y + my), r.y + r.h - my),
  };
}

/**
 * Points to walk through from one place to another, ending at `to`.
 * `ahead` is the waypoint id already being walked to, if any.
 * Returns null when no doorway route links the two rooms.
 */
export function route(floor, from, to, ahead) {
  const target = floor.rooms[roomAt(floor, to)];
  if (!target || gap(target, from) < 1e-6) return [to];

  const nodes = floor.waypoints || {};
  const startRooms = Object.values(floor.rooms).filter(r => gap(r, from) <= EDGE);
  const cost = {}, prev = {};
  const open = new Set();
  for (const [id, n] of Object.entries(nodes)) {
    if (id === ahead || startRooms.some(r => gap(r, n) <= EDGE)) {
      cost[id] = dist(from, n);
      open.add(id);
    }
  }
  let bestId = null, bestCost = Infinity;
  while (open.size) {
    let id = null;
    for (const o of open) if (id === null || cost[o] < cost[id]) id = o;
    open.delete(id);
    if (cost[id] >= bestCost) break;
    if (gap(target, nodes[id]) <= EDGE) {
      const total = cost[id] + dist(nodes[id], to);
      if (total < bestCost) { bestCost = total; bestId = id; }
    }
    for (const next of nodes[id].connections || []) {
      if (!nodes[next]) continue;
      const c = cost[id] + dist(nodes[id], nodes[next]);
      if (cost[next] === undefined || c < cost[next]) {
        cost[next] = c;
        prev[next] = id;
        open.add(next);
      }
    }
  }
  if (bestId === null) return null;
  const path = [to];
  for (let id = bestId; id !== undefined; id = prev[id]) {
    path.unshift({ id, x: nodes[id].x, y: nodes[id].y });
  }
  return path;
}

/** One person's shown position. */
export class Walker {
  constructor() {
    this.pos = null;
    this.path = [];   // waypoints still to pass, kept so the route is not re-chosen every frame
    this.goal = null; // room the path leads to
    this.lastMs = 0;
  }

  /** Advance towards the estimate. `jumped` means no route existed. */
  update(floor, estimate, nowMs) {
    const target = keepInRoom(floor, estimate);
    const dt = Math.min(Math.max((nowMs - this.lastMs) / 1000, 0), 1);
    this.lastMs = nowMs;
    if (!this.pos) {
      this.pos = target;
      return { ...this.pos, jumped: false };
    }
    const goal = roomAt(floor, target);
    let path;
    if (goal === this.goal && this.path.length && gap(floor.rooms[goal], this.pos) > 1e-6) {
      path = [...this.path, target];
    } else {
      path = route(floor, this.pos, target, this.path[0]?.id);
    }
    this.goal = goal;
    this.path = [];
    if (!path) {
      this.pos = target;
      return { ...this.pos, jumped: true };
    }
    let total = 0, at = this.pos;
    for (const p of path) { total += dist(at, p); at = p; }
    let left = Math.max(WALK_SPEED, total / CATCH_UP_S) * dt;
    for (const [i, p] of path.entries()) {
      const d = dist(this.pos, p);
      if (d > left) {
        const f = left / d;
        this.pos = { x: this.pos.x + (p.x - this.pos.x) * f, y: this.pos.y + (p.y - this.pos.y) * f };
        this.path = path.slice(i, -1);
        break;
      }
      this.pos = { x: p.x, y: p.y };
      left -= d;
    }
    return { ...this.pos, jumped: false };
  }
}

/** Circle radius in meters: 0.5 at full confidence, 5 at none. */
export function confidenceRadius(confidence) {
  const c = Math.min(Math.max(confidence ?? 0, 0), 1);
  return 0.5 + (1 - c) * 4.5;
}

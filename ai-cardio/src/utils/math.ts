// Math utilities for pose processing

export function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function distance2d(a: { x: number; y: number }, b: { x: number; y: number }): number {
  const dx = a.x - b.x;
  const dy = a.y - b.y;
  return Math.hypot(dx, dy);
}

export function angle3points(
  a: { x: number; y: number },
  b: { x: number; y: number },
  c: { x: number; y: number }
): number {
  // b is the vertex
  const ba = { x: a.x - b.x, y: a.y - b.y };
  const bc = { x: c.x - b.x, y: c.y - b.y };

  // Degenerate (zero-length) segment: angle is undefined, return 0.
  if ((ba.x === 0 && ba.y === 0) || (bc.x === 0 && bc.y === 0)) return 0;

  const cross = ba.x * bc.y - ba.y * bc.x;
  const dot = ba.x * bc.x + ba.y * bc.y;

  // atan2(|cross|, dot) - numerically stable at 0° and 180°; result is already in [0, 180].
  return Math.atan2(Math.abs(cross), dot) * 180 / Math.PI;
}

export function midpoint(a: { x: number; y: number }, b: { x: number; y: number }): { x: number; y: number } {
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
}

export function vectorAngle(v1: { x: number; y: number }, v2: { x: number; y: number }): number {
  const dot = v1.x * v2.x + v1.y * v2.y;
  const det = v1.x * v2.y - v1.y * v2.x;
  return Math.atan2(det, dot) * 180 / Math.PI;
}

export function movingAverage(values: number[], window: number): number {
  if (values.length === 0) return 0;
  const size = Math.floor(window);
  // window <= 0 / non-finite: fall back to the most recent value
  // (values.slice(-0) would otherwise average the whole array).
  if (!Number.isFinite(size) || size <= 0) return values[values.length - 1] ?? 0;
  const slice = values.slice(-size);
  return slice.reduce((a, b) => a + b, 0) / slice.length;
}

export function exponentialMovingAverage(current: number, previous: number, alpha: number): number {
  return alpha * current + (1 - alpha) * previous;
}

export function normalizeAngle(angle: number): number {
  // Normalize to 0-360
  return ((angle % 360) + 360) % 360;
}

export function angleDifference(a: number, b: number): number {
  const diff = Math.abs(a - b) % 360;
  return diff > 180 ? 360 - diff : diff;
}
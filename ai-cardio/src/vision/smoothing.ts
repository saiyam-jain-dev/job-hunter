// One Euro Filter implementation for landmark smoothing
// Based on "The One Euro Filter" by Casiez et al.

interface FilterState {
  x: number;
  dx: number;
  lastTime: number;
  initialized: boolean;
}

export class OneEuroFilter {
  private minCutoff: number;
  private beta: number;
  private dCutoff: number;
  private state: FilterState;

  constructor(
    minCutoff: number = 1.0,
    beta: number = 0.01,
    dCutoff: number = 1.0
  ) {
    this.minCutoff = minCutoff;
    this.beta = beta;
    this.dCutoff = dCutoff;
    this.state = {
      x: 0,
      dx: 0,
      lastTime: 0,
      initialized: false,
    };
  }

  private alpha(cutoff: number, dt: number): number {
    // Guard degenerate params (cutoff <= 0 / non-finite) and dt <= 0: no movement.
    if (!Number.isFinite(cutoff) || cutoff <= 0 || !Number.isFinite(dt) || dt <= 0) {
      return 0;
    }
    const tau = 1.0 / (2 * Math.PI * cutoff);
    return 1.0 / (1.0 + tau / dt);
  }

  update(value: number, timestamp: number): number {
    // Never poison the filter state with non-finite samples.
    if (!Number.isFinite(value)) {
      return this.state.initialized ? this.state.x : value;
    }

    if (!this.state.initialized) {
      this.state.x = value;
      this.state.lastTime = Number.isFinite(timestamp) ? timestamp : 0;
      this.state.initialized = true;
      return value;
    }

    const dt = (timestamp - this.state.lastTime) / 1000; // Convert to seconds
    if (!Number.isFinite(dt) || dt <= 0) return this.state.x;

    // Estimate derivative
    const dx = (value - this.state.x) / dt;

    // Filter derivative
    const edx = this.exponentialSmoothing(this.state.dx, dx, this.alpha(this.dCutoff, dt));

    // Use derivative to calculate cutoff
    const cutoff = this.minCutoff + this.beta * Math.abs(edx);

    // Filter signal
    const filteredX = this.exponentialSmoothing(this.state.x, value, this.alpha(cutoff, dt));

    // Update state
    this.state.x = filteredX;
    this.state.dx = edx;
    this.state.lastTime = timestamp;

    return filteredX;
  }

  private exponentialSmoothing(prev: number, current: number, alpha: number): number {
    return alpha * current + (1 - alpha) * prev;
  }

  reset(): void {
    this.state = {
      x: 0,
      dx: 0,
      lastTime: 0,
      initialized: false,
    };
  }

  setParams(minCutoff: number, beta: number, dCutoff: number): void {
    this.minCutoff = minCutoff;
    this.beta = beta;
    this.dCutoff = dCutoff;
  }
}

// Multi-dimensional One Euro Filter for landmarks
export class LandmarkSmoother {
  private filters: Map<number, [OneEuroFilter, OneEuroFilter, OneEuroFilter]> = new Map();
  private minCutoff: number;
  private beta: number;
  private dCutoff: number;

  constructor(
    minCutoff: number = 1.5,
    beta: number = 0.005,
    dCutoff: number = 1.0
  ) {
    this.minCutoff = minCutoff;
    this.beta = beta;
    this.dCutoff = dCutoff;
  }

  private getFilters(landmarkIndex: number): [OneEuroFilter, OneEuroFilter, OneEuroFilter] {
    let filters = this.filters.get(landmarkIndex);
    if (!filters) {
      filters = [
        new OneEuroFilter(this.minCutoff, this.beta, this.dCutoff),
        new OneEuroFilter(this.minCutoff, this.beta, this.dCutoff),
        new OneEuroFilter(this.minCutoff, this.beta, this.dCutoff),
      ];
      this.filters.set(landmarkIndex, filters);
    }
    return filters;
  }

  update(landmarks: Array<{ x: number; y: number; z: number }>, timestamp: number): Array<{ x: number; y: number; z: number }> {
    return landmarks.map((lm, i) => {
      const [fx, fy, fz] = this.getFilters(i);
      return {
        x: fx.update(lm.x, timestamp),
        y: fy.update(lm.y, timestamp),
        z: fz.update(lm.z, timestamp),
      };
    });
  }

  reset(): void {
    this.filters.clear();
  }

  setParams(minCutoff: number, beta: number, dCutoff: number): void {
    this.minCutoff = minCutoff;
    this.beta = beta;
    this.dCutoff = dCutoff;
    this.filters.forEach(([fx, fy, fz]) => {
      fx.setParams(minCutoff, beta, dCutoff);
      fy.setParams(minCutoff, beta, dCutoff);
      fz.setParams(minCutoff, beta, dCutoff);
    });
  }
}

// Simpler EMA filter for when One Euro is overkill
export class EMASmoother {
  private alpha: number;
  private lastValue: number | null = null;

  constructor(alpha: number = 0.3) {
    this.alpha = Number.isFinite(alpha) ? Math.min(1, Math.max(0, alpha)) : 0.3;
  }

  update(value: number): number {
    if (!Number.isFinite(value)) {
      return this.lastValue ?? value;
    }
    if (this.lastValue === null) {
      this.lastValue = value;
      return value;
    }
    this.lastValue = this.alpha * value + (1 - this.alpha) * this.lastValue;
    return this.lastValue;
  }

  reset(): void {
    this.lastValue = null;
  }

  setAlpha(alpha: number): void {
    this.alpha = Number.isFinite(alpha) ? Math.min(1, Math.max(0, alpha)) : 0.3;
  }
}
/**
 * Pure wind view-model math (port of web/map/viewer-flow.js). Visual particles
 * sample the solver wind; they are not PM2.5 mass.
 */
import type { StyleSpecification } from 'maplibre-gl';
import type { GridSpec, WindField } from '../api/types';

export type Vec3 = [number, number, number];
type FlowGrid = Pick<GridSpec, 'nx' | 'ny' | 'nz' | 'dx_m' | 'dy_m' | 'dz_m'>;

export function rasterStyle(): StyleSpecification {
  return {
    version: 8,
    sources: {
      context: {
        type: 'raster',
        tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
        tileSize: 256,
        maxzoom: 19,
        attribution:
          '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors',
      },
    },
    layers: [{ id: 'context', type: 'raster', source: 'context', paint: { 'raster-saturation': -0.65 } }],
  };
}

export interface FlowLayer {
  k: number;
  z_m: number;
  vectors: number[][];
  samples: Map<string, number[]>;
}

export interface FlowField {
  grid: FlowGrid;
  layers?: Map<number, FlowLayer>;
  air: (x: number, y: number, z: number) => boolean;
  sample: (x: number, y: number, z: number) => number[] | null;
  maxSpeed: number;
  /** Horizontal cell spacing between solved samples. */
  stride?: number;
}

export function createField(
  data: Pick<WindField, 'stride' | 'layers'> | null | undefined,
  grid: FlowGrid,
  isAir: (x: number, y: number, z: number) => boolean,
): FlowField | null {
  if (!data) return null;
  const layers = new Map<number, FlowLayer>();
  let maxSpeed = 0;
  for (const layer of data.layers) {
    const samples = new Map<string, number[]>();
    for (const row of layer.vectors) {
      samples.set(`${row[0]},${row[1]}`, row.slice(4, 7));
      maxSpeed = Math.max(maxSpeed, Math.hypot(...row.slice(4, 7)));
    }
    layers.set(layer.k, { ...layer, samples });
  }
  const air = (x: number, y: number, z: number) =>
    x >= 0 &&
    y >= 0 &&
    z >= 0 &&
    x < grid.nx * grid.dx_m &&
    y < grid.ny * grid.dy_m &&
    z < grid.nz * grid.dz_m &&
    isAir(x, y, z);
  function sample(x: number, y: number, z: number): number[] | null {
    if (!air(x, y, z)) return null;
    const layer = layers.get(Math.floor(z / grid.dz_m));
    if (!layer) return null;
    const origin = Math.floor(data!.stride / 2),
      stride = data!.stride;
    const gx = (x / grid.dx_m - 0.5 - origin) / stride,
      gy = (y / grid.dy_m - 0.5 - origin) / stride;
    const ix = Math.floor(gx),
      iy = Math.floor(gy),
      fx = gx - ix,
      fy = gy - iy;
    const velocity = [0, 0, 0];
    let total = 0;
    for (const [a, wx] of [
      [ix, 1 - fx],
      [ix + 1, fx],
    ])
      for (const [b, wy] of [
        [iy, 1 - fy],
        [iy + 1, fy],
      ]) {
        const vector = layer.samples.get(`${origin + a * stride},${origin + b * stride}`),
          weight = wx * wy;
        if (!vector || weight <= 0) continue;
        total += weight;
        vector.forEach((v, n) => (velocity[n] += v * weight));
      }
    return total ? velocity.map((v) => v / total) : null;
  }
  return { grid, layers, air, sample, maxSpeed, stride: data.stride };
}

export interface Particle {
  x: number;
  y: number;
  z: number;
  seed: { x: number; y: number; z: number };
  age: number;
  fade: number;
  history: Vec3[];
}

/** Seconds a streak lives before respawning at its seed (initial ages are staggered 0-18 s). */
export const PARTICLE_LIFETIME_S = 20;

/** Upper bound on simultaneous streaks per layer. */
const MAX_PARTICLES = 220;

/** Small deterministic PRNG so the first frame is reproducible. */
function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Random air point near a random solved sample of the layer. Seeds jitter inside
 * the sample spacing so streaks never line up in rows along the sampling lattice.
 */
function spawnPoint(field: FlowField, layer: FlowLayer, random: () => number): { x: number; y: number; z: number } {
  const { dx_m, dy_m } = field.grid;
  const spacing = Math.max(1, Math.round(field.stride ?? 1));
  const row = layer.vectors[Math.floor(random() * layer.vectors.length)];
  const centre = { x: (row[0] + 0.5) * dx_m, y: (row[1] + 0.5) * dy_m, z: layer.z_m };
  for (let attempt = 0; attempt < 4; attempt++) {
    const point = {
      x: centre.x + (random() - 0.5) * spacing * dx_m,
      y: centre.y + (random() - 0.5) * spacing * dy_m,
      z: layer.z_m,
    };
    if (field.sample(point.x, point.y, point.z)) return point;
  }
  return centre;
}

export function createParticles(field: FlowField | null, k: number): Particle[] {
  const layer = field?.layers?.get(k);
  if (!field || !layer || !layer.vectors.length) return [];
  const random = mulberry32(0x9e3779b9 ^ (k * 2654435761));
  const count = Math.min(MAX_PARTICLES, layer.vectors.length);
  return Array.from({ length: count }, () => {
    const seed = spawnPoint(field, layer, random);
    // Staggered ages so streaks do not all fade and respawn together.
    return { ...seed, seed, age: random() * 18, fade: 1, history: [] };
  });
}

function reset(field: FlowField, particle: Particle) {
  const layer = field.layers?.get(Math.floor(particle.seed.z / field.grid.dz_m));
  // Respawn somewhere new in the layer; returning to the same seed would rebuild rows.
  if (layer?.vectors.length) particle.seed = spawnPoint(field, layer, Math.random);
  Object.assign(particle, particle.seed, { age: 0, history: [], fade: 0 });
}

export function advance(field: FlowField | null, particles: Particle[], seconds: number): void {
  if (!field || !Number.isFinite(seconds) || seconds <= 0) return;
  const subdivisions = Math.max(
    1,
    Math.ceil((seconds * field.maxSpeed) / (Math.min(field.grid.dx_m, field.grid.dy_m, field.grid.dz_m) * 0.4)),
  );
  const dt = seconds / subdivisions;
  for (const p of particles) {
    p.history.push([p.x, p.y, p.z]);
    if (p.history.length > 6) p.history.shift();
    for (let step = 0; step < subdivisions; step++) {
      const velocity = field.sample(p.x, p.y, p.z);
      if (!velocity) {
        reset(field, p);
        break;
      }
      const next: Vec3 = [p.x + velocity[0] * dt, p.y + velocity[1] * dt, p.z + velocity[2] * dt];
      if (!field.air(...next)) {
        reset(field, p);
        break;
      }
      [p.x, p.y, p.z] = next;
      p.age += dt;
      // Finite lifetime keeps streaks spread over the domain: without it, particles
      // in open squares drift for minutes and pile up downwind, emptying the upwind side.
      if (p.age >= PARTICLE_LIFETIME_S) {
        reset(field, p);
        break;
      }
      p.fade = Math.min(1, p.fade + dt / 3, (PARTICLE_LIFETIME_S - p.age) / 2);
    }
  }
}

/**
 * Short upstream streamlet, integrated through the same sampled velocity.
 * Geometry is display-only; no random curls or invented turbulent eddies.
 */
export function streamlet(field: FlowField | null, particle: { x: number; y: number; z: number }): Vec3[] {
  if (!field) return [];
  let point: Vec3 = [particle.x, particle.y, particle.z];
  const velocity = field.sample(...point);
  if (!velocity || Math.hypot(...velocity) < 1e-6) return [];
  const length = Math.min(34, 14 + Math.hypot(...velocity) * 10);
  const step = Math.min(1, field.grid.dx_m * 0.25, field.grid.dy_m * 0.25, field.grid.dz_m * 0.25);
  const points: Vec3[] = [point];
  // Bound rendering work even for very fine grids.
  for (let distance = step; distance <= length && points.length < 48; distance += step) {
    const v = field.sample(...point),
      speed = v && Math.hypot(...v);
    if (!v || !speed || speed < 1e-6) break;
    const midpoint = point.map((n, i) => n - (v[i] / speed) * step * 0.5) as Vec3;
    const midV = field.sample(...midpoint),
      midSpeed = midV && Math.hypot(...midV);
    if (!midV || !midSpeed || midSpeed < 1e-6) break;
    const next = point.map((n, i) => n - (midV[i] / midSpeed) * step) as Vec3;
    if (!field.air(...next)) break;
    points.push(next);
    point = next;
  }
  return points.reverse();
}

/** Mean layer wind → speed and meteorological "from" direction (legacy updateWindHud). */
export function layerWind(vectors: number[][]): { speed: number; fromDeg: number; toDeg: number } | null {
  if (!vectors.length) return null;
  const u = vectors.reduce((sum, row) => sum + row[4], 0) / vectors.length;
  const v = vectors.reduce((sum, row) => sum + row[5], 0) / vectors.length;
  const fromDeg = ((Math.atan2(-u, -v) * 180) / Math.PI + 360) % 360;
  return { speed: Math.hypot(u, v), fromDeg, toDeg: (fromDeg + 180) % 360 };
}

export const COMPASS_POINTS = [
  'N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW',
] as const;
export type CompassPoint = (typeof COMPASS_POINTS)[number];

/** 16-point compass code; translate with `t('viewer.compass' + code)`. */
export function compass(deg: number): CompassPoint {
  return COMPASS_POINTS[Math.round((((deg % 360) + 360) % 360) / 22.5) % 16];
}

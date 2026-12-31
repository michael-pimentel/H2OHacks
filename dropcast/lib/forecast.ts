// Reservoir storage forecast: scikit-learn Gradient Boosting, run in TypeScript.
//
// The model is trained by ml/train_forecast.py on 2000-2018 CDEC daily storage
// for the six DropCast reservoirs and exported to lib/forecastModel.json. One
// GradientBoostingRegressor per horizon (30/60/90 days) predicts the change in
// storage as percentage points of capacity. The days in between are
// interpolated, and the uncertainty band is the 10th-90th percentile of
// validation-set (2019-2020) errors. Test-set (2021+) error is in the JSON.

import type { ForecastResult } from "@/types";
import model from "./forecastModel.json";

interface Tree {
  f: number[]; // feature index per node (-2 = leaf)
  t: number[]; // threshold
  l: number[]; // left child
  r: number[]; // right child
  v: number[]; // node value
}

interface HorizonModel {
  init: number;
  lr: number;
  trees: Tree[];
  band: [number, number];
  testMAE: number;
}

const HORIZONS = [30, 60, 90] as const;
const M = model as unknown as {
  features: string[];
  horizons: Record<string, HorizonModel>;
  clim: Record<string, Record<string, number[]>>;
};

function evalTree(tree: Tree, x: number[]): number {
  let node = 0;
  while (tree.l[node] !== -1) {
    node = x[tree.f[node]] <= tree.t[node] ? tree.l[node] : tree.r[node];
  }
  return tree.v[node];
}

function predictDelta(h: number, x: number[]): number {
  const hm = M.horizons[String(h)];
  let sum = hm.init;
  for (const tree of hm.trees) sum += hm.lr * evalTree(tree, x);
  return sum;
}

function dayOfYear(d: Date): number {
  const start = Date.UTC(d.getUTCFullYear(), 0, 0);
  return Math.floor((d.getTime() - start) / 86_400_000);
}

// Mean historical h-day change at this time of year for this reservoir;
// for an unknown station, the average across the six trained reservoirs.
function climatology(stationId: string | undefined, h: number, doy: number): number {
  const i = Math.min(Math.max(doy, 1), 366) - 1;
  const table = stationId ? M.clim[stationId] : undefined;
  if (table) return table[String(h)][i];
  const all = Object.values(M.clim).map((t) => t[String(h)][i]);
  return all.reduce((a, b) => a + b, 0) / all.length;
}

function getRiskLevel(pctFull: number): string {
  if (pctFull >= 60) return "low";
  if (pctFull >= 45) return "moderate";
  if (pctFull >= 30) return "elevated";
  return "critical";
}

export function forecastEngine({
  storageHistory,
  userDailyUsageAF,
  capacityAF,
  stationId,
  asOf = new Date(),
}: {
  storageHistory: number[];
  userDailyUsageAF: number;
  month?: number; // kept for compatibility; seasonality now comes from the date
  capacityAF: number;
  stationId?: string;
  asOf?: Date;
}): ForecastResult {
  const pct = storageHistory.map((s) => (s / capacityAF) * 100);
  const n = pct.length;
  const now = pct[n - 1] ?? 0;
  const ago = (days: number) => (n > days ? now - pct[n - 1 - days] : 0);
  const doy = dayOfYear(asOf);

  const base = [
    now,
    ago(7),
    ago(30),
    ago(90),
    ago(365),
    Math.sin((2 * Math.PI * doy) / 365.25),
    Math.cos((2 * Math.PI * doy) / 365.25),
    Math.log10(capacityAF),
  ];

  // predicted change (percentage points) at 0, 30, 60, 90 days
  const knots = [0, ...HORIZONS.map((h) => predictDelta(h, [...base, climatology(stationId, h, doy)]))];
  const bandLo = [0, ...HORIZONS.map((h) => M.horizons[String(h)].band[0])];
  const bandHi = [0, ...HORIZONS.map((h) => M.horizons[String(h)].band[1])];

  const interp = (arr: number[], d: number) => {
    const k = Math.min(Math.floor(d / 30), 2);
    const t = (d - k * 30) / 30;
    return arr[k] + (arr[k + 1] - arr[k]) * t;
  };
  const clamp = (af: number) => Math.max(0, Math.min(capacityAF, af));
  const toAF = (deltaPct: number, d: number) =>
    (now + deltaPct) / 100 * capacityAF - userDailyUsageAF * d;

  const points90: number[] = [];
  const lows: number[] = [];
  const highs: number[] = [];
  for (let d = 1; d <= 90; d++) {
    const mid = interp(knots, d);
    points90.push(clamp(toAF(mid, d)));
    lows.push(clamp(toAF(mid + interp(bandLo, d), d)));
    highs.push(clamp(toAF(mid + interp(bandHi, d), d)));
  }

  const day90 = points90[89];
  return {
    day30: points90[29],
    day60: points90[59],
    day90,
    low: lows,
    high: highs,
    riskLevel: getRiskLevel((day90 / capacityAF) * 100),
  };
}

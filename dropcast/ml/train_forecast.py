"""
Train DropCast's reservoir storage forecast: scikit-learn Gradient Boosting.

For each horizon (30, 60, 90 days) one GradientBoostingRegressor predicts the
change in storage, as percentage points of capacity, from features the app can
compute from the last 365 days of CDEC daily storage (sensor 15).

Evaluation is time-based: train on 2000-2018, validate on 2019-2020 (used only
for the uncertainty band), test on 2021 onward. The test set is never seen
during training. Baselines on the same test rows:
  - persistence: storage stays where it is
  - previous engine: the linear-trend + seasonal formula DropCast used before

Output: lib/forecastModel.json (trees + per-reservoir seasonal table + bands),
evaluated in TypeScript by lib/forecast.ts. No Python is needed at runtime.

Usage:
  pip install -r ml/requirements.txt
  python ml/train_forecast.py   # downloads CDEC data into ml/data/ on first run
"""

import argparse
import json
import math
import os
import urllib.request

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
OUT_PATH = os.path.join(HERE, "..", "lib", "forecastModel.json")

# Must match lib/seedData.ts
RESERVOIRS = {
    "MIL": 520_500,
    "SNL": 2_041_000,
    "PNF": 1_000_000,
    "TRM": 148_000,
    "ORO": 3_537_577,
    "NHG": 317_000,
}
HORIZONS = [30, 60, 90]
TRAIN_END = "2018-12-31"
VAL_END = "2020-12-31"
START, END = "2000-01-01", "2026-12-30"

FEATURES = [
    "pct",          # % full today
    "d7", "d30", "d90",  # change in % full over the last 7/30/90 days
    "yoy",          # % full today minus % full 365 days ago
    "doy_sin", "doy_cos",
    "log_cap",      # log10 of capacity (acre-feet)
    "clim",         # this reservoir's mean h-day change at this time of year (train years only)
]

# Previous DropCast engine, ported from lib/forecast.ts for the baseline
SEASONAL = {1: -0.0008, 2: -0.0006, 3: -0.0002, 4: 0.0005, 5: 0.0012, 6: 0.0020,
            7: 0.0025, 8: 0.0022, 9: 0.0018, 10: 0.0008, 11: -0.0002, 12: -0.0010}


def fetch(station: str) -> pd.Series:
    os.makedirs(DATA_DIR, exist_ok=True)
    path = os.path.join(DATA_DIR, f"{station}.json")
    if not os.path.exists(path):
        url = ("https://cdec.water.ca.gov/dynamicapp/req/JSONDataServlet"
               f"?Stations={station}&SensorNums=15&dur_code=D&Start={START}&End={END}")
        with urllib.request.urlopen(url, timeout=120) as r, open(path, "wb") as f:
            f.write(r.read())
    rows = json.load(open(path))
    s = pd.Series(
        {pd.Timestamp(r["date"].split(" ")[0]): float(r["value"])
         for r in rows if isinstance(r.get("value"), (int, float)) and r["value"] > 0}
    ).sort_index()
    # daily index; fill short gaps (<= 7 days) only
    s = s.asfreq("D").interpolate(limit=7, limit_area="inside")
    return s


def build(station: str, cap: float, s: pd.Series) -> pd.DataFrame:
    pct = s / cap * 100
    df = pd.DataFrame({"pct": pct})
    df["d7"] = pct - pct.shift(7)
    df["d30"] = pct - pct.shift(30)
    df["d90"] = pct - pct.shift(90)
    df["yoy"] = pct - pct.shift(365)
    doy = df.index.day_of_year
    df["doy"] = doy
    df["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    df["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    df["log_cap"] = math.log10(cap)
    df["station"] = station
    df["cap"] = cap
    df["storage"] = s
    # trailing 30-day slope in acre-feet/day (for the previous-engine baseline)
    x = np.arange(30) - 14.5
    df["slope30"] = s.rolling(30).apply(lambda w: np.dot(x, w - w.mean()) / np.dot(x, x), raw=True)
    for h in HORIZONS:
        df[f"y{h}"] = pct.shift(-h) - pct
    return df


def climatology(df: pd.DataFrame, h: int) -> pd.Series:
    """Mean h-day change by day of year from training years, smoothed over +/-7 days."""
    train = df[df.index <= TRAIN_END]
    m = train.groupby("doy")[f"y{h}"].mean().reindex(range(1, 367)).interpolate().bfill().ffill()
    ext = pd.concat([m.iloc[-7:], m, m.iloc[:7]])
    sm = ext.rolling(15, center=True).mean().iloc[7:-7]
    sm.index = range(1, 367)
    return sm


def export_tree(est) -> dict:
    t = est.tree_
    return {
        "f": t.feature.tolist(),
        "t": [round(float(v), 5) for v in t.threshold],
        "l": t.children_left.tolist(),
        "r": t.children_right.tolist(),
        "v": [round(float(v), 5) for v in t.value[:, 0, 0]],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.parse_args()

    frames = []
    for st, cap in RESERVOIRS.items():
        s = fetch(st)  # reuses ml/data/*.json when present
        frames.append(build(st, cap, s))

    clim_tables = {}
    for i, (st, df) in enumerate(zip(RESERVOIRS, frames)):
        clim_tables[st] = {}
        for h in HORIZONS:
            c = climatology(df, h)
            clim_tables[st][h] = c
            df[f"clim{h}"] = df["doy"].map(c)
    data = pd.concat(frames)

    model_out = {"features": FEATURES, "horizons": {}, "clim": {}, "trainedThrough": TRAIN_END,
                 "testFrom": "2021-01-01"}
    report = []
    for h in HORIZONS:
        d = data.copy()
        d["clim"] = d[f"clim{h}"]
        d = d.dropna(subset=FEATURES + [f"y{h}", "slope30"])
        # keep targets from leaking across split boundaries
        tr = d[d.index <= pd.Timestamp(TRAIN_END) - pd.Timedelta(days=h)]
        va = d[(d.index > TRAIN_END) & (d.index <= pd.Timestamp(VAL_END) - pd.Timedelta(days=h))]
        te = d[d.index > VAL_END]

        gb = GradientBoostingRegressor(
            n_estimators=150, max_depth=3, learning_rate=0.05, subsample=0.8,
            loss="huber", random_state=42,
        )
        gb.fit(tr[FEATURES], tr[f"y{h}"])

        y = te[f"y{h}"]
        pred = gb.predict(te[FEATURES])
        mae_gb = mean_absolute_error(y, pred)
        mae_persist = mean_absolute_error(y, np.zeros(len(y)))
        old = te.apply(
            lambda r: (r["slope30"] - SEASONAL[r.name.month] * r["cap"]) * h / r["cap"] * 100, axis=1)
        mae_old = mean_absolute_error(y, old)

        exported = [export_tree(e[0]) for e in gb.estimators_]
        init = float(gb._raw_predict_init(te[FEATURES].iloc[:1])[0, 0])
        Xs = te[FEATURES].to_numpy()[:200]
        def ev(tr, x):
            n = 0
            while tr["l"][n] != -1:
                n = tr["l"][n] if x[tr["f"][n]] <= tr["t"][n] else tr["r"][n]
            return tr["v"][n]
        mine = [init + gb.learning_rate * sum(ev(t, x) for t in exported) for x in Xs]
        assert np.allclose(mine, pred[:200], atol=1e-3), "exported trees disagree with sklearn"

        resid = va[f"y{h}"] - gb.predict(va[FEATURES])
        lo, hi = np.percentile(resid, [10, 90])

        report.append((h, len(tr), len(te), mae_gb, mae_persist, mae_old, lo, hi))
        model_out["horizons"][str(h)] = {
            "init": round(init, 5),
            "lr": gb.learning_rate,
            "trees": exported,
            "band": [round(float(lo), 3), round(float(hi), 3)],
            "testMAE": round(float(mae_gb), 3),
        }

    for st in RESERVOIRS:
        model_out["clim"][st] = {str(h): [round(float(v), 3) for v in clim_tables[st][h].values]
                                 for h in HORIZONS}

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w") as f:
        json.dump(model_out, f, separators=(",", ":"))

    print(f"\nTest period: 2021-01-01 to {END} | 6 reservoirs | error in percentage points of capacity")
    print(f"{'horizon':>8} {'train':>7} {'test':>6} {'GB MAE':>8} {'persist':>8} {'old eng':>8} {'GB vs old':>10}  band(10-90%)")
    for h, ntr, nte, g, p, o, lo, hi in report:
        print(f"{h:>6}d {ntr:>7} {nte:>6} {g:>8.2f} {p:>8.2f} {o:>8.2f} {100*(1-g/o):>9.0f}%  [{lo:+.1f}, {hi:+.1f}]")
    print(f"\nWrote {os.path.relpath(OUT_PATH)} ({os.path.getsize(OUT_PATH)//1024} KB)")


if __name__ == "__main__":
    main()

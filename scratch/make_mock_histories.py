"""Generate mock *measured history* CSVs (3 plant types x every supported location) for the jury demo.

NOT real plant data. Each file is the virtual twin of the default TERRA plant (40 MWac / 50 MWdc solar, 25 x 2 MW
wind) run on the real actual weather of that location (Open-Meteo, cached in data/processed/sites/<id>/), then made
to behave like a specific *operator's* plant that the shipped model has never seen:
  - a persistent per-plant offset from the model (dust, wake, terrain, turbine tuning) that the calibration step can learn,
  - its own soiling cycle (reset by rain), AR(1) noise, forced outages, grid curtailment,
  - SCADA blemishes: a few missing hours, one or two communication gaps, tiny night-time standby readings.

Output format = what the upload page expects: hourly, IST, timestamp = start of the hour, MW.
Run:  .venv/bin/python scratch/make_mock_histories.py
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from terra.data.realism import ar1, event_mask
from terra.locations import load_locations

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "samples" / "mock_history"
START, END = pd.Timestamp("2026-04-01", tz="UTC"), pd.Timestamp("2026-09-30 23:00", tz="UTC")
SOLAR_AC, WIND_CAP = 40.0, 50.0

# site -> (soiling %/day, wind curtailment events/day, story)
SITES = {
    "dewas":       (0.20, 0.02, "Home site: the shipped model was trained here, so it is already close; modules soil and turbines lose some output to wake and availability."),
    "bhadla":      (0.38, 0.01, "Desert dust soils the panels quickly; weak wind site."),
    "jaisalmer":   (0.34, 0.03, "Dusty array, well-tuned turbines on the Thar plateau."),
    "kutch":       (0.30, 0.04, "Salt and dust on the panels; frequent grid curtailment on wind."),
    "pavagada":    (0.22, 0.01, "Clean, tracker-like yield from the array; wind is marginal here."),
    "chitradurga": (0.18, 0.02, "Ridge-line turbines outperform the model; some module dust."),
    "muppandal":   (0.12, 0.03, "Mountain-pass acceleration lifts wind; humid, cloudy sky costs solar."),
    "satara":      (0.15, 0.02, "High plateau ridge: the model under-predicts the wind; clear air helps solar."),
}
# Output of the plant relative to the clean digital twin on the same weather, as (early, late): the offset the plant
# has up to 65 % of the period (the calibration fit weights its last weeks most) and around 90 % (held-out part), log-linear between (soiling, season, ageing).
# Tuned against the shipped forecast so that it is ~12-25 % off for each plant in BOTH the fit and the held-out part,
# which is what lets one calibration factor visibly help. Per site: solar-only, wind-only, hybrid (solar, wind).
OFFSETS = {
    "dewas": {"solar": (0.677, 0.95), "wind": (0.765, 0.669), "hybrid": ((0.641, 0.969), (0.815, 0.681))},
    "bhadla": {"solar": (0.734, 0.723), "wind": (0.661, 0.644), "hybrid": ((0.689, 0.708), (0.738, 0.698))},
    "jaisalmer": {"solar": (0.76, 0.745), "wind": (1.193, 1.149), "hybrid": ((0.717, 0.709), (1.259, 1.184))},
    "kutch": {"solar": (0.81, 0.739), "wind": (1.178, 1.098), "hybrid": ((0.754, 0.711), (1.266, 1.235))},
    "pavagada": {"solar": (1.091, 1.121), "wind": (0.757, 0.695), "hybrid": ((1.037, 1.062), (0.809, 0.77))},
    "chitradurga": {"solar": (0.772, 0.766), "wind": (1.199, 1.256), "hybrid": ((0.75, 0.734), (1.212, 1.269))},
    "muppandal": {"solar": (0.745, 0.725), "wind": (1.133, 1.136), "hybrid": ((0.708, 0.67), (1.241, 1.266))},
    "satara": {"solar": (1.057, 1.026), "wind": (1.145, 1.005), "hybrid": ((1.018, 0.993), (1.264, 1.125))},
}


def seed_for(*parts: str) -> int:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def drift(offset: tuple[float, float], n: int) -> np.ndarray:
    frac = np.arange(n) / n
    return np.exp(np.interp(frac, [0.65, 0.9], np.log(offset)))


def jitter(n: int, rng: np.random.Generator) -> np.ndarray:
    """Ceilings and set-points are never exactly flat in SCADA: a hair of hour-to-hour scatter below the limit."""
    return 1 - np.abs(rng.normal(0, 0.012, n))


def make_solar(df: pd.DataFrame, offset: tuple[float, float], soil_rate: float, rng: np.random.Generator) -> pd.Series:
    twin = df["twin_solar_mw"].to_numpy()
    n = len(df)
    noise = ar1(n, 0.85, 0.045, rng)
    # soiling: grows daily, reset by >= 5 mm of rain (cleaning crews also wash roughly monthly)
    rain = df["act_precip"].fillna(0).resample("D").sum()
    soil = np.zeros(len(rain))
    for i in range(1, len(rain)):
        washed = rain.iloc[i - 1] >= 5.0 or i % 30 == 0
        soil[i] = 0.0 if washed else min(soil[i - 1] + soil_rate / 100, 0.14)
    soiling = pd.Series(soil, index=rain.index).reindex(df.index, method="ffill").fillna(0).to_numpy()
    outage = event_mask(n, 0.45, 2.2, rng)
    curtail = event_mask(n, 0.04, 3.0, rng)
    mw = twin * drift(offset, n) * (1 + noise) * (1 - soiling)
    mw = np.where(outage, mw * 0.80, mw)                          # a string / inverter down
    mw = np.where(curtail, np.minimum(mw, 0.70 * SOLAR_AC * jitter(n, rng)), mw)   # grid-ordered backdown
    mw = np.minimum(np.maximum(mw, 0), SOLAR_AC * 0.995 * jitter(n, rng))
    mw[twin <= 0] = 0.0
    return pd.Series(mw, index=df.index)


def make_wind(df: pd.DataFrame, offset: tuple[float, float], curtail_rate: float, rng: np.random.Generator) -> pd.Series:
    twin = df["twin_wind_mw"].to_numpy()
    n = len(df)
    x = np.clip(twin / WIND_CAP, 0, 1)
    shape = 4 * x * (1 - x) + 0.12 * (x > 0)                      # power-curve scatter is largest mid-curve
    noise = ar1(n, 0.88, 0.06, rng) * shape
    outage = event_mask(n, 0.55, 1.6, rng)
    curtail = event_mask(n, curtail_rate, 4.0, rng)
    mw = twin * drift(offset, n) * (1 + noise)
    mw = np.where(outage, mw * 0.88, mw)                          # one or two turbines down
    mw = np.where(curtail, np.minimum(mw, 0.62 * WIND_CAP * jitter(n, rng)), mw)
    # slow site-wide drift (availability, air density) that no forecast can know
    mw = mw * (1 + 0.03 * np.sin(np.linspace(0, 6.5, n) + rng.uniform(0, 6)))
    mw = np.minimum(np.maximum(mw, 0), WIND_CAP * 0.99 * jitter(n, rng))
    return pd.Series(mw, index=df.index)


def blemishes(s: pd.Series, rng: np.random.Generator, solar: bool) -> pd.Series:
    """SCADA artefacts: random missing hours, a couple of communication gaps, night-time standby draw."""
    s = s.copy()
    n = len(s)
    s[rng.random(n) < 0.006] = np.nan
    for _ in range(int(rng.integers(1, 3))):
        a = int(rng.integers(24, n - 60))
        s.iloc[a:a + int(rng.integers(6, 30))] = np.nan
    if solar:
        night = s == 0
        s[night] = -np.abs(rng.normal(0.012, 0.004, int(night.sum())))
    return s


def write(path: Path, header: str, frame: pd.DataFrame) -> None:
    out = frame.copy()
    # index is hour-ending UTC; the file stamps the interval START in IST
    out.index = (out.index - pd.Timedelta(hours=1)).tz_convert("Asia/Kolkata").tz_localize(None)
    out.index.name = "timestamp"
    out = out.round(3)
    with path.open("w") as f:
        f.write(header)
        out.to_csv(f, date_format="%Y-%m-%d %H:%M", na_rep="")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for loc in load_locations()[0]:
        soil, curt, story = SITES[loc.id]
        off = OFFSETS[loc.id]
        df = pd.read_parquet(ROOT / "data" / "processed" / "sites" / loc.id / "dataset.parquet")
        df = df.loc[START:END]
        for kind in ("solar", "wind", "hybrid"):
            rng = np.random.default_rng(seed_for(loc.id, kind))
            cols: dict[str, pd.Series] = {}
            if kind in ("solar", "hybrid"):
                o = off["hybrid"][0] if kind == "hybrid" else off["solar"]
                cols["solar_mw"] = blemishes(make_solar(df, o, soil, rng), rng, True)
            if kind in ("wind", "hybrid"):
                o = off["hybrid"][1] if kind == "hybrid" else off["wind"]
                cols["wind_mw"] = blemishes(make_wind(df, o, curt, rng), rng, False)
            plant = {"solar": "Solar only (40 MWac / 50 MWdc)", "wind": "Wind only (25 x 2 MW)",
                     "hybrid": "Solar + wind hybrid (40 MWac / 50 MWdc + 25 x 2 MW)"}[kind]
            header = (f"# MOCK measured history for demo, NOT real plant data. Site: {loc.name}, {loc.region}. Plant: {plant}.\n"
                      f"# {story}\n"
                      "# Hourly, IST (Asia/Kolkata), timestamp = start of the hour, MW. 2026-04-01 to 2026-09-30.\n")
            write(OUT / f"{loc.id}_{kind}.csv", header, pd.DataFrame(cols))
            print(f"{loc.id}_{kind}.csv")


if __name__ == "__main__":
    main()

"""Step 3 — long-term climate at each district centroid (NASA POWER).

Daily T2M_MAX (air temperature at 2 m, daily maximum), T2M (daily mean) and
PRECTOTCORR (bias-corrected precipitation) for 2011-2020 from the NASA POWER
daily API (AG community), aggregated here into a 10-year monthly climatology:
  tmax_m{1..12}   mean of daily maxima in that month (degC)
  tmean_m{1..12}  mean of daily means in that month (degC)
  rain_m{1..12}   mean monthly precipitation total (mm)

POWER's own monthly/climatology T2M_MAX is the *extreme* maximum of the period,
not the mean daily maximum, which is why we aggregate the daily series
ourselves. Responses are cached under data/cache/power/.
"""
from __future__ import annotations

import collections
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from common import CACHE, PROCESSED, UA

POWER_URL = ("https://power.larc.nasa.gov/api/temporal/daily/point"
             "?parameters=T2M_MAX,T2M,PRECTOTCORR&community=AG"
             "&longitude={lon:.4f}&latitude={lat:.4f}"
             "&start=20110101&end=20201231&format=JSON")
PW_CACHE = CACHE / "power_v2"
PW_CACHE.mkdir(parents=True, exist_ok=True)
MISSING = -900  # POWER fill value is -999


def fetch(lat: float, lon: float) -> dict | None:
    f = PW_CACHE / f"{lat:.4f}_{lon:.4f}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    url = POWER_URL.format(lat=lat, lon=lon)
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.load(r)
            f.write_text(json.dumps(data), encoding="utf-8")
            return data
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            time.sleep(5 * (attempt + 1))
    return None


def monthly(data: dict) -> dict:
    par = data["properties"]["parameter"]
    tmax = collections.defaultdict(list)
    tmean = collections.defaultdict(list)
    rain = collections.defaultdict(float)
    years: set[str] = set()
    for k, v in par["T2M_MAX"].items():
        if v > MISSING:
            tmax[int(k[4:6])].append(v)
    for k, v in par["T2M"].items():
        if v > MISSING:
            tmean[int(k[4:6])].append(v)
    for k, v in par["PRECTOTCORR"].items():
        if v > MISSING:
            rain[int(k[4:6])] += v
            years.add(k[:4])
    n = len(years) or 1

    def avg(xs):
        return round(sum(xs) / len(xs), 2) if xs else None

    out = {}
    for m in range(1, 13):
        out[f"tmax_m{m}"] = avg(tmax[m])
        out[f"tmean_m{m}"] = avg(tmean[m])
        out[f"rain_m{m}"] = round(rain[m] / n, 1)
    return out


def one(row) -> dict:
    data = fetch(row.lat, row.lon)
    base = {"state": row.state, "district": row.district}
    if not data:
        return {**base, "climate_ok": False}
    return {**base, "climate_ok": True, **monthly(data)}


def main() -> None:
    districts = pd.read_csv(PROCESSED / "districts.csv").dropna(subset=["lat", "lon"])
    rows = list(districts.itertuples(index=False))
    out = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, res in enumerate(pool.map(one, rows), 1):
            out.append(res)
            if i % 100 == 0:
                print(f"{i}/{len(rows)}", flush=True)
    df = pd.DataFrame(out)
    df.to_csv(PROCESSED / "climate.csv", index=False)
    print(f"climate ok for {df.climate_ok.sum()}/{len(df)} districts")


if __name__ == "__main__":
    main()

"""Step 4 — soil at each district centroid (ISRIC SoilGrids v2.0).

Uses the same query, unit conversions and texture classifier as the production
API (app.land_intel.soil) so the study evaluates the deployed behaviour. Topsoil
0-5 cm is used, as in production; 5-15 cm is kept for a sensitivity check.

SoilGrids asks for <= 5 requests/minute, so this runs slowly (~2.5 h for all
districts) and caches every response under data/cache/soilgrids/ — re-running
resumes where it stopped. The regional estimate (app.land_intel.regional_soil)
is recorded alongside, so the soil-source ablation can be computed later.
"""
from __future__ import annotations

import http.client
import json
import time
import urllib.parse
import urllib.request

import pandas as pd

from common import CACHE, PROCESSED, UA
from app.land_intel.regional_soil import regional_soil_estimate
from app.land_intel.soil import SOILGRIDS_URL, _PROPS, _texture_class

SG_CACHE = CACHE / "soilgrids"
SG_CACHE.mkdir(parents=True, exist_ok=True)
MIN_INTERVAL = 12.5  # seconds between requests -> <= 5/min


def fetch(lat: float, lon: float) -> dict | None:
    params = [("lat", round(lat, 4)), ("lon", round(lon, 4)),
              ("depth", "0-5cm"), ("depth", "5-15cm"), ("value", "mean")]
    params += [("property", p) for p in _PROPS]
    url = SOILGRIDS_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    err = ""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        # OSError covers URLError, timeouts and dropped connections
        # (RemoteDisconnected); HTTPException covers malformed responses.
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as exc:
            err = f"{type(exc).__name__}: {exc}"
            time.sleep(15 * (attempt + 1))
    return {"_error": err}


def parse(data: dict) -> dict:
    out: dict = {}
    for layer in (data or {}).get("properties", {}).get("layers", []):
        name = layer.get("name")
        factor, _unit = _PROPS.get(name, (1.0, ""))
        for depth in layer.get("depths", []):
            mean = depth.get("values", {}).get("mean")
            tag = depth.get("label", "").replace("-", "_").replace("cm", "")
            out[f"{name}_{tag}"] = round(mean / factor, 2) if mean is not None else None
    return out


def main() -> None:
    districts = pd.read_csv(PROCESSED / "districts.csv").dropna(subset=["lat", "lon"])
    rows, last = [], 0.0
    for i, d in enumerate(districts.itertuples(index=False), 1):
        cache_file = SG_CACHE / f"{d.district_code}_{int(d.lat*1e4)}_{int(d.lon*1e4)}.json"
        if cache_file.exists():
            data = json.loads(cache_file.read_text(encoding="utf-8"))
        else:
            # Space request *starts* MIN_INTERVAL apart: the rate stays <= 5/min
            # without also waiting out each (slow) response.
            wait = MIN_INTERVAL - (time.time() - last)
            if wait > 0:
                time.sleep(wait)
            last = time.time()
            data = fetch(d.lat, d.lon)
            # Only cache real answers; errors are retried on the next run.
            if data and "_error" not in data:
                cache_file.write_text(json.dumps(data), encoding="utf-8")
        p = parse(data) if data and "_error" not in data else {}
        sand, clay = p.get("sand_0_5"), p.get("clay_0_5")
        est = regional_soil_estimate(d.lat, d.lon) or {}
        rows.append({
            "state": d.state, "district": d.district,
            "sg_ok": p.get("phh2o_0_5") is not None and sand is not None,
            "sg_ph": p.get("phh2o_0_5"), "sg_texture": _texture_class(sand, clay),
            "sg_sand": sand, "sg_clay": clay, "sg_silt": p.get("silt_0_5"),
            "sg_soc": p.get("soc_0_5"), "sg_cec": p.get("cec_0_5"),
            "sg_nitrogen": p.get("nitrogen_0_5"), "sg_ph_5_15": p.get("phh2o_5_15"),
            "reg_ph": est.get("ph"), "reg_texture": est.get("texture_class"),
            "reg_region": est.get("region"),
            "sg_error": (data or {}).get("_error"),
        })
        if i % 25 == 0:
            ok = sum(r["sg_ok"] for r in rows)
            print(f"{i}/{len(districts)} done, SoilGrids ok {ok}", flush=True)
            pd.DataFrame(rows).to_csv(PROCESSED / "soil.csv", index=False)

    out = pd.DataFrame(rows)
    out.to_csv(PROCESSED / "soil.csv", index=False)
    print(f"finished: {len(out)} districts, SoilGrids usable for {out.sg_ok.sum()} "
          f"({100*out.sg_ok.mean():.1f}%)")


if __name__ == "__main__":
    main()

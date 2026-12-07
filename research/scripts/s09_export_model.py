"""Step 9 — export the calibrated-profile model for the app.

Fits the proposed model (exactly the code evaluated in s06) on ALL districts
and writes packages/crop-db/calibrated_model.json, which
app.agronomy.calibrated loads. Two variants:

  seasonal  district x {Kharif, Rabi} units, with a per-(crop, season) prior
  annual    district units (used for Zaid or when no season is given)

Target: label A ("grown at scale here"). Label B (yield >= national median) is
evaluated in the paper too, but as a deployment target it is biased against
agro-ecologically marginal regions: the crop that suits an arid district best
(pearl millet in west Rajasthan) has low *absolute* yields there, so B never
counts it as growing well. Farmers' ten-year revealed choices (A) are the
better proxy for local viability. Display levels are per-crop probability
thresholds from the model's own scores on units where that crop is grown at
scale: high >= 25th pct, ok >= 10th, low >= 2.5th (global ones as fallback).
"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

import s06_evaluate as E
from common import PROCESSED, REPO

LABEL = "A"
LEVEL_MIN_SUPPORT = 15  # relevant units needed for a crop's own display levels
OUT = REPO / "packages" / "crop-db" / "calibrated_model.json"


def fit(unit: str, soil_variant: str) -> dict:
    df = E.build(unit, soil_variant)
    y = df[f"rel_{LABEL}"].astype(int).to_numpy()
    env = E.fit_envelopes(df, LABEL)
    rat = E.fit_ratios(df, LABEL)
    F = E.ratio_features(df, rat, env)
    lr = LogisticRegression(C=1.0, max_iter=2000).fit(F, y)
    p = lr.predict_proba(F)[:, 1]
    crops = {}
    for cid, e in env.items():
        t = rat["crops"][cid]
        crops[cid] = {
            "n_support": e["n_support"],
            # log likelihood ratio per bin of each factor (the score)
            "profile": {**{v: [round(float(x), 4) for x in t[v]] for v in E.ENV_VARS},
                        "texture": {k: round(float(x), 4) for k, x in t["texture"].items()}},
            # 5-95% range where it is grown (shown to farmers as the reason)
            "envelope": {v: (list(np.round(e[v], 3)) if e[v] is not None else None)
                         for v in E.ENV_VARS},
            "textures": e["textures"],
            "log_prior": round(e["log_prior"], 4),
            "log_prior_season": {k: round(v, 4) for k, v in e.get("log_prior_season", {}).items()},
        }
    priors = [c["log_prior"] for c in crops.values()]
    # Known-region scenario: state-level priors, with their own weights (the app
    # uses these when the field's state is in the table, the national set above
    # otherwise — the two configurations evaluated in s06).
    pri = E.regional_priors(df, LABEL)
    F_state = E.ratio_features(df, rat, env, pri)
    lr_state = LogisticRegression(C=1.0, max_iter=2000).fit(F_state, y)
    p_state = lr_state.predict_proba(F_state)[:, 1]
    # Display levels per crop: how this place compares with the places where the
    # crop IS grown at scale. "high" = at least the 25th percentile of the
    # model's score there (it looks like where the crop is typically grown; ~75%
    # of real growing units qualify), "ok" >= 10th, "low" >= 2.5th. Absolute
    # cut-offs would never call a minority crop suitable, even in its heartland
    # (chilli in Guntur). The ranking itself is unaffected.
    crop_col = df.crop.to_numpy()

    def levels_of(scores: np.ndarray) -> tuple[dict, dict]:
        def cut(v):
            return {k: round(float(np.percentile(v, q)), 4)
                    for k, q in (("high", 25), ("ok", 10), ("low", 2.5))}
        by_crop = {cid: cut(scores[(crop_col == cid) & (y == 1)]) for cid in crops
                   if ((crop_col == cid) & (y == 1)).sum() >= LEVEL_MIN_SUPPORT}
        return cut(scores[y == 1]), by_crop

    levels, levels_by_crop = levels_of(p)
    levels_state, levels_by_crop_state = levels_of(p_state)
    state_priors: dict = {}
    for k, lp in pri.items():
        st, crop = k[0], k[1]
        if unit == "season":
            state_priors.setdefault(st, {}).setdefault(crop, {})[k[2]] = round(float(lp), 4)
        else:
            state_priors.setdefault(st, {})[crop] = round(float(lp), 4)
    return {
        "units": int(df.unit_id.nunique()),
        "positives": int(y.sum()),
        "coef": [round(float(c), 5) for c in lr.coef_[0]],
        "intercept": round(float(lr.intercept_[0]), 5),
        # used when the field's state has a prior table (known-region scenario)
        "coef_state": [round(float(c), 5) for c in lr_state.coef_[0]],
        "intercept_state": round(float(lr_state.intercept_[0]), 5),
        "feature_order": E.RATIO_FEATURES,
        # bin edges per factor; bin i = number of edges <= value
        "bins": {v: [float(x) for x in e] for v, e in rat["edges"].items()},  # unrounded: values sit on edges
        "default_log_prior": round(float(np.percentile(priors, 25)), 4),
        "state_prior_shrinkage_units": E.PRIOR_M,
        "crops": crops,
        "state_priors": state_priors,
        "levels": levels,
        "levels_by_crop": levels_by_crop,
        # same, for the state-prior weights (used when the state is known)
        "levels_state": levels_state,
        "levels_by_crop_state": levels_by_crop_state,
        "_p_relevant": p[y == 1],
        "_check": (df, p),
    }


def parity_check(unit: str, df: pd.DataFrame, p: np.ndarray, n: int = 400) -> None:
    """The app's scorer must reproduce the fitted model's probabilities exactly."""
    from app.agronomy import calibrated
    from app.agronomy.catalogue import get_crop
    calibrated.load_model.cache_clear()
    season_name = {"Kharif": "Kharif (monsoon)", "Rabi": "Rabi (winter)"}
    rng = np.random.default_rng(0)
    worst = 0.0
    for i in rng.choice(len(df), size=min(n, len(df)), replace=False):
        r = df.iloc[i]
        nn = lambda v: None if pd.isna(v) else float(v)
        got = calibrated.score(
            get_crop(r.crop), ph=nn(r.ph), rainfall=nn(r.rain_annual),
            texture=None if pd.isna(r.texture) else r.texture,
            tmean={"kharif": nn(r.tmean_kharif), "rabi": nn(r.tmean_rabi), "zaid": nn(r.tmean_zaid)},
            season=season_name[r.season] if unit == "season" else None)
        worst = max(worst, abs(got["score"] - round(float(p[i]), 3)))
    assert worst <= 0.0011, f"{unit}: app score differs from the model by {worst}"
    print(f"parity check passed ({unit}): app reproduces the model on {n} rows")


def main() -> None:
    soil = pd.read_csv(PROCESSED / "soil.csv")
    sg_share = float(soil.sg_ok.astype("boolean").fillna(False).mean()) if "sg_ok" in soil else 0.0
    seasonal = fit("season", "sgreg")
    annual = fit("annual", "sgreg")
    pr = seasonal.pop("_p_relevant")
    annual.pop("_p_relevant")
    checks = {"season": seasonal.pop("_check"), "annual": annual.pop("_check")}
    model = {
        "schema": 2,
        "form": "profiles: logistic over per-crop log likelihood ratios + log prior",
        "exported": dt.date.today().isoformat(),
        "label": "A: grown >= 500 ha, >= 3 of 10 years, >= 2% of the district's crop area",
        "data": {
            "crop_statistics": "DES APY via India Data Portal, 2013-14 .. 2022-23",
            "climate": "NASA POWER daily 2011-2020 (T2M, PRECTOTCORR)",
            "soil": f"ISRIC SoilGrids v2.0 where available ({sg_share:.0%} of "
                    f"{len(soil)} districts fetched), else regional estimate",
        },
        "levels": {k: round(float(np.percentile(pr, q)), 4)
                   for k, q in (("high", 25), ("ok", 10), ("low", 2.5))},
        "seasonal": seasonal,
        "annual": annual,
    }
    OUT.write_text(json.dumps(model, indent=1), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size/1e3:.0f} kB)")
    print("levels:", model["levels"])
    print("seasonal coef:", dict(zip(seasonal["feature_order"], seasonal["coef"])))
    print("annual   coef:", dict(zip(annual["feature_order"], annual["coef"])))
    for unit, (df, p) in checks.items():
        parity_check(unit, df, p)


if __name__ == "__main__":
    main()

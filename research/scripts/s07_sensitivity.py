"""Step 7 — robustness of the conclusions (annual units).

  (a) envelope hyper-parameters: quantile band and slack width
  (b) envelope model variants: global vs per-crop weights, own-season temperature
  (b2) profile (proposed) hyper-parameters: bins per factor, Laplace smoothing
  (c) ground-truth definition: GROWN_HA and SHARE_MIN thresholds

Design choices for the proposed model were made on the annual / label-A setting;
these tables show the ranking of methods does not hinge on those choices.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

import s05_labels as L
import s06_evaluate as E
from common import PROCESSED, RESULTS


def soil_variant() -> str:
    soil = pd.read_csv(PROCESSED / "soil.csv")
    return "sgreg" if "sg_ok" in soil and len(soil) >= 738 else "reg"


def folds(df):
    return [(np.where(df.state != s)[0], np.where(df.state == s)[0]) for s in df.state.unique()]


def envelope_oof(df, label, q=(0.05, 0.95), slack_mult=0.5, variant="global"):
    """Out-of-fold envelope scores with configurable band / slack / variant."""
    y = df[f"rel_{label}"].astype(int).to_numpy()
    crops = df.crop.to_numpy()
    out = np.full(len(df), np.nan)
    old_q = E.ENV_Q
    E.ENV_Q = q
    try:
        for tr, te in folds(df):
            if len(np.unique(y[tr])) < 2:
                continue
            env = E.fit_envelopes(df.iloc[tr], label)
            if slack_mult != 0.5:
                for e in env.values():
                    for v in E.ENV_VARS:
                        if e[v] is not None:
                            lo, hi, _ = e[v]
                            e[v] = (lo, hi, max(hi - lo, 1e-6) * slack_mult)
            Ftr = E.envelope_features(df.iloc[tr], env)
            Fte = E.envelope_features(df.iloc[te], env)
            if variant == "global":
                out[te] = LogisticRegression(max_iter=2000).fit(Ftr, y[tr]).decision_function(Fte)
            else:  # per-crop weights; the per-crop intercept plays the prior's role
                for c in np.unique(crops[te]):
                    mtr, mte = crops[tr] == c, crops[te] == c
                    yt = y[tr][mtr]
                    if len(np.unique(yt)) < 2:
                        out[te[mte]] = np.log((yt.sum() + 1) / (len(yt) + 2))
                        continue
                    m = LogisticRegression(C=0.5, max_iter=2000).fit(Ftr[mtr][:, :-1], yt)
                    out[te[mte]] = m.decision_function(Fte[mte][:, :-1])
    finally:
        E.ENV_Q = old_q
    return out


def ratio_oof(df, label, bins=8, alpha=1.0):
    """Out-of-fold calibrated-profile scores with configurable bins / smoothing."""
    y = df[f"rel_{label}"].astype(int).to_numpy()
    out = np.full(len(df), np.nan)
    old = E.RATIO_BINS, E.RATIO_ALPHA
    E.RATIO_BINS, E.RATIO_ALPHA = bins, alpha
    try:
        for tr, te in folds(df):
            if len(np.unique(y[tr])) < 2:
                continue
            dtr, dte = df.iloc[tr], df.iloc[te]
            env, rat = E.fit_envelopes(dtr, label), E.fit_ratios(dtr, label)
            Ftr, Fte = E.ratio_features(dtr, rat, env), E.ratio_features(dte, rat, env)
            out[te] = LogisticRegression(max_iter=2000).fit(Ftr, y[tr]).decision_function(Fte)
    finally:
        E.RATIO_BINS, E.RATIO_ALPHA = old
    return out


def score(df, col, label, name):
    E.MODEL_NAMES.setdefault(col, name)
    return E.summary_row(name, E.evaluate(df, col, label))


def main() -> None:
    v = soil_variant()
    print("soil variant:", v)
    rows = []
    for label in ("A", "B"):
        df = E.build("annual", v)
        for q in [(0.02, 0.98), (0.05, 0.95), (0.10, 0.90), (0.20, 0.80)]:
            for sm in (0.25, 0.5, 1.0):
                df["tmp"] = envelope_oof(df, label, q, sm)
                rows.append({"analysis": "envelope band/slack", "label": label,
                             "setting": f"q={q[0]:.2f}-{q[1]:.2f}, slack={sm}",
                             **score(df, "tmp", label, "envelope")})
        df["tmp"] = envelope_oof(df, label, variant="per_crop")
        rows.append({"analysis": "envelope variant", "label": label,
                     "setting": "per-crop weights", **score(df, "tmp", label, "envelope")})
        for bins in (4, 8, 12, 16):
            for alpha in (0.5, 1.0, 2.0):
                df["tmp"] = ratio_oof(df, label, bins, alpha)
                rows.append({"analysis": "profile bins/smoothing", "label": label,
                             "setting": f"bins={bins}, alpha={alpha}",
                             **score(df, "tmp", label, "profiles")})
        print("done band/slack/variant/profiles", label)
    pd.DataFrame(rows).to_csv(RESULTS / "sensitivity_envelope.csv", index=False)

    # (c) ground-truth thresholds — recompute labels, re-run the key models
    apy = L.load()
    keys = ["state", "district"]
    yr = L.yearly(apy, keys)
    rows = []
    for grown in (250, 500, 1000):
        for share in (0.01, 0.02, 0.05):
            L.GROWN_HA, L.SHARE_MIN = grown, share
            lab = L.labels(yr, keys)
            df = E.build("annual", v, labels=lab)
            for label in ("A", "B"):
                oof, _ = E.cross_val(df, label, "annual", "loso",
                                     only=["popularity", "envelope", "ratio", "gbm_rich"])
                for c in oof:
                    df[c] = oof[c]
                for col in ("rule_annual", "rule_season_mean", "popularity", "envelope", "ratio",
                            "gbm_rich"):
                    rows.append({"grown_ha": grown, "share_min": share, "label": label,
                                 **E.summary_row(E.MODEL_NAMES[col], E.evaluate(df, col, label))})
            print("done thresholds", grown, share, flush=True)
    L.GROWN_HA, L.SHARE_MIN = 500, 0.02
    pd.DataFrame(rows).to_csv(RESULTS / "sensitivity_labels.csv", index=False)


if __name__ == "__main__":
    main()

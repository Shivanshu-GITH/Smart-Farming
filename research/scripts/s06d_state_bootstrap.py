"""Step 6d — uncertainty that respects spatial dependence, and stable districts.

(a) The bootstrap in s06 resamples districts, which treats them as independent;
    districts in one state are not. Here whole states are resampled (a cluster
    bootstrap) for each model's mean NDCG@5 and for the key paired differences.
(b) District boundaries changed during 2013-14..2022-23 (new districts in
    Telangana, Andhra Pradesh and elsewhere). Scores are recomputed on the
    districts recorded in all ten years, whose territory is most likely stable.
Inputs: results/per_unit_ndcg_{setting}.csv (leave-one-state-out, from s06).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import s05_labels as L
from common import RESULTS

BOOT = 2000
MODELS = {"rule_annual": "Rules, deployed", "rule_season_mean": "Rules, seasonal Tmean",
          "popularity": "Popularity", "envelope": "Range envelopes", "ratio": "Profiles (ours)",
          "gbm_rich": "GBM, rich"}
PAIRS = [("rule_annual", "ratio"), ("popularity", "ratio"), ("envelope", "ratio"), ("ratio", "gbm_rich")]


def cluster_boot(per: pd.DataFrame, cols: list[str], rng) -> np.ndarray:
    """(BOOT, len(cols)) unit-weighted means over resampled states."""
    states = per.state.unique()
    sums = per.groupby("state")[cols].sum().loc[states].to_numpy()
    counts = per.groupby("state").size().loc[states].to_numpy()
    idx = rng.integers(0, len(states), size=(BOOT, len(states)))
    return sums[idx].sum(axis=1) / counts[idx].sum(axis=1)[:, None]


def main() -> None:
    apy = L.load()
    years = apy.groupby(["state", "district"]).yr.nunique()
    stable = {f"{s}|{d}" for (s, d), n in years.items() if n == 10}
    rows = []
    for setting in ("annual_A", "annual_B", "season_A", "season_B"):
        per = pd.read_csv(RESULTS / f"per_unit_ndcg_{setting}.csv")
        per["state"] = per.unit_id.str.split("|").str[0]
        per["district_key"] = per.unit_id.str.split("|").str[:2].str.join("|")
        cols = list(MODELS)
        rng = np.random.default_rng(42)
        boots = cluster_boot(per, cols, rng)
        diffs = {f"{a}->{b}": per[b] - per[a] for a, b in PAIRS}
        dper = pd.DataFrame(diffs).assign(state=per.state)
        dboot = cluster_boot(dper, list(diffs), np.random.default_rng(43))
        st = per[per.district_key.isin(stable)]
        for j, c in enumerate(cols):
            lo, hi = np.percentile(boots[:, j], [2.5, 97.5])
            rows.append({"setting": setting, "quantity": MODELS[c], "mean": per[c].mean(),
                         "state_boot_lo": lo, "state_boot_hi": hi,
                         "stable_districts_mean": st[c].mean(), "n_units": len(per),
                         "n_units_stable": len(st), "n_states": per.state.nunique()})
        for j, k in enumerate(diffs):
            lo, hi = np.percentile(dboot[:, j], [2.5, 97.5])
            a, b = k.split("->")
            rows.append({"setting": setting, "quantity": f"{MODELS[b]} minus {MODELS[a]}",
                         "mean": diffs[k].mean(), "state_boot_lo": lo, "state_boot_hi": hi,
                         "stable_districts_mean": (st[b] - st[a]).mean(), "n_units": len(per),
                         "n_units_stable": len(st), "n_states": per.state.nunique()})
    out = pd.DataFrame(rows)
    out.to_csv(RESULTS / "state_bootstrap.csv", index=False)
    print(out.round(3).to_string(index=False))


if __name__ == "__main__":
    main()

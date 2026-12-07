"""Step 6c — nested leave-one-state-out: model selection without test leakage.

The design of the proposed model (range envelopes vs calibrated profiles, and
the number of bins) was chosen by looking at leave-one-state-out results on
the district / label-A setting. That makes those results optimistic. Here the
choice is made inside each outer fold: for every held-out state, an inner
leave-one-state-out over the remaining states picks the candidate with the
best mean NDCG@5, the winner is refitted on all remaining states, and it is
scored once on the held-out state.

Candidates: range envelopes + prior; calibrated profiles + prior with
4, 8, 12 or 16 bins (Laplace alpha = 1). Selection metric: NDCG@5 with one
fixed tie-break seed (the reported score uses the usual 10 seeds).
"""
from __future__ import annotations

import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

import s06_evaluate as E
from common import RESULTS

CANDIDATES = ["envelope", "profiles_4", "profiles_8", "profiles_12", "profiles_16"]
SETTINGS = [("annual", "A"), ("season", "A"), ("annual", "B"), ("season", "B")]


def _scores(cand: str, dtr: pd.DataFrame, dte: pd.DataFrame, label: str) -> np.ndarray:
    y = dtr[f"rel_{label}"].astype(int).to_numpy()
    env = E.fit_envelopes(dtr, label)
    if cand == "envelope":
        Ftr, Fte = E.envelope_features(dtr, env), E.envelope_features(dte, env)
    else:
        E.RATIO_BINS = int(cand.split("_")[1])
        rat = E.fit_ratios(dtr, label)
        Ftr, Fte = E.ratio_features(dtr, rat, env), E.ratio_features(dte, rat, env)
    return LogisticRegression(C=1.0, max_iter=2000).fit(Ftr, y).decision_function(Fte)


def _ndcg(df: pd.DataFrame, s: np.ndarray, label: str) -> float:
    """Mean NDCG@5 over units with a relevant crop, one tie-break seed."""
    d = df.assign(_s=s)
    rng = np.random.default_rng(0)
    vals = []
    for _, g in d.groupby("unit_id", sort=False):
        rel = g[f"rel_{label}"].to_numpy().astype(float)
        if rel.sum() == 0:
            continue
        vals.append(E.unit_metrics(g._s.to_numpy(), rel, g[f"gain_{label}"].to_numpy(float), rng)[2])
    return float(np.mean(vals))


def outer_fold(args):
    unit, label, state = args
    df = E.build(unit, "sgreg")
    tr, te = df[df.state != state], df[df.state == state]
    inner = {c: [] for c in CANDIDATES}
    for s in tr.state.unique():
        itr, ite = tr[tr.state != s], tr[tr.state == s]
        if itr[f"rel_{label}"].nunique() < 2 or ite[f"rel_{label}"].sum() == 0:
            continue
        for c in CANDIDATES:
            inner[c].append((ite, _scores(c, itr, ite, label)))
    # pool the inner folds' units before averaging, as the outer evaluation does
    mean = {}
    for c, parts in inner.items():
        pooled = pd.concat([p[0].assign(_s=p[1]) for p in parts])
        mean[c] = _ndcg(pooled.drop(columns="_s"), pooled._s.to_numpy(), label)
    best = max(CANDIDATES, key=lambda c: mean[c])
    return state, best, te.index.to_numpy(), _scores(best, tr, te, label)


def main() -> None:
    workers = int(os.environ.get("WORKERS", max(1, (os.cpu_count() or 2) - 1)))
    rows, picks = [], []
    for unit, label in SETTINGS:
        df = E.build(unit, "sgreg")
        tasks = [(unit, label, s) for s in df.state.unique()
                 if df[df.state == s][f"rel_{label}"].sum() > 0]
        df["nested"] = np.nan
        chosen = {}
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for state, best, idx, s in pool.map(outer_fold, tasks):
                df.loc[idx, "nested"] = s
                chosen[state] = best
        E.MODEL_NAMES["nested"] = "Nested selection (profiles or envelopes)"
        r = E.summary_row("Nested selection", E.evaluate(df, "nested", label))
        c = Counter(chosen.values())
        rows.append({"setting": f"{unit}_{label}", **r,
                     **{f"chosen_{k}": c.get(k, 0) for k in CANDIDATES}})
        picks += [{"setting": f"{unit}_{label}", "state": s, "chosen": b} for s, b in chosen.items()]
        print(f"{unit}_{label}: nested NDCG@5 {r['NDCG@5']:.3f} [{r['NDCG@5_lo']:.3f}, "
              f"{r['NDCG@5_hi']:.3f}]  choices {dict(c)}", flush=True)
    pd.DataFrame(rows).to_csv(RESULTS / "nested_selection.csv", index=False)
    pd.DataFrame(picks).to_csv(RESULTS / "nested_selection_choices.csv", index=False)


if __name__ == "__main__":
    main()

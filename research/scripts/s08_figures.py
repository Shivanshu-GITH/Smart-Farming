"""Step 8 — figures for the paper (PNG 300 dpi + PDF), from results/*.csv.

  fig1_study_area         district centroids, coloured by #crops grown at scale
  fig2_model_comparison   NDCG@5 / MAP with 95% bootstrap CIs, all settings
  fig3_per_crop_recall    per-crop recall@5: deployed vs corrected vs ranges vs profiles vs GBM
  fig4_wheat_envelope     the temperature mismatch, illustrated on wheat
  fig5_spatial_gain       per-district NDCG@5 gain of the proposed model over deployed
  fig6_cv_protocol        random vs leave-one-state-out validation
"""
from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import s06_evaluate as E  # noqa: E402
from common import FIGURES, PROCESSED, RESULTS  # noqa: E402

plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                     "savefig.bbox": "tight", "font.family": "DejaVu Sans"})
SETTINGS = {"annual_A": "District · grown at scale (A)", "annual_B": "District · grows well (B)",
            "season_A": "District×season · A", "season_B": "District×season · B"}
KEY_MODELS = [E.MODEL_NAMES[m] for m in (
    "random", "popularity", "rule_annual", "rule_season", "rule_season_mean", "rule_learned",
    "envelope", "ratio_noprior", "ratio", "rf_basic", "gbm_basic", "gbm_rich", "gbm_hybrid")]
PROPOSED = E.MODEL_NAMES["ratio"]


def save(fig, name):
    for ext in ("png", "pdf"):
        fig.savefig(FIGURES / f"{name}.{ext}", dpi=300)
    plt.close(fig)
    print("wrote", name)


def district_xy() -> pd.DataFrame:
    d = pd.read_csv(PROCESSED / "districts.csv")
    d["unit_id"] = d.state + "|" + d.district
    return d


def fig1():
    lab = pd.read_csv(PROCESSED / "labels_annual.csv")
    n = lab.groupby(["state", "district"]).rel_A.sum().rename("n").reset_index()
    d = district_xy().merge(n, on=["state", "district"])
    fig, ax = plt.subplots(figsize=(4.2, 4.6))
    sc = ax.scatter(d.lon, d.lat, c=d.n, s=7, cmap="viridis")
    fig.colorbar(sc, ax=ax, shrink=0.7, label="crops grown at scale (of 17)")
    ax.set_aspect("equal")
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    # ax.set_title(f"{len(d)} districts (APY 2013–14 to 2022–23)")
    save(fig, "fig1_study_area")


def fig2():
    fig, axes = plt.subplots(1, 4, figsize=(13, 4.2), sharey=True)
    for ax, (key, title) in zip(axes, SETTINGS.items()):
        t = pd.read_csv(RESULTS / f"models_{key}.csv").set_index("model").loc[KEY_MODELS]
        y = np.arange(len(t))
        col = ["#d62728" if m == PROPOSED else ("#7f7f7f" if "Expert" in m else "#1f77b4")
               for m in t.index]
        ax.barh(y, t["NDCG@5"], color=col,
                xerr=[t["NDCG@5"] - t["NDCG@5_lo"], t["NDCG@5_hi"] - t["NDCG@5"]], capsize=2)
        ax.set_yticks(y, t.index)
        ax.invert_yaxis()
        ax.set_xlim(0, 1)
        ax.set_title(title)
        ax.set_xlabel("NDCG@5 (95% CI)")
    save(fig, "fig2_model_comparison")


def fig3():
    t = pd.read_csv(RESULTS / "per_crop_annual_A.csv").sort_values("n_relevant_units")
    models = [E.MODEL_NAMES[m] for m in ("rule_annual", "rule_season_mean", "envelope", "ratio", "gbm_rich")]
    colors = ["#7f7f7f", "#bcbd22", "#ff9896", "#d62728", "#1f77b4"]
    fig, ax = plt.subplots(figsize=(6, 7))
    y = np.arange(len(t))
    h = 0.16
    for i, (m, c) in enumerate(zip(models, colors)):
        ax.barh(y + (i - 2) * h, t[m], height=h, color=c, label=m)
    ax.set_yticks(y, [f"{c} (n={n})" for c, n in zip(t.crop, t.n_relevant_units)])
    ax.set_xlabel("recall@5 — share of districts growing the crop at scale\n"
                  "where the model ranks it in its top 5")
    ax.legend(loc="lower right", fontsize=7)
    save(fig, "fig3_per_crop_recall")


def fig4():
    df = E.build("annual", "sgreg")
    wheat = df[(df.crop == "wheat")]
    fig, axes = plt.subplots(1, 2, figsize=(7, 2.6), sharey=True)
    for ax, (col, xl) in zip(axes, [
            ("tmax_annual", "(a) annual mean daily maximum (°C), the deployed input"),
            ("tmean_rabi", "(b) Rabi-season mean daily mean (°C)")]):
        bins = np.linspace(8, 40, 33)
        ax.hist(wheat[wheat.rel_A].loc[:, col], bins=bins, alpha=.75, label="grows wheat at scale")
        ax.hist(wheat[~wheat.rel_A].loc[:, col], bins=bins, alpha=.5, label="other districts")
        ax.axvspan(*E.CROPS["wheat"]["temp_c"], color="grey", alpha=.18,
                   label="knowledge-base range (10–25 °C)")
        ax.set_xlabel(xl, fontsize=8)
    axes[0].set_ylabel("districts")
    axes[1].legend(fontsize=7, frameon=False)
    save(fig, "fig4_wheat_envelope")


def fig5():
    pu = pd.read_csv(RESULTS / "per_unit_ndcg_annual_A.csv").merge(district_xy(), on="unit_id")
    gain = pu.ratio - pu.rule_annual
    fig, ax = plt.subplots(figsize=(4.4, 4.6))
    lim = np.nanpercentile(np.abs(gain), 95)
    sc = ax.scatter(pu.lon, pu.lat, c=gain, s=7, cmap="RdBu", vmin=-lim, vmax=lim)
    fig.colorbar(sc, ax=ax, shrink=0.7, label="NDCG@5: proposed − deployed")
    ax.set_aspect("equal")
    # ax.set_title(f"improves {int((gain > 0).sum())} / worsens {int((gain < 0).sum())} districts")
    save(fig, "fig5_spatial_gain")


def fig6():
    t = pd.read_csv(RESULTS / "cv_protocol_annual_A.csv")
    fig, ax = plt.subplots(figsize=(4.5, 2.6))
    for i, (m, g) in enumerate(t.groupby("model", sort=False)):
        g = g.set_index("cv")
        ax.bar(np.arange(2) + i * 0.38, g.loc[["leave-one-state-out", "random 5-fold"], "NDCG@5"],
               width=0.36, label=m)
    ax.set_xticks(np.arange(2) + 0.19, ["leave-one-state-out", "random 5-fold"])
    ax.set_ylabel("NDCG@5")
    ax.set_ylim(0.5, 1)
    ax.legend(fontsize=7)
    save(fig, "fig6_cv_protocol")


def main() -> None:
    for f in (fig1, fig2, fig3, fig4, fig5, fig6):
        try:
            f()
        except FileNotFoundError as exc:
            print(f"skip {f.__name__}: {exc}")


if __name__ == "__main__":
    main()

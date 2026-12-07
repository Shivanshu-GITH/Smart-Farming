"""Step 6 — evaluate crop recommenders against the APY ground truth.

Research questions
  RQ1  How well does the deployed, rule-based recommender match what actually
       grows (A) and grows well (B) in Indian districts?
  RQ2  Does season-aware feature construction (temperature taken over each
       crop's own growing months instead of the annual mean) improve it?
  RQ3  How do learned models (learned rule weights, random forest, gradient
       boosting) and a knowledge-guided hybrid compare, under spatial
       (leave-one-state-out) validation?
  RQ4  How much does soil information — and the regional soil fallback —
       contribute?

Every unit (district, or district x season) ranks the same 17 candidate crops.
Rule models are not trained; learned models use leave-one-state-out CV, so a
state's districts are never seen during training. Ties are broken randomly
(seeded) and averaged over TIE_SEEDS draws.
"""
from __future__ import annotations

import json
import math
import sys
import warnings

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import KFold

from common import PROCESSED, RESULTS
from app.agronomy.catalogue import all_crops
from app.agronomy.recommend import _range_score, score_crop
from app.land_intel.regional_soil import regional_soil_estimate

warnings.filterwarnings("ignore", category=UserWarning)

CROPS = {c["id"]: c for c in all_crops()}
HAND_W = np.array([0.25, 0.20, 0.20, 0.15, 0.20])   # ph, rain, temp, texture, season
COMP = ["c_ph", "c_rain", "c_temp", "c_tex", "c_season"]
SEASON_MONTHS = {"Kharif (monsoon)": [6, 7, 8, 9, 10],
                 "Rabi (winter)": [11, 12, 1, 2, 3],
                 "Zaid (summer)": [4, 5]}
APY_SEASON = {"Kharif": "Kharif (monsoon)", "Rabi": "Rabi (winter)"}
TEXTURES = ["Clay", "Clay loam", "Loam / Silt loam", "Sandy", "Sandy loam"]
K = 5
TIE_SEEDS = 10
BOOT = 1000


# ---------------------------------------------------------------- features --

def nn(v):
    """NaN -> None: the production scorer treats None as 'unknown' (neutral)."""
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


def components(crop: dict, ph, texture, rain, tmax, season) -> np.ndarray:
    """The five sub-scores of app.agronomy.recommend.score_crop."""
    ph, texture, rain, tmax = nn(ph), nn(texture), nn(rain), nn(tmax)
    return np.array([
        _range_score(ph, crop["ph"][0], crop["ph"][1], slack=1.5),
        _range_score(rain, crop["rainfall_mm"][0], crop["rainfall_mm"][1], slack=600),
        _range_score(tmax, crop["temp_c"][0], crop["temp_c"][1], slack=8),
        1.0 if not texture else (1.0 if texture in crop["textures"] else 0.4),
        1.0 if not season else (1.0 if season in crop["seasons"] else 0.3),
    ])


def check_decomposition() -> None:
    """Guard: our decomposition must reproduce the production score exactly."""
    rng = np.random.default_rng(0)
    for _ in range(300):
        c = CROPS[rng.choice(list(CROPS))]
        args = dict(ph=float(rng.uniform(4, 9)), texture=str(rng.choice(TEXTURES)),
                    rainfall=float(rng.uniform(100, 3000)), temp_max=float(rng.uniform(5, 45)),
                    season=str(rng.choice(list(SEASON_MONTHS))))
        ours = float(components(c, args["ph"], args["texture"], args["rainfall"],
                                args["temp_max"], args["season"]) @ HAND_W)
        assert abs(round(ours, 3) - score_crop(c, **args)["score"]) < 1e-9, (c["id"], args)


def climate_table() -> pd.DataFrame:
    cl = pd.read_csv(PROCESSED / "climate.csv")
    t = [f"tmax_m{m}" for m in range(1, 13)]
    r = [f"rain_m{m}" for m in range(1, 13)]
    cl["rain_annual"] = cl[r].sum(axis=1)
    cl["tmax_annual"] = cl[t].mean(axis=1)
    for s, months in SEASON_MONTHS.items():
        key = s.split()[0].lower()
        cl["tmax_" + key] = cl[[f"tmax_m{m}" for m in months]].mean(axis=1)
        cl["tmean_" + key] = cl[[f"tmean_m{m}" for m in months]].mean(axis=1)
    return cl


def season_key(season: str) -> str:
    return season.split()[0].lower()


def soil_table() -> pd.DataFrame:
    """Soil per district under each soil-source variant.

    Starts from every located district; districts not (yet) in soil.csv get the
    regional estimate computed here and no SoilGrids values.
    """
    base = pd.read_csv(PROCESSED / "districts.csv")[["state", "district", "lat", "lon"]]
    f = PROCESSED / "soil.csv"
    soil = base.merge(pd.read_csv(f), on=["state", "district"], how="left") if f.exists() else base
    for col in ("sg_ok", "sg_ph", "sg_texture", "sg_sand", "sg_clay", "sg_soc", "sg_cec",
                "reg_ph", "reg_texture"):
        if col not in soil:
            soil[col] = np.nan
    todo = soil.reg_ph.isna()
    for i in soil.index[todo]:
        est = regional_soil_estimate(soil.at[i, "lat"], soil.at[i, "lon"]) or {}
        soil.at[i, "reg_ph"] = est.get("ph", np.nan)
        soil.at[i, "reg_texture"] = est.get("texture_class", np.nan)
    have_sg = soil["sg_ok"].astype("boolean").fillna(False).astype(bool)
    soil["ph_sg"] = soil.sg_ph.where(have_sg)
    soil["tex_sg"] = soil.sg_texture.where(have_sg)
    soil["ph_reg"], soil["tex_reg"] = soil.reg_ph, soil.reg_texture
    soil["ph_sgreg"] = soil.ph_sg.fillna(soil.reg_ph)       # = deployed behaviour
    soil["tex_sgreg"] = soil.tex_sg.fillna(soil.reg_texture)
    soil["ph_none"], soil["tex_none"] = np.nan, np.nan
    return soil


def build(unit: str, soil_variant: str, labels: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per unit x crop with labels, rule scores, components, ML features."""
    lab = pd.read_csv(PROCESSED / f"labels_{unit}.csv") if labels is None else labels
    keys = ["state", "district"] + (["season"] if unit == "season" else [])
    df = (lab.merge(climate_table(), on=["state", "district"], how="inner")
             .merge(soil_table(), on=["state", "district"], how="inner"))
    df["unit_id"] = df[keys].astype(str).agg("|".join, axis=1)
    df["ph"], df["texture"] = df["ph_" + soil_variant], df["tex_" + soil_variant]

    # Three temperature constructions fed to the same expert knowledge base:
    #   annual     — mean daily max over the whole year (what production does)
    #   season_max — mean daily max over the crop's growing months
    #   season_mean— mean daily *mean* over the growing months (the statistic
    #                the database's temp_c ranges are written in)
    sets = {"annual": [], "season_max": [], "season_mean": []}
    for r in df.itertuples(index=False):
        crop = CROPS[r.crop]
        seasons = [APY_SEASON[r.season]] if unit == "season" else crop["seasons"]

        def best(temp_of):
            # A crop suits a unit if it suits it in at least one of its seasons.
            return max((components(crop, r.ph, r.texture, r.rain_annual, temp_of(s), s)
                        for s in seasons), key=lambda c: c @ HAND_W)

        sets["annual"].append(best(lambda s: r.tmax_annual))
        sets["season_max"].append(best(lambda s: getattr(r, "tmax_" + season_key(s))))
        sets["season_mean"].append(best(lambda s: getattr(r, "tmean_" + season_key(s))))
    ca, cs, cm = (np.vstack(sets[k]) for k in ("annual", "season_max", "season_mean"))
    df["rule_annual"] = ca @ HAND_W
    df["rule_season"] = cs @ HAND_W
    df["rule_season_mean"] = cm @ HAND_W
    for i, name in enumerate(COMP):
        df[name] = cm[:, i]   # components of the semantically-correct variant
    return df


# ------------------------------------------------------------------ metrics --

def unit_metrics(score: np.ndarray, rel: np.ndarray, gain: np.ndarray, rng) -> np.ndarray:
    """P@3, R@5, NDCG@5, AP for one unit (random tie-breaking)."""
    order = np.lexsort((rng.random(len(score)), -score))
    r, g = rel[order], gain[order]
    n_rel = rel.sum()
    p3 = r[:3].mean()
    r5 = r[:K].sum() / n_rel
    disc = 1.0 / np.log2(np.arange(2, K + 2))
    ideal = np.sort(gain)[::-1][:K]
    ndcg = (g[:K] * disc[:len(g[:K])]).sum() / max((ideal * disc[:len(ideal)]).sum(), 1e-12)
    hits = np.cumsum(r)
    ap = (hits / np.arange(1, len(r) + 1))[r.astype(bool)].sum() / n_rel
    return np.array([p3, r5, ndcg, ap])


METRICS = ["P@3", "R@5", "NDCG@5", "MAP"]


def evaluate(df: pd.DataFrame, col: str, label: str) -> pd.DataFrame:
    """Per-unit metrics for a score column, averaged over tie-break seeds."""
    rel_c, gain_c = f"rel_{label}", f"gain_{label}"
    out = []
    for uid, g in df.groupby("unit_id", sort=False):
        rel = g[rel_c].to_numpy().astype(float)
        if rel.sum() == 0:
            continue
        gain = g[gain_c].to_numpy().astype(float)
        s = g[col].to_numpy().astype(float)
        m = np.mean([unit_metrics(s, rel, gain, np.random.default_rng(seed))
                     for seed in range(TIE_SEEDS)], axis=0)
        out.append([uid, g.state.iat[0], *m])
    return pd.DataFrame(out, columns=["unit_id", "state", *METRICS])


def summary_row(name: str, per: pd.DataFrame) -> dict:
    rng = np.random.default_rng(42)
    row = {"model": name, "n_units": len(per)}
    vals = per[METRICS].to_numpy()
    idx = rng.integers(0, len(vals), size=(BOOT, len(vals)))
    boots = vals[idx].mean(axis=1)
    for j, m in enumerate(METRICS):
        row[m] = vals[:, j].mean()
        row[m + "_lo"], row[m + "_hi"] = np.percentile(boots[:, j], [2.5, 97.5])
    return row


# --------------------------------------------- range envelopes (first version) --
#
# Keeps the expert system's structure — per-crop suitability ranges, a
# trapezoid score per factor, a weighted sum — but *learns* the ranges from
# where each crop actually grows, and adds a prevalence prior. The fitted model
# is a readable table (one range per crop per factor) plus a few weights.

ENV_VARS = ["ph", "rain_annual", "tmean_kharif", "tmean_rabi", "tmean_zaid"]
ENV_Q = (0.05, 0.95)
ENV_MIN_SUPPORT = 5


def _trapezoid(x: np.ndarray, lo: float, hi: float, slack: float) -> np.ndarray:
    dist = np.where(x < lo, lo - x, np.where(x > hi, x - hi, 0.0))
    s = np.clip(1.0 - dist / slack, 0.0, 1.0)
    return np.where(np.isnan(x), 0.5, s)   # unknown -> neutral


def fit_envelopes(train: pd.DataFrame, label: str) -> dict:
    """Per-crop ranges from the training units where the crop is relevant.

    The prevalence prior is per crop, and additionally per (crop, season) when
    the units are district x season — so the model knows wheat is a Rabi crop.
    """
    n_units = train.unit_id.nunique()
    seasonal = "season" in train.columns
    env = {}
    for crop, g in train.groupby("crop"):
        R = g[g[f"rel_{label}"].astype(bool)]
        e: dict = {"n_support": int(len(R)),
                   "log_prior": float(np.log((len(R) + 1) / (n_units + len(CROPS))))}
        if seasonal:
            e["log_prior_season"] = {
                s: float(np.log((int(R[R.season == s].shape[0]) + 1)
                                / (train[train.season == s].unit_id.nunique() + len(CROPS))))
                for s in train.season.dropna().unique()}
        for v in ENV_VARS:
            x = R[v].dropna().to_numpy(float)
            if len(x) >= ENV_MIN_SUPPORT:
                lo, hi = np.quantile(x, ENV_Q)
                e[v] = (float(lo), float(hi), float(max(hi - lo, 1e-6) * 0.5))
            else:
                e[v] = None
        tex = R.texture.dropna()
        e["textures"] = (sorted(tex.value_counts(normalize=True)[lambda s: s >= 0.10].index)
                         if len(tex) >= ENV_MIN_SUPPORT else None)
        env[crop] = e
    return env


ENV_FEATURES = ["pH", "annual rainfall", "growing-season Tmean", "texture", "log prior"]
_SEASON_TEMP = {"Kharif": "tmean_kharif", "Rabi": "tmean_rabi", "Zaid": "tmean_zaid"}
_DB_SEASON_KEY = {"Kharif (monsoon)": "Kharif", "Rabi (winter)": "Rabi", "Zaid (summer)": "Zaid"}
PRIOR_M = 5.0  # shrinkage of a state's crop rate toward the national rate (pseudo-units)


def regional_priors(train: pd.DataFrame, label: str) -> dict:
    """Smoothed log P(relevant | state, crop[, season]), shrunk to the national rate.

    p = (relevant units in state + M * national rate) / (state units + M)
    Only used in the known-region scenario, where a farmer's state is known and
    the state's other districts are in the training data.
    """
    rel = f"rel_{label}"
    nat_keys = ["crop"] + (["season"] if "season" in train.columns else [])
    keys = ["state"] + nat_keys
    nat = train.groupby(nat_keys)[rel].mean().rename("nat")
    g = train.groupby(keys)[rel].agg(["sum", "count"]).reset_index().merge(
        nat.reset_index(), on=nat_keys)
    p = (g["sum"] + PRIOR_M * g["nat"]) / (g["count"] + PRIOR_M)
    g["lp"] = np.log(np.clip(p, 1e-4, None))
    return {tuple(r[:-1]): r[-1] for r in g[keys + ["lp"]].itertuples(index=False)}


def envelope_features(df: pd.DataFrame, env: dict, priors: dict | None = None) -> np.ndarray:
    """[pH, rainfall, growing-season temperature, texture, log prior] per row.

    Same factors as the expert rules. Temperature is the mean over the crop's
    growing season: the unit's season for district x season units, otherwise
    the best of the crop's own seasons (a crop suits a district if it suits it
    in at least one of its seasons). Unknown inputs score a neutral 0.5.
    `priors` (state-level, see regional_priors) overrides the national prior.
    """
    F = np.full((len(df), len(ENV_FEATURES)), 0.5)
    seasonal = "season" in df.columns
    pos = {c: np.where(df.crop.to_numpy() == c)[0] for c in df.crop.unique()}
    for crop, idx in pos.items():
        e = env.get(crop)
        if e is None:
            F[idx, -1] = np.log(1 / (len(CROPS) + 1))
            continue
        sub = df.iloc[idx]
        for j, v in ((0, "ph"), (1, "rain_annual")):
            if e[v] is not None:
                F[idx, j] = _trapezoid(sub[v].to_numpy(float), *e[v])
        temps = {k: (_trapezoid(sub[v].to_numpy(float), *e[v]) if e[v] is not None
                     else np.full(len(idx), 0.5))
                 for k, v in _SEASON_TEMP.items()}
        if seasonal:
            s = sub.season.to_numpy(object)
            F[idx, 2] = np.select([s == k for k in temps], list(temps.values()), 0.5)
        else:
            own = [_DB_SEASON_KEY[x] for x in CROPS[crop]["seasons"]]
            F[idx, 2] = np.max([temps[k] for k in own], axis=0)
        if e["textures"] is not None:
            t = sub.texture.to_numpy(object)
            F[idx, 3] = np.where(pd.isna(t), 0.5, np.isin(t, e["textures"]).astype(float) * 0.6 + 0.4)
        if "log_prior_season" in e and seasonal:
            nat = sub.season.map(e["log_prior_season"]).fillna(e["log_prior"]).to_numpy(float)
        else:
            nat = np.full(len(idx), e["log_prior"])
        if priors is not None:
            k = (list(zip(sub.state, [crop] * len(idx), sub.season)) if seasonal
                 else list(zip(sub.state, [crop] * len(idx))))
            nat = np.array([priors.get(kk, n) for kk, n in zip(k, nat)])
        F[idx, 4] = nat
    return F


# ------------------------------------------ calibrated profiles (proposed) --
#
# The range envelopes above score a factor 1.0 anywhere inside a crop's
# growing range. Crops grown almost everywhere (paddy, maize) get ranges that
# cover almost every district, so the prevalence prior decides the ranking and
# regional crops (bajra, groundnut, soybean) are never ranked in a top 5.
# Profiles replace each range score with a log likelihood ratio,
#   log P(value bin | crop grown at scale) - log P(value bin | any unit),
# i.e. "how much more common is this crop where conditions look like this".
# A crop grown everywhere gets ~0 from every factor; a regional crop gets a
# large positive score inside its niche. With the log prior this is naive Bayes,
# with the logistic weights correcting for correlated factors.

RATIO_BINS = 8      # quantile bins per numeric factor (edges from all training units)
RATIO_ALPHA = 1.0   # Laplace pseudo-count per bin
RATIO_FEATURES = ["pH", "annual rainfall", "growing-season Tmean", "texture", "log prior"]


def fit_ratios(train: pd.DataFrame, label: str) -> dict:
    """Shared bin edges per factor and per-crop log likelihood-ratio tables."""
    rel = train[f"rel_{label}"].astype(bool).to_numpy()
    units = train.drop_duplicates("unit_id")
    q = np.linspace(0, 1, RATIO_BINS + 1)[1:-1]
    # no data for a factor (soil ablation "none") -> one bin -> ratio 0 everywhere
    edges = {v: (np.unique(np.quantile(units[v].dropna(), q)) if units[v].notna().any()
                 else np.array([])) for v in ENV_VARS}

    def dist(x: np.ndarray, v: str) -> np.ndarray:
        n = np.bincount(np.searchsorted(edges[v], x, side="right"),
                        minlength=len(edges[v]) + 1) + RATIO_ALPHA
        return n / n.sum()

    base = {v: dist(units[v].dropna().to_numpy(float), v) for v in ENV_VARS}
    tex_all = units.texture.value_counts().reindex(TEXTURES).fillna(0).to_numpy() + RATIO_ALPHA
    crops = {}
    for crop, g in train.groupby("crop"):
        R = g[rel[train.crop.to_numpy() == crop]]
        t = {v: np.log(dist(R[v].dropna().to_numpy(float), v)) - np.log(base[v])
             for v in ENV_VARS}
        tex = R.texture.value_counts().reindex(TEXTURES).fillna(0).to_numpy() + RATIO_ALPHA
        t["texture"] = dict(zip(TEXTURES, np.log(tex / tex.sum()) - np.log(tex_all / tex_all.sum())))
        crops[crop] = t
    return {"edges": edges, "crops": crops}


def ratio_features(df: pd.DataFrame, ratios: dict, env: dict,
                   priors: dict | None = None) -> np.ndarray:
    """[pH, rainfall, growing-season temperature, texture, log prior] as log ratios.

    Temperature follows the envelope model (the unit's season, or the best of
    the crop's own seasons). Unknown inputs contribute 0 (no evidence). The
    prior column is the envelope model's (national, or state when `priors`).
    """
    F = np.zeros((len(df), len(RATIO_FEATURES)))
    F[:, 4] = envelope_features(df, env, priors)[:, 4]
    edges = ratios["edges"]
    seasonal = "season" in df.columns
    for crop in df.crop.unique():
        idx = np.where(df.crop.to_numpy() == crop)[0]
        t = ratios["crops"].get(crop)
        if t is None:
            continue
        sub = df.iloc[idx]

        def look(v: str) -> np.ndarray:
            x = sub[v].to_numpy(float)
            r = t[v][np.searchsorted(edges[v], np.nan_to_num(x), side="right")]
            return np.where(np.isnan(x), 0.0, r)

        F[idx, 0], F[idx, 1] = look("ph"), look("rain_annual")
        temps = {k: look(v) for k, v in _SEASON_TEMP.items()}
        if seasonal:
            s = sub.season.to_numpy(object)
            F[idx, 2] = np.select([s == k for k in temps], list(temps.values()), 0.0)
        else:
            own = [_DB_SEASON_KEY[x] for x in CROPS[crop]["seasons"]]
            F[idx, 2] = np.max([temps[k] for k in own], axis=0)
        F[idx, 3] = [t["texture"].get(x, 0.0) if isinstance(x, str) else 0.0
                     for x in sub.texture]
    return F


# ------------------------------------------------------------------- models --

def ml_frames(df: pd.DataFrame, feature_set: str, unit: str):
    base = ENV_VARS                           # identical inputs to the envelope model
    rich = (base + [f"tmax_m{m}" for m in range(1, 13)] + [f"tmean_m{m}" for m in range(1, 13)]
            + [f"rain_m{m}" for m in range(1, 13)] + ["sg_sand", "sg_clay", "sg_soc", "sg_cec"])
    num = {"basic": base, "rich": rich, "rich_state": rich,
           "hybrid": rich + COMP + ["rule_season_mean"]}[feature_set]
    X = df[num].astype(float).copy()
    X["crop"] = pd.Categorical(df.crop, categories=sorted(CROPS))
    X["texture"] = pd.Categorical(df.texture, categories=TEXTURES)
    if unit == "season":
        X["season"] = pd.Categorical(df.season, categories=["Kharif", "Rabi"])
    if feature_set == "rich_state":
        X["state"] = pd.Categorical(df.state, categories=sorted(df.state.unique()))
    return X


def fit_predict(kind: str, Xtr, ytr, Xte) -> np.ndarray:
    if kind == "gbm":
        m = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05,
                                           max_leaf_nodes=31, l2_regularization=1.0,
                                           categorical_features="from_dtype", random_state=0)
        return m.fit(Xtr, ytr).predict_proba(Xte)[:, 1]
    # random forest: one-hot categoricals, sentinel for missing numerics
    Xall = pd.get_dummies(pd.concat([Xtr, Xte]), dtype=float).fillna(-1.0)
    Xa, Xb = Xall.iloc[:len(Xtr)], Xall.iloc[len(Xtr):]
    m = RandomForestClassifier(n_estimators=300, min_samples_leaf=5, n_jobs=-1, random_state=0)
    return m.fit(Xa, ytr).predict_proba(Xb)[:, 1]


def cross_val(df: pd.DataFrame, label: str, unit: str, scheme: str = "loso",
              only: list[str] | None = None):
    """Out-of-fold scores for the trainable models (all, or just `only`)."""
    y = df[f"rel_{label}"].astype(int).to_numpy()
    out = pd.DataFrame(index=df.index)
    if scheme == "loso":
        folds = [(np.where(df.state != s)[0], np.where(df.state == s)[0])
                 for s in df.state.unique()]
    elif scheme == "district":
        # Known-region scenario: whole districts held out, 10 folds; the rest of
        # the district's state stays in training, as it does in deployment.
        dkey = (df.state + "|" + df.district).to_numpy()
        districts = np.unique(dkey)
        folds = []
        for _tr, te_d in KFold(10, shuffle=True, random_state=0).split(districts):
            test = np.isin(dkey, districts[te_d])
            folds.append((np.where(~test)[0], np.where(test)[0]))
    else:  # random split over units — the leaky protocol common in the literature
        units = df.unit_id.unique()
        folds = []
        for tr_u, te_u in KFold(5, shuffle=True, random_state=0).split(units):
            tr_set = set(units[tr_u])
            mask = df.unit_id.isin(tr_set).to_numpy()
            folds.append((np.where(mask)[0], np.where(~mask)[0]))

    feats = {fs: ml_frames(df, fs, unit) for fs in ("basic", "rich", "rich_state", "hybrid")}
    cols = only or TRAINABLE
    for c in cols:
        out[c] = np.nan
    weights, env_weights, ratio_weights = [], [], []

    def put(col, te, vals):
        out.iloc[te, out.columns.get_loc(col)] = vals

    for tr, te in folds:
        if len(np.unique(y[tr])) < 2:
            continue
        dtr, dte = df.iloc[tr], df.iloc[te]
        if {"envelope", "envelope_noprior"} & set(cols):
            # proposed model: envelopes + weights learned on the training states only
            env = fit_envelopes(dtr, label)
            Ftr, Fte = envelope_features(dtr, env), envelope_features(dte, env)
            if "envelope" in cols:
                lr_env = LogisticRegression(C=1.0, max_iter=2000).fit(Ftr, y[tr])
                put("envelope", te, lr_env.decision_function(Fte))
                env_weights.append(lr_env.coef_[0])
            if "envelope_noprior" in cols:
                lr_np = LogisticRegression(C=1.0, max_iter=2000).fit(Ftr[:, :-1], y[tr])
                put("envelope_noprior", te, lr_np.decision_function(Fte[:, :-1]))
        if {"ratio", "ratio_noprior", "ratio_state"} & set(cols):
            env_r, rat = fit_envelopes(dtr, label), fit_ratios(dtr, label)
            Rtr, Rte = ratio_features(dtr, rat, env_r), ratio_features(dte, rat, env_r)
            if "ratio" in cols:
                lr_r = LogisticRegression(C=1.0, max_iter=2000).fit(Rtr, y[tr])
                put("ratio", te, lr_r.decision_function(Rte))
                ratio_weights.append(lr_r.coef_[0])
            if "ratio_noprior" in cols:
                lr_rn = LogisticRegression(C=1.0, max_iter=2000).fit(Rtr[:, :-1], y[tr])
                put("ratio_noprior", te, lr_rn.decision_function(Rte[:, :-1]))
        if {"envelope_state", "popularity_state", "ratio_state"} & set(cols):
            pri = regional_priors(dtr, label)
            if "envelope_state" in cols:
                env_s = fit_envelopes(dtr, label)
                Ftr_s = envelope_features(dtr, env_s, pri)
                Fte_s = envelope_features(dte, env_s, pri)
                lr_s = LogisticRegression(C=1.0, max_iter=2000).fit(Ftr_s, y[tr])
                put("envelope_state", te, lr_s.decision_function(Fte_s))
            if "ratio_state" in cols:
                Rtr_s = ratio_features(dtr, rat, env_r, pri)
                Rte_s = ratio_features(dte, rat, env_r, pri)
                lr_rs = LogisticRegression(C=1.0, max_iter=2000).fit(Rtr_s, y[tr])
                put("ratio_state", te, lr_rs.decision_function(Rte_s))
            if "popularity_state" in cols:
                seasonal = "season" in df.columns
                nkeys = ["crop", "season"] if seasonal else ["crop"]
                nat = np.log(dtr.groupby(nkeys)[f"rel_{label}"].mean().clip(lower=1e-4)).to_dict()
                rows = (zip(dte.state, dte.crop, dte.season) if seasonal
                        else zip(dte.state, dte.crop))
                vals = [pri.get(k, nat.get(k[1:] if seasonal else k[1], np.log(1e-4)))
                        for k in rows]
                put("popularity_state", te, np.array(vals, dtype=float))
        if "popularity" in cols:
            keys = ["crop", "season"] if "season" in df.columns else ["crop"]
            freq = dtr.groupby(keys)[f"rel_{label}"].mean().rename("_pop")
            put("popularity", te, dte[keys].merge(freq, left_on=keys, right_index=True,
                                                  how="left")["_pop"].fillna(0).to_numpy())
        if "rule_learned" in cols:
            lr = LogisticRegression(C=1.0, max_iter=1000).fit(dtr[COMP], y[tr])
            put("rule_learned", te, lr.decision_function(dte[COMP]))
            weights.append(lr.coef_[0])
        for col, kind, fs in (("rf_basic", "rf", "basic"), ("gbm_basic", "gbm", "basic"),
                              ("gbm_rich", "gbm", "rich"), ("gbm_hybrid", "gbm", "hybrid"),
                              ("gbm_rich_state", "gbm", "rich_state")):
            if col in cols:
                put(col, te, fit_predict(kind, feats[fs].iloc[tr], y[tr], feats[fs].iloc[te]))
    return out, {"rule": np.vstack(weights) if weights else None,
                 "envelope": np.vstack(env_weights) if env_weights else None,
                 "ratio": np.vstack(ratio_weights) if ratio_weights else None}


TRAINABLE = ["popularity", "rule_learned", "envelope_noprior", "envelope",
             "ratio_noprior", "ratio", "rf_basic", "gbm_basic", "gbm_rich", "gbm_hybrid"]


# --------------------------------------------------------------------- main --

MODEL_NAMES = {
    "random": "Random",
    "popularity": "Popularity prior",
    "rule_annual": "Expert rules — deployed (annual Tmax)",
    "rule_season": "Expert rules — seasonal Tmax",
    "rule_season_mean": "Expert rules — seasonal Tmean",
    "rule_learned": "Expert rules — learned weights",
    "envelope_noprior": "Range envelopes (no prior)",
    "envelope": "Range envelopes + prior",
    "ratio_noprior": "Calibrated profiles (no prior)",
    "ratio": "Calibrated profiles + prior (proposed)",
    "rf_basic": "Random forest (same inputs)",
    "gbm_basic": "Gradient boosting (same inputs)",
    "gbm_rich": "Gradient boosting (rich features)",
    "gbm_hybrid": "Hybrid: GBM + rule components",
    # known-region scenario (district-level CV; the farmer's state is known)
    "popularity_state": "Popularity prior — state",
    "envelope_state": "Range envelopes + state prior",
    "ratio_state": "Calibrated profiles + state prior (deployed)",
    "gbm_rich_state": "Gradient boosting (rich + state)",
}
KNOWN_REGION = ["popularity", "popularity_state", "envelope_state", "ratio",
                "ratio_state", "gbm_rich", "gbm_rich_state"]


def run(unit: str, label: str, soil_variant: str, df: pd.DataFrame | None = None) -> dict:
    df = build(unit, soil_variant) if df is None else df
    df["random"] = np.random.default_rng(7).random(len(df))
    oof, weights = cross_val(df, label, unit, "loso")
    for c in oof:
        df[c] = oof[c]
    main_models = [m for m in MODEL_NAMES if m in df.columns]
    per = {m: evaluate(df, m, label) for m in main_models}
    table = pd.DataFrame([summary_row(MODEL_NAMES[m], per[m]) for m in main_models])
    return {"df": df, "per": per, "table": table, "weights": weights}


def run_known_region(unit: str, label: str, df: pd.DataFrame) -> pd.DataFrame:
    """Scenario 2: the farmer's state is known (district-level 10-fold CV)."""
    d = df.drop(columns=[c for c in KNOWN_REGION if c in df.columns]).copy()
    oof, _ = cross_val(d, label, unit, "district", only=KNOWN_REGION)
    for c in oof:
        d[c] = oof[c]
    return pd.DataFrame([summary_row(MODEL_NAMES[m], evaluate(d, m, label))
                         for m in KNOWN_REGION])


def significance(per: dict, pairs) -> pd.DataFrame:
    rows = []
    for a, b in pairs:
        x = per[a].set_index("unit_id")["NDCG@5"]
        y = per[b].set_index("unit_id")["NDCG@5"].reindex(x.index)
        d = (y - x).dropna()
        stat, p = wilcoxon(d) if (d != 0).any() else (np.nan, 1.0)
        rows.append({"A": MODEL_NAMES[a], "B": MODEL_NAMES[b], "mean_diff_NDCG@5 (B-A)": d.mean(),
                     "B_better_units": int((d > 0).sum()), "A_better_units": int((d < 0).sum()),
                     "wilcoxon_p": p})
    return pd.DataFrame(rows)


def per_crop_recall(df: pd.DataFrame, label: str, cols) -> pd.DataFrame:
    """For each crop: share of units where it is relevant AND ranked in the top-5."""
    rows = []
    for col in cols:
        ranks = df.groupby("unit_id")[col].rank(ascending=False, method="first")
        top = ranks <= K
        rel = df[f"rel_{label}"].astype(bool)
        for crop, g in df[rel].groupby("crop"):
            rows.append({"crop": crop, "model": MODEL_NAMES[col], "n_relevant_units": len(g),
                         "recall@5": top[g.index].mean()})
    return pd.DataFrame(rows).pivot(index=["crop", "n_relevant_units"], columns="model",
                                    values="recall@5").reset_index()


def main() -> None:
    check_decomposition()
    print("decomposition check passed: components reproduce production score_crop")
    soil = pd.read_csv(PROCESSED / "soil.csv")
    have_sg = "sg_ok" in soil and len(soil) >= 738
    variant = "sgreg" if have_sg else "reg"
    print(f"soil rows {len(soil)}; primary soil variant = {variant}")

    ENV_LABELS = ENV_FEATURES
    for unit in ("annual", "season"):
        for label in ("A", "B"):
            name = f"{unit}_{label}"
            res = run(unit, label, variant)
            res["table"].to_csv(RESULTS / f"models_{name}.csv", index=False)
            kr = run_known_region(unit, label, res["df"])
            kr.to_csv(RESULTS / f"models_known_region_{name}.csv", index=False)
            print(f"\n--- {name}: known-region scenario (district 10-fold) ---")
            print(kr[["model", "n_units", *METRICS]].round(3).to_string(index=False))
            pu = pd.concat({m: res["per"][m].set_index("unit_id")["NDCG@5"]
                            for m in ("rule_annual", "rule_season_mean", "popularity",
                                      "envelope", "ratio", "gbm_rich")}, axis=1)
            pu.to_csv(RESULTS / f"per_unit_ndcg_{name}.csv")
            sig = significance(res["per"], [
                ("rule_annual", "rule_season"), ("rule_annual", "rule_season_mean"),
                ("rule_season_mean", "rule_learned"), ("rule_season_mean", "envelope"),
                ("popularity", "envelope"), ("envelope", "ratio"),
                ("rule_season_mean", "ratio"), ("popularity", "ratio"),
                ("ratio", "gbm_basic"), ("ratio", "gbm_rich"), ("gbm_rich", "gbm_hybrid")])
            sig.to_csv(RESULTS / f"significance_{name}.csv", index=False)
            per_crop_recall(res["df"], label, ["rule_annual", "rule_season_mean",
                                               "envelope", "ratio", "gbm_rich"]) \
                .to_csv(RESULTS / f"per_crop_{name}.csv", index=False)
            w = res["weights"]
            if w["rule"] is not None:
                pd.DataFrame({"component": ["pH", "rainfall", "temperature", "texture", "season"],
                              "hand_weight": HAND_W, "learned_coef_mean": w["rule"].mean(0),
                              "learned_coef_std": w["rule"].std(0)}) \
                    .to_csv(RESULTS / f"learned_weights_rule_{name}.csv", index=False)
            if w["envelope"] is not None:
                pd.DataFrame({"component": ENV_LABELS, "coef_mean": w["envelope"].mean(0),
                              "coef_std": w["envelope"].std(0)}) \
                    .to_csv(RESULTS / f"learned_weights_envelope_{name}.csv", index=False)
            if w["ratio"] is not None:
                pd.DataFrame({"component": RATIO_FEATURES, "coef_mean": w["ratio"].mean(0),
                              "coef_std": w["ratio"].std(0)})                     .to_csv(RESULTS / f"learned_weights_ratio_{name}.csv", index=False)
            print(f"\n=== {name} ===")
            print(res["table"][["model", "n_units", *METRICS]].round(3).to_string(index=False))
            print(sig.round(4).to_string(index=False))

            if unit == "annual":
                df = res["df"]
                # Deployable artefact: envelopes fitted on ALL districts.
                env = fit_envelopes(df, label)
                (RESULTS / f"envelopes_{name}.json").write_text(json.dumps(env, indent=1))
                rat = fit_ratios(df, label)
                (RESULTS / f"profiles_{name}.json").write_text(json.dumps(
                    {"edges": {v: e.round(3).tolist() for v, e in rat["edges"].items()},
                     "crops": {c: {v: (np.round(t, 3).tolist() if v != "texture"
                                       else {k: round(float(x), 3) for k, x in t.items()})
                                   for v, t in tb.items()} for c, tb in rat["crops"].items()}},
                    indent=1))
                # Protocol check: the same models under a random (leaky) split.
                rnd, _ = cross_val(df, label, unit, "random", only=["gbm_rich", "envelope", "ratio"])
                df["gbm_rich_rcv"], df["envelope_rcv"] = rnd["gbm_rich"], rnd["envelope"]
                df["ratio_rcv"] = rnd["ratio"]
                leak = pd.DataFrame([
                    {**summary_row(model, evaluate(df, col, label)), "cv": cv}
                    for model, col, cv in (
                        ("GBM rich", "gbm_rich", "leave-one-state-out"),
                        ("GBM rich", "gbm_rich_rcv", "random 5-fold"),
                        ("Range envelopes", "envelope", "leave-one-state-out"),
                        ("Range envelopes", "envelope_rcv", "random 5-fold"),
                        ("Calibrated profiles", "ratio", "leave-one-state-out"),
                        ("Calibrated profiles", "ratio_rcv", "random 5-fold"))])
                leak.to_csv(RESULTS / f"cv_protocol_{name}.csv", index=False)
                print(leak[["model", "cv", *METRICS]].round(3).to_string(index=False))

    soil_ablation(have_sg)
    write_meta(variant)


def write_meta(variant: str) -> None:
    meta = {"primary_soil_variant": variant, "k": K, "tie_seeds": TIE_SEEDS,
            "env_quantiles": ENV_Q, "env_vars": ENV_VARS,
            "ratio_bins": RATIO_BINS, "ratio_alpha": RATIO_ALPHA}
    (RESULTS / "run_meta.json").write_text(json.dumps(meta, indent=2))


def soil_ablation(have_sg: bool) -> None:
    """RQ4: soil-source ablation (annual units)."""
    variants = ["none", "reg"] + (["sg", "sgreg"] if have_sg else [])
    rows = []
    for label in ("A", "B"):
        for v in variants:
            df = build("annual", v)
            oof, _ = cross_val(df, label, "annual", "loso", only=["ratio", "gbm_basic"])
            for c in oof:
                df[c] = oof[c]
            for col in ("rule_season_mean", "ratio", "gbm_basic"):
                rows.append({"label": label, "soil": v,
                             **summary_row(MODEL_NAMES[col], evaluate(df, col, label))})
    abl = pd.DataFrame(rows)
    abl.to_csv(RESULTS / "soil_ablation.csv", index=False)
    print("\n=== soil ablation (annual) ===")
    print(abl[["label", "soil", "model", "NDCG@5", "MAP"]].round(3).to_string(index=False))


if __name__ == "__main__":
    if sys.argv[1:] == ["--soil-ablation"]:   # re-run only RQ4
        soil_ablation(len(pd.read_csv(PROCESSED / "soil.csv")) >= 738)
        write_meta("sgreg")
    else:
        sys.exit(main())

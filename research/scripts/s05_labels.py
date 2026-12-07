"""Step 5 — ground-truth labels from APY (what actually grows, and grows well).

Window: 2013-14 .. 2022-23. Evaluation crops: the 17 crops of the SmartFarm
database that APY reports systematically (sparsely-reported vegetables such as
tomato/okra/brinjal are excluded: in APY a missing row there means "not
reported", not "not grown").

Season handling: "Total" rows are aggregates of the seasonal rows and are
dropped wherever seasonal rows exist (kept only when a state reports nothing
but a total). Two units of evaluation are produced:

  labels_annual.csv  unit = district (all seasons combined)            [primary]
  labels_season.csv  unit = district x {Kharif, Rabi}                  [secondary]
                     Kharif <- Kharif + Autumn; Rabi <- Rabi.
                     Winter -> Kharif for paddy (Aman: monsoon-sown, winter-
                     harvested), Rabi for every other crop.
                     Whole Year (states that report only a yearly total, mostly
                     perennials and spices) -> the crop's own growing seasons in
                     the crop database: perennials (duration >= 300 days) count
                     in full in each season they occupy; shorter crops have their
                     area/production split across their seasons.
                     Summer (Zaid) rows are excluded.

Per unit x crop (means over the years the crop is recorded):
  area_ha, yield_t_ha, share (of the unit's area under the 17 crops)
  grown  = area_ha >= GROWN_HA and recorded in >= MIN_YEARS years
  rel_A  = grown and share >= SHARE_MIN          ("grown at scale")
  rel_B  = grown and yield >= national median   ("grows well here")
  gain_A = share, gain_B = min(yield / national median, 3) if grown else 0
"""
from __future__ import annotations

import pandas as pd

from common import APY_CSV, PROCESSED

APY_TO_DB = {
    "Rice": "paddy", "Maize": "maize", "Groundnut": "groundnut", "Onion": "onion",
    "Potato": "potato", "Wheat": "wheat", "Rapeseed &Mustard": "mustard",
    "Sugarcane": "sugarcane", "Gram": "chickpea", "Dry Chillies": "chilli",
    "Bajra": "bajra", "Cotton(Lint)": "cotton", "Turmeric": "turmeric",
    "Soyabean": "soybean", "Coriander": "coriander", "Ginger": "ginger",
    "Banana": "banana",
}
EVAL_CROPS = sorted(APY_TO_DB.values())
FIRST_YEAR = 2013            # 2013-14 .. 2022-23
GROWN_HA = 500
MIN_YEARS = 3
SHARE_MIN = 0.02
SEASON_MAP = {"Kharif": "Kharif", "Autumn": "Kharif", "Rabi": "Rabi"}
_DB_SEASON = {"Kharif (monsoon)": "Kharif", "Rabi (winter)": "Rabi"}
PERENNIAL_DAYS = 300


def seasonal_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Attribute APY rows to Kharif / Rabi (see module docstring)."""
    from app.agronomy.catalogue import get_crop

    direct = df[df.season.isin(SEASON_MAP)].assign(season=lambda d: d.season.map(SEASON_MAP))
    winter = df[df.season == "Winter"].copy()
    winter["season"] = winter.crop.map(lambda c: "Kharif" if c == "paddy" else "Rabi")
    parts = [direct, winter]
    whole = df[df.season == "Whole Year"]
    for crop, g in whole.groupby("crop"):
        info = get_crop(crop)
        seasons = [_DB_SEASON[s] for s in info["seasons"] if s in _DB_SEASON]
        if not seasons:
            continue
        share = 1.0 if info["duration_days"] >= PERENNIAL_DAYS else 1.0 / len(seasons)
        for s in seasons:
            parts.append(g.assign(season=s, area=g.area * share, production=g.production * share))
    return pd.concat(parts, ignore_index=True)


def load() -> pd.DataFrame:
    df = pd.read_csv(APY_CSV, low_memory=False,
                     usecols=["year", "state_name", "district_name", "crop_name",
                              "season", "area", "production"])
    df = df[df.crop_name.isin(APY_TO_DB)].copy()
    df["crop"] = df.crop_name.map(APY_TO_DB)
    df["yr"] = df.year.str[:4].astype(int)
    df = df[df.yr >= FIRST_YEAR]
    df = df.rename(columns={"state_name": "state", "district_name": "district"})
    df["area"] = pd.to_numeric(df.area, errors="coerce")
    df["production"] = pd.to_numeric(df.production, errors="coerce")
    return df[df.area > 0]


def yearly(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Per unit x crop x year totals; prefer seasonal rows over 'Total' rows."""
    k = keys + ["crop", "yr"]
    agg = {"area": "sum", "production": lambda s: s.sum(min_count=1)}
    seasonal = df[df.season != "Total"].groupby(k).agg(agg)
    total = df[df.season == "Total"].groupby(k).agg(agg)
    total = total[~total.index.isin(seasonal.index)]
    return pd.concat([seasonal, total]).reset_index()


def labels(yr: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    k = keys + ["crop"]
    # yield uses only years with a production figure
    yr = yr.assign(prod_area=yr.area.where(yr.production.notna()))
    g = yr.groupby(k).agg(area_ha=("area", "mean"), n_years=("yr", "nunique"),
                          prod=("production", "sum"), prod_area=("prod_area", "sum"))
    g["yield_t_ha"] = (g["prod"] / g["prod_area"]).where(g["prod_area"] > 0)
    g = g.reset_index()

    # full unit x crop grid: crops absent from a unit are "not grown" there
    units = g[keys].drop_duplicates()
    grid = units.merge(pd.DataFrame({"crop": EVAL_CROPS}), how="cross")
    g = grid.merge(g, on=k, how="left")
    g[["area_ha", "n_years"]] = g[["area_ha", "n_years"]].fillna(0)

    g["unit_area"] = g.groupby(keys)["area_ha"].transform("sum")
    g["share"] = g.area_ha / g.unit_area
    g["grown"] = (g.area_ha >= GROWN_HA) & (g.n_years >= MIN_YEARS)
    med = g[g.grown & g.yield_t_ha.notna()].groupby("crop")["yield_t_ha"].median()
    g["nat_median_yield"] = g.crop.map(med)
    g["rel_yield"] = g.yield_t_ha / g.nat_median_yield
    g["rel_A"] = g.grown & (g.share >= SHARE_MIN)
    g["rel_B"] = g.grown & (g.rel_yield >= 1.0)
    g["gain_A"] = g.share.where(g.grown, 0.0)
    g["gain_B"] = g.rel_yield.clip(upper=3).where(g.grown, 0.0).fillna(0.0)
    return g


def summarise(name: str, g: pd.DataFrame, keys: list[str]) -> None:
    per = g.groupby(keys).agg(nA=("rel_A", "sum"), nB=("rel_B", "sum"))
    print(f"\n[{name}] units {len(per)} | crop-rows {len(g)}")
    print(f"  relevant A per unit: mean {per.nA.mean():.2f}, units with >=2: {(per.nA>=2).sum()}")
    print(f"  relevant B per unit: mean {per.nB.mean():.2f}, units with >=1: {(per.nB>=1).sum()}")
    print("  crops by #units relevant (A):",
          g[g.rel_A].crop.value_counts().to_dict())


def main() -> None:
    df = load()
    ann_keys = ["state", "district"]
    ann = labels(yearly(df, ann_keys), ann_keys)
    ann.to_csv(PROCESSED / "labels_annual.csv", index=False)
    summarise("annual", ann, ann_keys)

    s = seasonal_rows(df)
    sea_keys = ["state", "district", "season"]
    sea = labels(yearly(s, sea_keys), sea_keys)
    sea.to_csv(PROCESSED / "labels_season.csv", index=False)
    summarise("season", sea, sea_keys)


if __name__ == "__main__":
    main()

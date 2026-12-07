# SmartFarm research

**Calibrated Expert Knowledge and Data-Driven Learning for Reliable Crop
Recommendation: A District-Level Evaluation Across India** (ACET 2027)

This folder holds everything behind the paper: the scripts, the processed data,
every result table and figure, and the exported model that the SmartFarm app
runs. All inputs are public, so the whole study can be re-run from scratch by
running the scripts in order.

## Research questions

- **RQ1** How well does the deployed rule-based recommender match (A) the crops
  districts grow at scale and (B) the crops that yield above the national median
  there?
- **RQ2** Does feeding the knowledge base the temperature statistic its ranges are
  written in (seasonal *mean* temperature instead of annual *maximum*) help?
- **RQ3** How do learned models compare under spatial (leave-one-state-out)
  validation, and how much does a random split inflate results?
- **RQ4** How much do soil data and the regional soil fallback contribute?

## Where each result in the paper comes from

| In the paper | File(s) | Made by |
|---|---|---|
| Table I (leave-one-state-out results) | `results/models_{annual,season}_{A,B}.csv` | `s06_evaluate.py` |
| Table II (paired comparisons) | `results/significance_{annual,season}_{A,B}.csv` | `s06_evaluate.py` |
| Table III (known-region scenario) | `results/models_known_region_*.csv`, `results/per_crop_known_region_summary.csv` | `s06_evaluate.py`, `s06b_known_region_crops.py` |
| Table IV (soil-source ablation) | `results/soil_ablation.csv` | `s06_evaluate.py --soil-ablation` |
| Fig. 1 (study area) | `figures/fig1_study_area.{png,pdf}` | `s08_figures.py` |
| Fig. 2 (wheat temperature range) | `figures/fig4_wheat_envelope.{png,pdf}` | `s08_figures.py` |
| Fig. 3 (per-crop recall@5) | `figures/fig3_per_crop_recall.{png,pdf}` | `s08_figures.py` |
| Fig. 4 (per-district change in NDCG@5) | `figures/fig5_spatial_gain.{png,pdf}` | `s08_figures.py` |
| Deployed model | `../packages/crop-db/calibrated_model.json` | `s09_export_model.py` |

`figures/fig2_model_comparison` and `figures/fig6_cv_protocol`, the sensitivity
tables (`results/sensitivity_*.csv`) and the state-level bootstrap
(`results/state_bootstrap.csv`) are supporting checks that did not fit in the
six-page paper.

## Pipeline

Run from `research/scripts/`. The SmartFarm API package is imported directly, so
the *production* scorer is what gets evaluated, not a re-implementation.

| Step | Script | Output | Notes |
|---|---|---|---|
| 1 | `s01_fetch_apy.py` | `data/raw/crop-wise-area-production-yield.csv` | ~56 MB, git-ignored |
| 2 | `s02_districts.py` | `data/processed/districts.csv` | 740/740 districts located |
| 3 | `s03_climate.py` | `data/processed/climate.csv` | NASA POWER daily 2011–2020 |
| 4 | `s04_soil.py` | `data/processed/soil.csv` | SoilGrids, ≤5 req/min (~2.5 h), resumable |
| 5 | `s05_labels.py` | `data/processed/labels_{annual,season}.csv` | ground truth |
| 6 | `s06_evaluate.py` | `results/*.csv`, `results/{envelopes,profiles}_*.json` | all models, LOSO CV (`--soil-ablation` re-runs RQ4 only) |
| 6b | `s06b_known_region_crops.py` | `results/per_crop_known_region_*.csv` | per-crop recall, known-region scenario |
| 6c | `s06c_nested.py` | `results/nested_selection*.csv` | optional: model choice inside each fold |
| 6d | `s06d_state_bootstrap.py` | `results/state_bootstrap.csv` | optional: whole-state bootstrap |
| 7 | `s07_sensitivity.py` | `results/sensitivity_*.csv` | robustness |
| 8 | `s08_figures.py` | `figures/*.png|pdf` | paper figures |
| 9 | `s09_export_model.py` | `packages/crop-db/calibrated_model.json` | the model the app runs |

The processed data (steps 2–5) are committed, so steps 6, 6b, 6c, 8 and 9 (every
table and figure in the paper, and the model) can be re-run without downloading
anything; 6d and 7 re-derive labels and need step 1 first. Raw downloads and API caches (`data/raw/`, `data/cache/`)
are git-ignored and re-fetched by steps 1–4.

Set up the environment from the repository root:

    python -m venv .venv
    .venv/Scripts/pip install -r research/requirements.txt   # pins match the reported runs

## Data sources

- **Crop statistics (ground truth):** Directorate of Economics & Statistics (DES),
  Ministry of Agriculture & Farmers Welfare, Govt. of India — district-wise,
  season-wise Area, Production and Yield. Accessed via the India Data Portal
  (`ckan.indiadataportal.com`, dataset "Area, Production, Yield (APY)"), Open Data
  Commons Attribution License.
- **Climate:** NASA Prediction Of Worldwide Energy Resources (POWER) project,
  daily API, AG community, parameters T2M_MAX, T2M, PRECTOTCORR, 2011–2020.
- **Soil:** ISRIC SoilGrids v2.0 (Poggio et al., 2021, *SOIL* 7, 217–240), CC-BY 4.0.
- **District geometry:** OpenStreetMap contributors (ODbL), via the bundled
  district bounding boxes in `packages/india-geo/`.

## Key methodological decisions

- Window 2013–14 to 2022–23 (modern district boundaries).
- 17 of the 24 database crops are evaluated — those APY reports systematically.
  Vegetables (tomato, okra, brinjal, …) are sparsely reported, so absence there
  means "not reported", not "not grown". Spinach is absent from APY.
- APY `Total` rows are aggregates and are dropped where seasonal rows exist.
- Label A = grown ≥500 ha, recorded ≥3 years, ≥2% of the district's area under
  the 17 crops. Label B = grown and yield ≥ that crop's national median district
  yield. Thresholds are varied in `s07_sensitivity.py`.
- District centroid = centre of the district bounding box (a coarse proxy for
  district-wide soil/climate; a stated limitation).
- Leave-one-state-out CV for every learned model; rule models are not trained.
- Design choices for the proposed model were made on the annual/label-A
  setting; the other three settings serve as confirmation.
- Every reported number comes from these scripts; results are not edited by hand.
  Negative findings (e.g. where the proposed model trails gradient boosting) are
  reported too.

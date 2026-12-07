# SmartFarm research — Paper 1

**How well do crop recommenders match what actually grows in Indian districts?**
An evaluation of an expert-rule recommender against national crop statistics,
and a data-calibrated, still-interpretable alternative.

Everything here is reproducible from public data: run the scripts in order.

## Research questions

- **RQ1** How well does the deployed rule-based recommender match (A) the crops
  districts grow at scale and (B) the crops that yield above the national median
  there?
- **RQ2** Does feeding the knowledge base the temperature statistic its ranges are
  written in (seasonal *mean* temperature instead of annual *maximum*) help?
- **RQ3** How do learned models compare under spatial (leave-one-state-out)
  validation, and how much does a random split inflate results?
- **RQ4** How much do soil data and the regional soil fallback contribute?

## Pipeline

Run from `research/scripts/` with a Python that has pandas, numpy, scipy,
scikit-learn and matplotlib (the SmartFarm API package is imported directly, so
the *production* scorer is what gets evaluated).

| Step | Script | Output | Notes |
|---|---|---|---|
| 1 | `s01_fetch_apy.py` | `data/raw/crop-wise-area-production-yield.csv` | ~56 MB, git-ignored |
| 2 | `s02_districts.py` | `data/processed/districts.csv` | 740/740 districts located |
| 3 | `s03_climate.py` | `data/processed/climate.csv` | NASA POWER daily 2011–2020 |
| 4 | `s04_soil.py` | `data/processed/soil.csv` | SoilGrids, ≤5 req/min (~2.5 h), resumable |
| 5 | `s05_labels.py` | `data/processed/labels_{annual,season}.csv` | ground truth |
| 6 | `s06_evaluate.py` | `results/*.csv`, `results/{envelopes,profiles}_*.json` | all models, LOSO CV (`--soil-ablation` re-runs RQ4 only) |
| 6b | `s06b_known_region_crops.py` | `results/per_crop_known_region_*.csv` | per-crop recall, known-region scenario |
| 7 | `s07_sensitivity.py` | `results/sensitivity_*.csv` | robustness |
| 8 | `s08_figures.py` | `figures/*.png|pdf` | paper figures |
| 9 | `s09_export_model.py` | `packages/crop-db/calibrated_model.json` | the model the app runs |

Use the research environment: `python -m venv .venv` then
`.venv/Scripts/pip install -r requirements.txt` (pins match the reported runs).

## Paper 2 — plant counts and layouts on real smallholder fields

| Step | Script | Output |
|---|---|---|
| 1 | `p2_01_fields.py` | `data/processed/fields.parquet` (10,013 fields, shape descriptors) |
| 2 | `p2_02_counts.py` | `results/paper2/counts*.{parquet,csv}`, engine-fidelity check |
| 3 | `p2_03_orientation.py` | `results/paper2/orientation*.{parquet,csv}` |
| 4 | `p2_04_multilayer.py` | `results/paper2/multilayer*.{parquet,csv}` (before/after the fix) |
| 5 | `p2_05_figures.py` | `figures/paper2/*` |
| 6 | `p2_06_setback.py` | `results/paper2/setback_sensitivity*.csv` |
| 7 | `p2_07_smooth_boundaries.py` | `results/paper2/smooth_boundaries*.csv` (pixel-staircase robustness) |

## The papers

`papers/paper1/` and `papers/paper2/` hold the IEEE-format manuscripts
(`main.tex`, `refs.bib`, `figures/`, `tables/`). Every table is generated from
`results/` by `papers/make_tables.py`; figures come from `s08_figures.py` and
`p2_05_figures.py`. Build with any LaTeX (the preamble uses `fontspec` for
XeTeX/Tectonic; with pdfLaTeX delete the three font lines):

    .venv/Scripts/python papers/make_tables.py
    cd papers/paper1 && tectonic main.tex

Field boundaries: Wang, Waldner & Lobell (2022), *10,000 Crop Field Boundaries
across India*, Zenodo, doi:10.5281/zenodo.7315090 (CC-BY-4.0), via Fields of
The World (`data/raw/ftw_india/`). The layout engine is evaluated with
`geometry_aware=False` (the original behaviour); the deployed fix is the default.

## Data sources (cite all of these)

- **Crop statistics (ground truth):** Directorate of Economics & Statistics (DES),
  Ministry of Agriculture & Farmers Welfare, Govt. of India — district-wise,
  season-wise Area, Production and Yield. Accessed via the India Data Portal
  (`ckan.indiadataportal.com`, dataset "Area, Production, Yield (APY)"), Open Data
  Commons Attribution License.
- **Climate:** NASA Prediction Of Worldwide Energy Resources (POWER) project,
  daily API, AG community, parameters T2M_MAX, T2M, PRECTOTCORR, 2011–2020.
  Cite per the POWER acknowledgement guidelines.
- **Soil:** ISRIC SoilGrids v2.0 (Poggio et al., 2021, *SOIL* 7, 217–240), CC-BY 4.0.
- **District geometry:** OpenStreetMap contributors (ODbL), via the bundled
  district bounding boxes in `packages/india-geo/`.

## Key methodological decisions (report these in Methods)

- Window 2013–14 to 2022–23 (modern district boundaries).
- 17 of the 24 database crops are evaluated — those APY reports systematically.
  Vegetables (tomato, okra, brinjal, …) are sparsely reported, so absence there
  means "not reported", not "not grown". Spinach is absent from APY.
- APY `Total` rows are aggregates and are dropped where seasonal rows exist.
- Label A = grown ≥500 ha, recorded ≥3 years, ≥2% of the district's area under
  the 17 crops. Label B = grown and yield ≥ that crop's national median district
  yield. Thresholds are varied in `s07_sensitivity.py`.
- District centroid = centre of the district bounding box (a coarse proxy for
  district-wide soil/climate; stated limitation).
- Leave-one-state-out CV for every learned model; rule models are not trained.
- Design choices for the proposed model were made on the annual/label-A
  setting; the other three settings serve as confirmation.

## Integrity notes

- All reported numbers must come from running these scripts. Do not edit results.
- Report the negative findings too (e.g. where the proposed model trails
  gradient boosting).
- If you use AI assistance in writing or analysis, disclose it according to the
  target venue's policy (IEEE, Elsevier and Springer all have one).

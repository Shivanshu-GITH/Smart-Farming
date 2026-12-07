"""Shared paths and helpers for the research pipeline.

Every script reads/writes under research/data so the whole study can be
re-run from scratch: raw downloads -> processed features -> results.
"""
from __future__ import annotations

import sys
from pathlib import Path

RESEARCH = Path(__file__).resolve().parents[1]
REPO = RESEARCH.parent
RAW = RESEARCH / "data" / "raw"
PROCESSED = RESEARCH / "data" / "processed"
CACHE = RESEARCH / "data" / "cache"
RESULTS = RESEARCH / "results"
FIGURES = RESEARCH / "figures"

for _d in (RAW, PROCESSED, CACHE, RESULTS, FIGURES):
    _d.mkdir(parents=True, exist_ok=True)

# Make the production API package importable so the study evaluates the *real*
# recommender (app.agronomy.recommend.score_crop), not a re-implementation.
_API = REPO / "apps" / "api"
if str(_API) not in sys.path:
    sys.path.insert(0, str(_API))

APY_CSV = RAW / "crop-wise-area-production-yield.csv"
APY_URL = (
    "https://ckan.indiadataportal.com/dataset/5b8f4660-52d2-4edf-824b-1af41d290498/"
    "resource/a000ce51-a257-42e3-8ab7-3cd212966f88/download/"
    "crop-wise-area-production-yield.csv"
)
UA = "SmartFarm-research/1.0 (academic study)"

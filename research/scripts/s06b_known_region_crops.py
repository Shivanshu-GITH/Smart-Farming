"""Step 6b — per-crop recall@5 in the known-region scenario (district 10-fold).

NDCG gains are area shares, so they reward ranking the dominant crops (paddy,
wheat) exactly; the per-crop view shows whether smaller crops are ever
recommended where they are grown. Compares the state-prior models of s06.
"""
from __future__ import annotations

import pandas as pd

import s06_evaluate as E
from common import RESULTS

MODELS = ["popularity_state", "envelope_state", "ratio_state"]


def main() -> None:
    rows = []
    for unit in ("annual", "season"):
        for label in ("A", "B"):
            name = f"{unit}_{label}"
            df = E.build(unit, "sgreg")
            oof, _ = E.cross_val(df, label, unit, "district", only=MODELS)
            for c in oof:
                df[c] = oof[c]
            pc = E.per_crop_recall(df, label, MODELS)
            pc.to_csv(RESULTS / f"per_crop_known_region_{name}.csv", index=False)
            for m in MODELS:
                col = E.MODEL_NAMES[m]
                rows.append({"setting": name, "model": col, "macro_recall@5": pc[col].mean(),
                             "crops_below_20%": int((pc[col] < 0.2).sum())})
            print("done", name, flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(RESULTS / "per_crop_known_region_summary.csv", index=False)
    print(out.round(3).to_string(index=False))


if __name__ == "__main__":
    main()

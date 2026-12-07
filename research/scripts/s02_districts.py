"""Step 2 — locate every APY district (centroid lat/lon).

APY district names are matched to the bundled OSM district bounding boxes
(packages/india-geo/district-bboxes.json) and the box centre is used as the
district centroid. Matching, in order: exact -> normalised -> explicit alias
(renamed / re-spelt districts) -> fuzzy (difflib ratio >= 0.8, same state).
Every row records how it was matched so the match quality can be reported.
"""
from __future__ import annotations

import difflib
import json
import re

import pandas as pd

from common import APY_CSV, PROCESSED, REPO

# APY name -> OSM/bbox name, for districts renamed or spelt very differently.
ALIASES = {
    "ahilyanagar": "ahmednagar",
    "dharashiv": "osmanabad",
    "chhatrapatisambhajinagar": "aurangabad",
    "narmadapuram": "hoshangabad",
    "kachchh": "kutch",
    "pashchimchamparan": "westchamparan",
    "purbichamparan": "eastchamparan",
    "dakshinbastardantewada": "dantewada",
    "uttarbastarkanker": "kanker",
    "balodabazarbhatapara": "balodabazar",
    "balrampurramanujganj": "balrampur",
    "sribhumi": "karimganj",
    "kamrupmetro": "kamrupmetropolitan",
    "lehladakh": "leh",
    "bengalurusouth": "ramanagara",
    "nicobars": "nicobar",
    "southandamans": "southandaman",
    "sonepur": "subarnapur",
    "sasnagar": "sahibzadaajitsinghnagar",
    "mumbai": "mumbaicity",
}


def norm(s: str) -> str:
    s = re.sub(r"\(.*?\)", "", s)          # "Kaimur (Bhabua)" -> "Kaimur"
    return re.sub(r"[^a-z]", "", s.lower())


def norm_state(s: str) -> str:
    return norm(re.sub(r"^the\s+", "", s, flags=re.I))


def main() -> None:
    apy = (pd.read_csv(APY_CSV, usecols=["state_name", "district_name", "district_code"],
                       low_memory=False)
             .drop_duplicates(["state_name", "district_name"]))
    bb = json.load(open(REPO / "packages/india-geo/district-bboxes.json",
                        encoding="utf-8"))["states"]
    bb_states = {norm_state(s): s for s in bb}

    rows = []
    for r in apy.itertuples(index=False):
        st_key = bb_states.get(norm_state(r.state_name))
        cand = bb.get(st_key, {}) if st_key else {}
        by_norm = {norm(k): k for k in cand}
        d = norm(r.district_name)
        hit, how = None, None
        if r.district_name in cand:
            hit, how = r.district_name, "exact"
        elif d in by_norm:
            hit, how = by_norm[d], "normalised"
        elif ALIASES.get(d) in by_norm:
            hit, how = by_norm[ALIASES[d]], "alias"
        else:
            m = difflib.get_close_matches(d, list(by_norm), n=1, cutoff=0.8)
            if m:
                hit, how = by_norm[m[0]], "fuzzy"
        lat = lon = None
        if hit:
            s, n, w, e = cand[hit]
            lat, lon = (s + n) / 2, (w + e) / 2
        rows.append({"state": r.state_name, "district": r.district_name,
                     "district_code": r.district_code, "bbox_state": st_key,
                     "bbox_district": hit, "match": how or "unmatched",
                     "lat": lat, "lon": lon})

    out = pd.DataFrame(rows)
    out.to_csv(PROCESSED / "districts.csv", index=False)
    print(out["match"].value_counts().to_string())
    un = out[out["match"] == "unmatched"]
    print(f"\nmatched {len(out)-len(un)}/{len(out)} "
          f"({100*(len(out)-len(un))/len(out):.1f}%); unmatched:")
    print(un[["state", "district"]].to_string(index=False))


if __name__ == "__main__":
    main()

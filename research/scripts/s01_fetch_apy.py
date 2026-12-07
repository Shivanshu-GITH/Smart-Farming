"""Step 1 — download the ground-truth crop statistics.

Dataset: "Area, Production, Yield (APY) — Crop Wise Area Production Yield",
district x season x crop x year, 1997-98 onward. Original source: Directorate of
Economics & Statistics (DES), Ministry of Agriculture & Farmers Welfare, Govt.
of India; republished by the India Data Portal under the Open Data Commons
Attribution License. Cite both in the paper.
"""
from __future__ import annotations

import urllib.request

from common import APY_CSV, APY_URL, UA


def main() -> None:
    if APY_CSV.exists() and APY_CSV.stat().st_size > 1_000_000:
        print(f"already present: {APY_CSV} ({APY_CSV.stat().st_size/1e6:.1f} MB)")
        return
    print(f"downloading {APY_URL}")
    req = urllib.request.Request(APY_URL, headers={"User-Agent": UA})
    tmp = APY_CSV.with_suffix(".part")
    with urllib.request.urlopen(req, timeout=300) as resp, tmp.open("wb") as fh:
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    tmp.replace(APY_CSV)
    print(f"saved {APY_CSV} ({APY_CSV.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    main()

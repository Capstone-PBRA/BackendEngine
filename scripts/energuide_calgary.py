"""Calgary single-detached EnerGuide evaluations, and the ACH50 divisor derived from them.

Usage: python scripts/energuide_calgary.py [--refresh]

Streams NRCan's EnerGuide Rating System open data for 2021 (~375 MB, never
saved), keeps rows with Calgary weather and TYPEOFHOUSE = Single Detached, and
writes data/raw/energuide/calgary_sd_2021.csv. Without --refresh an existing
subset is reused.

The divisor (config/defaults.yaml envelope.ach50_to_natural_divisor) is
AIR50P / implied natural ACH, where the implied ACH puts HOT2000's air leakage
loss (EGHHLAIR, MJ) through our own formula:
    loss_kWh = 0.33 x ACH x volume x HDD18 x 24 / 1000,  volume = FLOORAREA x 2.5
FLOORAREA is defined in the data dictionary as volume / 2.5.
"""
import argparse
import io
import sys
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.climate import hdd, load_weather  # noqa: E402
from engine.resolver import load_defaults  # noqa: E402

URL_2021 = (
    "https://open.canada.ca/data/dataset/0a7619fd-2ffe-44b5-9027-3dfcec0866fd/resource/"
    "c6a393ae-8138-4334-8d04-a3cd75c88935/download/2021.csv"
)
OUT = ROOT / "data" / "raw" / "energuide" / "calgary_sd_2021.csv"
MJ_TO_KWH = 1 / 3.6
HEIGHT_FOR_VOLUME = 2.5   # FLOORAREA = volume / 2.5 (data dictionary)


def download(url: str = URL_2021, out: Path = OUT) -> pd.DataFrame:
    keep, total = [], 0
    with urllib.request.urlopen(url) as resp:
        stream = io.TextIOWrapper(resp, encoding="utf-8-sig", errors="replace")
        for chunk in pd.read_csv(stream, chunksize=20000, low_memory=False, dtype=str):
            total += len(chunk)
            calgary = chunk["WEATHERLOC"].fillna("").str.upper().str.startswith("CALGARY")
            keep.append(chunk[calgary & (chunk["TYPEOFHOUSE"] == "Single Detached")])
    df = pd.concat(keep)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(f"scanned {total:,} rows, kept {len(df):,} -> {out}")
    return df


def implied_divisor(df: pd.DataFrame, hdd18: float, air_heat_capacity: float) -> pd.Series:
    """For each house: which ACH50 divisor would make our formula match HOT2000?

    HOT2000 reports each house's air-leakage heat loss. Running our own formula
    backwards (loss = 0.33 x ACH x volume x HDD x 24 / 1000, solved for ACH) gives
    the everyday air change rate that loss implies; the measured ACH50 divided by
    that rate is the divisor. The median over all houses becomes the default.
    """
    num = lambda c: pd.to_numeric(df[c], errors="coerce")  # noqa: E731
    volume = num("FLOORAREA") * HEIGHT_FOR_VOLUME
    loss_kwh = num("EGHHLAIR") * MJ_TO_KWH
    natural_ach = loss_kwh / (air_heat_capacity * volume * hdd18 * 24 / 1000)
    # Houses with a zero or missing loss would divide by zero; drop those and
    # obviously broken records (a divisor of 200+ is not physical).
    div = (num("AIR50P") / natural_ach).replace([np.inf, -np.inf], np.nan)
    return div[(div > 0) & (div < 200)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh", action="store_true", help="re-download even if the subset exists")
    args = parser.parse_args()

    df = download() if args.refresh or not OUT.exists() else pd.read_csv(OUT, low_memory=False, dtype=str)
    hdd18 = hdd(load_weather(), 18.0)
    div = implied_divisor(df, hdd18, load_defaults()["constants"]["air_heat_capacity"]["value"])
    ach50 = pd.to_numeric(df.loc[div.index, "AIR50P"], errors="coerce")

    print(f"evaluations {len(df):,}; HDD18 {hdd18:.1f}")
    print(f"ACH50 divisor: median {div.median():.2f} "
          f"(IQR {div.quantile(.25):.2f}-{div.quantile(.75):.2f}, n={len(div)})")
    for lo, hi in [(0, 2), (2, 4), (4, 8), (8, 50)]:
        d = div[(ach50 >= lo) & (ach50 < hi)]
        print(f"  ACH50 {lo}-{hi}: median {d.median():.2f} (n={len(d)})")


if __name__ == "__main__":
    main()

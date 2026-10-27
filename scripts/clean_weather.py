"""Clean the raw CWEC CSV into data/clean/weather.parquet.

Usage: python scripts/clean_weather.py [raw_csv] [out_parquet]
"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "CAN_AB_CALGARY-INTL-A_3031092_CWEC.csv"
OUT = ROOT / "data" / "clean" / "weather.parquet"

NOMINAL_YEAR = 2001  # non-leap; CWEC months come from different source years
TZ = "Etc/GMT+7"     # fixed UTC-7 local standard time, no DST
MISSING = 9999

KJ_TO_WH = 1 / 3.6

# raw column -> (clean name, multiplier to target unit)
COLUMNS = {
    "Dry bulb temperature / 0.1 C": ("temp_c", 0.1),
    "Dew point temperature / 0.1 C": ("dewpoint_c", 0.1),
    "Global horizontal irradiance / kJ/m2": ("ghi", KJ_TO_WH),
    "Direct normal irradiance / kJ/m2": ("dni", KJ_TO_WH),
    "Diffuse horizontal irradiance / kJ/m2": ("dhi", KJ_TO_WH),
    "Extraterrestrial irradiance / kJ/m2": ("etr", KJ_TO_WH),
    "Wind speed / 0.1 m/s": ("wind_ms", 0.1),
    "Station pressure / 10 Pa": ("pressure_pa", 10),
}
STAMP = "Year Month Day Hour (YYYYMMDDHH)"


def clean(raw_path: Path) -> pd.DataFrame:
    """Raw CWEC CSV -> one row per hour with clean names, SI units and real timestamps.

    Stops with an error rather than writing a file with gaps: wrong row count,
    the 9999 "missing" code, or blanks in any kept column.
    """
    # 2 station-metadata rows precede the column header; data rows end in a
    # trailing comma, so index_col=False stops pandas using column 1 as index.
    raw = pd.read_csv(raw_path, skiprows=2, index_col=False)

    if len(raw) != 8760:
        raise ValueError(f"expected 8760 rows, got {len(raw)}")

    values = raw[list(COLUMNS)].apply(pd.to_numeric, errors="coerce")
    bad = values.isna() | (values == MISSING)
    if bad.any().any():
        raise ValueError(f"missing values in: {bad.sum()[bad.sum() > 0].to_dict()}")

    # Stamps look like 2003010113 (YYYYMMDDHH). A typical year stitches together
    # months from different real years, so the year is replaced by one nominal,
    # non-leap year and the source year is kept in its own column.
    stamp = raw[STAMP].astype(str)
    # CWEC hours are 01-24, hour-ending: hour 24 is 00:00 the next day
    index = pd.to_datetime(str(NOMINAL_YEAR) + stamp.str[4:8], format="%Y%m%d")
    index = index + pd.to_timedelta(stamp.str[8:10].astype(int), unit="h")

    df = pd.DataFrame(
        {name: values[col] * mult for col, (name, mult) in COLUMNS.items()}
    )
    df["source_year"] = stamp.str[:4].astype(int)
    df.index = pd.DatetimeIndex(index).tz_localize(TZ)
    df.index.name = "time"

    if not (df.index.is_monotonic_increasing and df.index.is_unique):
        raise ValueError("timestamps are not strictly increasing")
    return df


def main(raw_path: Path = RAW, out_path: Path = OUT) -> None:
    df = clean(raw_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out_path)
    print(f"wrote {len(df)} rows to {out_path}")


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:3]))

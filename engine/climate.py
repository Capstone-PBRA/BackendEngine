"""Weather data loading and climate metrics (HDD, irradiance)."""
from pathlib import Path

import pandas as pd

WEATHER_PATH = Path(__file__).resolve().parents[1] / "data" / "clean" / "weather.parquet"


def load_weather(path: Path = WEATHER_PATH) -> pd.DataFrame:
    """Hourly CWEC weather, hour-ending timestamps in fixed UTC-7."""
    return pd.read_parquet(path)


def hdd(weather: pd.DataFrame, base: float = 18.0) -> float:
    """Annual heating degree-days from the mean of each day's 24 hourly temperatures."""
    # Stamps are hour-ending, so shift back 1 h to keep 24:00 with its own day.
    day = (weather.index - pd.Timedelta(hours=1)).normalize()
    daily_mean = weather["temp_c"].groupby(day).mean()
    return float((base - daily_mean).clip(lower=0).sum())

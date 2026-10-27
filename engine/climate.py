"""Weather data loading and climate metrics (HDD, irradiance)."""
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib

WEATHER_PATH = Path(__file__).resolve().parents[1] / "data" / "clean" / "weather.parquet"

# Build Plan step 14: window shading factor fixed at 1.0 (no shading)
WINDOW_SHADING = 1.0


def load_weather(path: Path = WEATHER_PATH) -> pd.DataFrame:
    """Hourly CWEC weather, hour-ending timestamps in fixed UTC-7."""
    return pd.read_parquet(path)


def hdd(weather: pd.DataFrame, base: float = 18.0) -> float:
    """Annual heating degree-days from the mean of each day's 24 hourly temperatures."""
    # Stamps are hour-ending, so shift back 1 h to keep 24:00 with its own day.
    day = (weather.index - pd.Timedelta(hours=1)).normalize()
    daily_mean = weather["temp_c"].groupby(day).mean()
    return float((base - daily_mean).clip(lower=0).sum())


def solar_position(weather: pd.DataFrame, latitude: float, longitude: float, elevation: float) -> pd.DataFrame:
    """Sun position at mid-hour, indexed like the weather."""
    # Irradiance is the total over the hour ending at each stamp.
    mid_hour = weather.index - pd.Timedelta(minutes=30)
    pos = pvlib.solarposition.get_solarposition(
        mid_hour, latitude, longitude, altitude=elevation,
        pressure=weather["pressure_pa"].to_numpy(), temperature=weather["temp_c"].to_numpy(),
    )
    pos.index = weather.index
    return pos


def poa_irradiance(
    weather: pd.DataFrame, solpos: pd.DataFrame, tilt: float, azimuth: float, albedo: float
) -> pd.Series:
    """Hourly plane-of-array irradiance, Wh/m2 (Perez transposition)."""
    zenith = solpos["apparent_zenith"]
    # CWEC can report beam in an hour whose midpoint is just below the horizon.
    dni = weather["dni"].where(zenith < 90, 0.0)
    poa = pvlib.irradiance.get_total_irradiance(
        tilt, azimuth, zenith, solpos["azimuth"], dni, weather["ghi"], weather["dhi"],
        dni_extra=pvlib.irradiance.get_extra_radiation(weather.index),
        airmass=pvlib.atmosphere.get_relative_airmass(zenith),
        albedo=albedo, model="perez",
    )
    return poa["poa_global"].fillna(0.0).clip(lower=0.0)


def window_solar_gains(
    weather: pd.DataFrame, solpos: pd.DataFrame, facades, shgc: float, albedo: float
) -> dict[str, float]:
    """Annual solar gain through each facade's windows, kWh/yr, before utilization.

    Summed over all hours (operating.solar_gain_hours = all).
    """
    gains = {}
    for f in facades:
        if f.window_area == 0:
            gains[f.compass] = 0.0
            continue
        poa = poa_irradiance(weather, solpos, 90.0, f.azimuth, albedo)
        gains[f.compass] = float(np.sum(poa)) / 1000 * f.window_area * shgc * WINDOW_SHADING
    return gains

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
    """Annual heating degree-days from the mean of each day's 24 hourly temperatures.

    For each day: how far its average temperature falls below `base` (0 if the
    day is warmer). The yearly sum measures how much heating the climate asks for:
    a day averaging 8 C adds 10, a day averaging 20 C adds nothing.
    """
    # Stamps are hour-ending, so shift back 1 h to keep 24:00 with its own day.
    day = (weather.index - pd.Timedelta(hours=1)).normalize()
    daily_mean = weather["temp_c"].groupby(day).mean()
    return float((base - daily_mean).clip(lower=0).sum())


def solar_position(weather: pd.DataFrame, latitude: float, longitude: float, elevation: float) -> pd.DataFrame:
    """Sun position at mid-hour, indexed like the weather.

    Returns pvlib's table of sun angles for every hour: how high the sun is
    (zenith = angle down from straight overhead) and which way it is (azimuth,
    degrees clockwise from north). Pressure and temperature refine the small
    bending of sunlight near the horizon.
    """
    # Irradiance is the total over the hour ending at each stamp, so the sun is
    # placed in the middle of that hour rather than at its end.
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
    """Hourly plane-of-array irradiance, Wh/m2 (Perez transposition).

    The weather file measures sunlight on flat ground. A wall or roof is tilted
    and turned, so it sees a different amount. pvlib adds up three parts for the
    surface: direct sun (dni, depends on the angle to the sun), diffuse light from
    the sky (dhi, spread unevenly; the Perez model handles the brighter area around
    the sun and near the horizon) and light reflected off the ground (albedo).
    tilt: 0 = flat, 90 = vertical wall. azimuth: direction the surface faces.
    """
    zenith = solpos["apparent_zenith"]
    # CWEC can report beam in an hour whose midpoint is just below the horizon.
    dni = weather["dni"].where(zenith < 90, 0.0)
    poa = pvlib.irradiance.get_total_irradiance(
        tilt, azimuth, zenith, solpos["azimuth"], dni, weather["ghi"], weather["dhi"],
        dni_extra=pvlib.irradiance.get_extra_radiation(weather.index),
        airmass=pvlib.atmosphere.get_relative_airmass(zenith),
        albedo=albedo, model="perez",
    )
    # Hours with the sun down can come back as NaN; they contribute nothing.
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
        # sunlight on a vertical wall facing this way, summed over the year
        poa = poa_irradiance(weather, solpos, 90.0, f.azimuth, albedo)
        # kWh/m2 x window m2 x SHGC (share of that sunlight the glass lets in as heat)
        gains[f.compass] = float(np.sum(poa)) / 1000 * f.window_area * shgc * WINDOW_SHADING
    return gains

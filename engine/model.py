"""Run the full engine: resolved inputs + weather -> every module's result."""
from dataclasses import dataclass

import pandas as pd

from engine import balance, baseload, climate, dhw, envelope, geometry, heating, production
from engine.resolver import ResolvedInputs


@dataclass(frozen=True)
class Results:
    hdd: float
    geometry: geometry.Geometry
    envelope: envelope.Envelope
    solar_gains: dict[str, float]   # kWh/yr per facade, before utilization
    heating: heating.Heating
    dhw: dhw.Dhw
    baseload: baseload.Baseload
    production: production.Production
    balance: balance.Balance


def run(r: ResolvedInputs, weather: pd.DataFrame) -> Results:
    """Calculate everything for one house. Each step only needs the ones before it:

    climate -> shape -> heat loss -> solar gains -> heating -> hot water and
    appliances -> production -> balance.
    """
    hdd = climate.hdd(weather, 18.0)
    geo = geometry.compute(r)
    env = envelope.compute(r, geo, hdd)

    # Solar geometry uses the user's coordinates; weather comes from the station.
    solpos = climate.solar_position(
        weather, r["location.latitude"], r["location.longitude"], r["location.elevation"]
    )
    albedo = r["roof.ground_albedo"]
    gains = climate.window_solar_gains(weather, solpos, geo.facades, r["envelope.shgc_window"], albedo)
    heat = heating.compute(r, env.total_loss, sum(gains.values()))

    water = dhw.compute(r)
    base = baseload.compute(r)

    # yearly sunshine on the roof plane, Wh/m2 summed -> kWh/m2
    roof_poa = float(climate.poa_irradiance(weather, solpos, geo.roof_tilt, geo.roof_azimuth, albedo).sum()) / 1000
    prod = production.compute(r, geo, roof_poa, water, heat)

    return Results(
        hdd=hdd,
        geometry=geo,
        envelope=env,
        solar_gains=gains,
        heating=heat,
        dhw=water,
        baseload=base,
        production=prod,
        balance=balance.compute(r, heat, water, base, prod),
    )

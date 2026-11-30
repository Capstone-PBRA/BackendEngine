"""Run the full engine: resolved inputs + weather -> every module's result."""
from dataclasses import dataclass, replace

import pandas as pd

from engine import balance, baseload, climate, dhw, envelope, generation, geometry, heating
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
    generation: generation.Generation
    balance: balance.Balance


def run(r: ResolvedInputs, weather: pd.DataFrame) -> Results:
    """Calculate everything for one house. Each step only needs the ones before it:

    climate -> shape -> heat loss -> solar gains -> heating -> hot water and
    appliances -> generation -> balance.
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
    gen = generation.compute(r, geo, roof_poa, water, heat)

    return Results(
        hdd=hdd,
        geometry=geo,
        envelope=env,
        solar_gains=gains,
        heating=heat,
        dhw=water,
        baseload=base,
        generation=gen,
        balance=balance.compute(r, heat, water, base, gen),
    )


@dataclass(frozen=True)
class SystemOption:
    """The same house, fitted with one particular heating system (Output 5.3)."""

    system: str
    energy: heating.SystemEnergy
    generation: generation.Generation
    balance: balance.Balance


def system_options(r: ResolvedInputs, results: Results) -> dict[str, SystemOption]:
    """What the house looks like with each heating system in turn.

    Everything upstream of the heating system is the same house: the shape, the
    heat loss, the solar gains, the hot water and the appliances do not change
    with what is in the mechanical room. So this reuses the finished run instead
    of running the engine again, and in particular does not touch the weather or
    pvlib, which is where the time goes (E4: three options from one run).

    Two things do depend on which system is fitted, and both are recomputed by
    the modules that own them:
      - generation, because a ground-source heat pump draws renewable heat from
        the ground and the other two systems draw none;
      - balance, because the fuel the heating energy lands on decides the
        electricity and gas totals.
    """
    options = {}
    for system in results.heating.options:
        # `selected` is the only field that changes; Heating.energy is a property
        # that reads options[selected], so the rest follows from it.
        heat = replace(results.heating, selected=system)
        gen = generation.compute(
            r, results.geometry, results.generation.roof_poa, results.dhw, heat
        )
        options[system] = SystemOption(
            system=system,
            energy=heat.energy,
            generation=gen,
            balance=balance.compute(r, heat, results.dhw, results.baseload, gen),
        )
    return options

"""H_total: U x A, infiltration, ventilation (Build Plan steps 12-13).

Every component loses heat at H x HDD18 x 24 / 1000 kWh/yr, including the
basement walls and slab (their RSI must be an effective value incl. soil).
"""
from dataclasses import dataclass

from engine.geometry import Geometry
from engine.resolver import ResolvedInputs


@dataclass(frozen=True)
class Envelope:
    h: dict[str, float]            # W/K per component
    h_total: float
    annual_loss: dict[str, float]  # kWh/yr per component (Output 2.1)
    total_loss: float


def compute(r: ResolvedInputs, geo: Geometry, hdd: float) -> Envelope:
    """Heat-loss coefficient of each part of the house, and its annual heat loss.

    Each coefficient H (W/K) is the watts lost per degree of indoor-outdoor
    difference. Multiplying by degree-days x 24 h gives watt-hours over the year.
    """
    ceiling_rsi = (
        r["envelope.rsi_attic_ceiling"]
        if r["roof.roof_type"] == "pitched_attic"
        else r["envelope.rsi_cathedral_or_flat_roof"]
    )
    # A blower-door test measures leakage at 50 Pa (ACH50); dividing gives the
    # much smaller air change rate under normal weather. The divisor (12.7) was
    # derived from Calgary EnerGuide data (scripts/energuide_calgary.py).
    natural_ach = r["envelope.ach50"] / r["envelope.ach50_to_natural_divisor"]
    recovery = r["envelope.hrv_recovery_efficiency"]

    # Solid parts: area / RSI (= U x A). Windows and doors are rated by U directly.
    # Air: 0.33 Wh/(m3 K) is the heat it takes to warm a cubic metre of air one
    # degree, times how many times per hour the house's air is replaced. Ventilation
    # uses 1.2 W per L/s per K, reduced by what the heat-recovery ventilator recovers.
    h = {
        "walls": geo.wall_area / r["envelope.rsi_above_grade_wall"],
        "ceiling": geo.ceiling_area / ceiling_rsi,
        "foundation_walls": geo.basement_wall_area / r["envelope.rsi_foundation_wall"],
        "slab": geo.slab_area / r["envelope.rsi_slab_below_grade_unheated"],
        "windows": geo.window_area * r["envelope.u_window"],
        "doors": geo.door_area * r["envelope.u_door"],
        "infiltration": r["constants.air_heat_capacity"] * natural_ach * geo.volume,
        "ventilation": r["constants.ventilation_factor"] * r["envelope.ventilation_rate"] * (1 - recovery),
    }
    # W/K x degree-days x 24 h/day = Wh per year; / 1000 -> kWh per year
    loss = {k: v * hdd * 24 / 1000 for k, v in h.items()}
    return Envelope(h=h, h_total=sum(h.values()), annual_loss=loss, total_loss=sum(loss.values()))

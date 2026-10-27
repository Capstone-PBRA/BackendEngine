from engine.inputs import HouseInput
from engine.resolver import ResolvedInputs, resolve

CALGARY = {"latitude": 51.05, "longitude": -114.07}
REQUIRED_BUILDING = {
    "building_type": "single_detached",
    "floor_area_m2": 200,
    "floors": 2,
    "orientation_deg": 180,
}
# fixed slab RSI so hand calculations don't depend on the placeholder default
SLAB = {"rsi_slab_below_grade_unheated": {"rsi": 1.0}}


def make_resolved(building=None, envelope=None, systems=None, roof=None, operating=None) -> ResolvedInputs:
    return resolve(HouseInput.model_validate({
        "location": CALGARY,
        "building": {**REQUIRED_BUILDING, **(building or {})},
        "envelope": {**SLAB, **(envelope or {})},
        "systems": systems or {},
        "roof": roof or {},
        "operating": operating or {},
    }))

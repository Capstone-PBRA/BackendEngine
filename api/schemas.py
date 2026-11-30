"""Response schemas for the assessment endpoints (T02, Ebube's half of the contract).

Two rules shape this file:

  - The JSON keys for results are the output-spec IDs ("2.1", "3.6", ...), as
    E1 requires, but each is a named, typed field with that ID as its pydantic
    alias. So the front end gets "2.1" in the payload and a real field name in
    the generated client, instead of an untyped dict.
  - Nothing here calculates. from_results() reads the engine's own figures,
    including the ones that are @property on the engine dataclasses
    (balance.*.status, heating.energy, generation.total). Those are the reason
    dataclasses.asdict() cannot be used: it drops every property silently.

Output IDs: 2.1, 2.3, 3.6 and 5.3 are cited in the engine and the Streamlit
pages. 4.4 and 5.1 are inferred from the order in app/views/2_Results.py
("Outputs 2.1, 2.3, 3.6, 4.4, 5.1, 5.3, in Output Spec order") and need
checking against the Output Spec before T02 is frozen.
"""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from engine.balance import MODEL_UNCERTAINTY
from engine.balance import Balance as EngineBalance
from engine.balance import Totals
from engine.model import Results, system_options
from engine.resolver import ResolvedInputs


class _Out(BaseModel):
    # Fields are set by name in from_results and serialised by alias (the
    # output-spec ID), which is FastAPI's default for a response_model.
    model_config = ConfigDict(populate_by_name=True)


class HeatLoss(_Out):
    """Output 2.1: annual heat loss, per component and in total."""

    total_kwh: float
    by_component_kwh: dict[str, float]
    h_total_w_per_k: float
    # The useful part of the window solar gain, which is what actually reduces
    # the heating demand below total_kwh (engine/heating.py).
    solar_gain_offset_kwh: float


class SpaceHeating(_Out):
    """Output 2.3: space-heating demand, before any heating system is applied."""

    demand_kwh: float
    demand_intensity_kwh_per_m2: float
    loss_kwh: float
    solar_gain_kwh: float
    solar_utilization: float


class Consumption(_Out):
    """Output 3.6: energy bought, by fuel, before any generation is counted."""

    electricity_kwh: float
    gas_kwh: float
    combined_kwh: float
    combined_gj: float
    gas_gj: float


class Generation(_Out):
    """Output 4.4 (provisional ID): on-site generation."""

    total_kwh: float
    pv_kwh: float
    pv_kwp: float
    pv_area_m2: float
    # None means the array was not specified and PV filled the usable roof.
    pv_requested_kwp: float | None
    pv_limited_by_roof: bool
    solar_thermal_kwh: float
    solar_thermal_collector_area_m2: float
    ground_source_kwh: float
    roof_poa_kwh_per_m2: float
    usable_roof_area_m2: float


class AllEnergyBalance(_Out):
    """Every fuel and every generation source combined (EnerGuide-style)."""

    generation_kwh: float
    consumption_kwh: float
    net_all_kwh: float
    status_label: str


class ElectricityBalance(_Out):
    """PV against electricity only; any gas left is reported, not offset."""

    pv_kwh: float
    electricity_kwh: float
    net_elec_kwh: float
    gas_kwh: float
    solar_thermal_offset_kwh: float
    status_label: str


class Balance(_Out):
    """Output 5.1 (provisional ID): the two net-zero views."""

    all_energy: AllEnergyBalance
    electricity_only: ElectricityBalance
    # The band inside which a shortfall cannot be told apart from zero, so the
    # front end can word the "Within model uncertainty" label itself.
    uncertainty_band: float = MODEL_UNCERTAINTY


class HeatingOption(_Out):
    """One row of Output 5.3: the same house fitted with one heating system.

    E4 needs more than the heating energy: the front end puts the three systems
    side by side, and the question the user is asking is which of them gets the
    house to net zero. So each row carries the household consumption by fuel and
    the resulting balance, all of it from the one run.
    """

    system: str
    fuel: str
    efficiency: float
    energy_kwh: float
    energy_gj: float
    selected: bool
    # The whole house under this system, not just its heating.
    consumption: Consumption
    generation_kwh: float
    # Non-zero for the ground-source option only: heat drawn from the ground is
    # renewable generation, which is why each option needs its own balance.
    ground_source_kwh: float
    balance: Balance


class Outputs(_Out):
    """The results, keyed in JSON by output-spec ID."""

    heat_loss: HeatLoss = Field(alias="2.1")
    space_heating: SpaceHeating = Field(alias="2.3")
    consumption: Consumption = Field(alias="3.6")
    generation: Generation = Field(alias="4.4")
    balance: Balance = Field(alias="5.1")
    heating_options: list[HeatingOption] = Field(alias="5.3")


class Reading(_Out):
    """One thing OCR read off the sheet, as it read it."""

    label: str
    value: Any
    page: int | None = None
    confidence: float | None = None
    #: Assembly area, where the sheet gives one; used by the weighted rules.
    area: float | None = None


class DocumentField(_Out):
    """One sheet item mapped to an engine input (Phase 3 Table 38)."""

    id: str
    sheet_item: str
    #: None for reference-only rows: the EnerGuide rating and energy use are
    #: comparison values and never inputs.
    input_key: str | None = None
    value: Any = None
    readings: list[Reading] = []
    #: The page(s) Table 38 expects this item on.
    pages: list[int] = []
    #: The lowest confidence behind the value.
    confidence: float | None = None
    reference: bool = False
    #: Anything a reviewer has to see: low_confidence, out_of_range,
    #: missing_value, unreadable_value, not_on_expected_page,
    #: weighted_by_count, several_readings, reference_only.
    flags: list[str] = []
    #: Whether this value has been confirmed into the option's inputs.
    confirmed: bool = False


class UnmatchedReading(_Out):
    """A reading whose label Table 38 does not cover, listed so it is not lost."""

    label: str
    value: Any = None
    page: int | None = None
    confidence: float | None = None


class DocumentReview(_Out):
    """E7: what a document gave us, for the user to confirm or correct (UC-03)."""

    document_id: str
    #: Readings below this confidence are flagged (Table 38: 0.80).
    confidence_threshold: float
    fields: list[DocumentField]
    unmatched: list[UnmatchedReading] = []
    #: Counts for the review screen's summary line.
    flagged: int = 0
    ready: int = 0


class FieldDecision(_Out):
    """What the user decided about one extracted field."""

    input_key: str
    #: True writes it into the inputs as confirmed; False leaves it pending,
    #: which keeps E2's gate closed and names it.
    confirmed: bool = False
    #: A corrected value, when the reading was wrong (UC-16).
    value: Any = None
    #: Drop the field instead of storing it at all.
    discard: bool = False


class ConfirmFields(_Out):
    """A review submitted: which fields to keep, correct or drop."""

    #: Which option the confirmed values belong to. The repository seam has no
    #: document-to-option link yet, so the caller says.
    option_id: str
    decisions: list[FieldDecision] = []


class ConfirmResult(_Out):
    """The review after confirming, and whether the option can now be run."""

    document_id: str
    option_id: str
    review: DocumentReview
    #: Input keys now written as confirmed, and as still pending.
    confirmed_keys: list[str] = []
    pending_keys: list[str] = []
    discarded_keys: list[str] = []
    #: E2's gate, so the front end knows whether the Run button can be enabled.
    missing: list[str] = []
    unconfirmed: list[str] = []
    can_run: bool = False


class ValidationCheck(_Out):
    """One line of Output 7.4: the engine against the published sheet."""

    name: str
    engine: float
    sheet: float
    #: Signed share, so the caller can say "1 % high" or "36 % low".
    difference: float
    #: False for figures reported but not yet scored against the sheet.
    checked: bool
    passed: bool | None = None
    #: "pass", "fail" or "info".
    verdict: str
    provisional: bool = False


class ValidationSummary(_Out):
    checked: int
    passed: int
    failed: int
    #: Reported for information only, not scored.
    reported: int


class ValidationReport(_Out):
    """E9: how the engine compares with the one house that has published figures."""

    case: str
    title: str
    source: str
    description: str
    #: The band a check has to fall inside to pass (±20%).
    tolerance: float
    checks: list[ValidationCheck]
    summary: ValidationSummary
    provisional: bool = False
    provisional_reason: str = ""


class ValidationCase(_Out):
    """Which published case to validate against."""

    case: str = "test_house"


class RunBasis(_Out):
    """The climate figures this run used.

    Not Output 1.2 (David's climate card); just enough context to read the
    results, and a record of which weather file produced them.
    """

    hdd18: float
    station_name: str
    station_distance_km: float
    weather_file: str


class RunResponse(_Out):
    run_id: str
    project_id: str
    parent_run_id: str | None = None
    created_at: str
    # What the run was computed with, so it can be reproduced (Phase 3 6.3).
    engine_version: str
    defaults_hash: str
    # The headline label: the all-energy view, which is the one the Results
    # page leads with. Both views carry their own label inside 5.1.
    status_label: str
    basis: RunBasis
    outputs: Outputs
    #: Only on a validation run (E9): the comparison against the published
    #: sheet, stored with the run so it is read back with it.
    validation: ValidationReport | None = None


class AssumptionRow(_Out):
    """One row of Output 7.1: a value the run used, and where it came from."""

    key: str
    # Mixed by nature: floats, enum strings, booleans, and the window split,
    # which is a dict. Typed as Any rather than a union so nothing is coerced
    # on the way out; the front end formats it per unit.
    value: Any
    unit: str
    # One of the five source tags: user, standard, default, retrieved, document.
    flag: str
    source: str
    # Page or dataset the value came from, when it was supplied rather than
    # taken from defaults.yaml (E7 fills this for OCR values).
    source_ref: Any | None = None
    # The team's confirmation status for the defaults.yaml entry behind this
    # value: "TODO" drafted, "ok" confirmed, "" for a value with no entry.
    review: str = ""
    provisional: bool = False
    placeholder: bool = False


class AssumptionCounts(_Out):
    total: int
    by_flag: dict[str, int]
    provisional: int
    placeholder: int


class Limit(_Out):
    """One stated limit (Outputs 7.2, 7.3), from config/limits.yaml."""

    id: str
    title: str
    kind: str
    detail: str


class AssumptionsResponse(_Out):
    """E3: everything behind a run, and what the estimate cannot tell you."""

    run_id: str
    project_id: str
    created_at: str
    engine_version: str
    defaults_hash: str
    # Output 7.1, read from the run's snapshot, not from the current inputs.
    values: list[AssumptionRow]
    counts: AssumptionCounts
    limits: list[Limit]
    disclaimer: str


class NetZeroView(_Out):
    """How close one run came to net zero, in the page's own words."""

    generation_kwh: float
    consumption_kwh: float
    #: Share of its own energy use the house generates; 1.0 is net zero.
    covered: float
    headline: str
    status_label: str


class NetZeroComparison(_Out):
    baseline: NetZeroView
    current: NetZeroView
    #: Change in the share covered, in percentage points. More is always better.
    delta_points: float
    direction: str


class ChangedInput(_Out):
    """One input that differs between the two runs' snapshots."""

    key: str
    unit: str
    before: Any | None = None
    after: Any | None = None
    # A value that kept its number but changed source tag still changed.
    before_flag: str | None = None
    after_flag: str | None = None


class MetricComparison(_Out):
    """One headline figure, and whether it improved.

    `direction` is the answer the client asked for: "better" or "worse" rather
    than a signed number, because whether up is good depends on the metric.
    """

    id: str
    label: str
    unit: str
    #: Decimals the figure is shown to; a delta that rounds away is "same".
    digits: int
    baseline: float
    current: float
    delta: float
    higher_is_better: bool
    direction: str


class CompareResponse(_Out):
    """E5 / Output 6.2: this run against an earlier one."""

    run_id: str
    created_at: str
    baseline_run_id: str
    baseline_created_at: str
    #: True when the baseline is this run's own parent (the re-run case).
    baseline_is_parent: bool
    net_zero: NetZeroComparison
    changed_inputs: list[ChangedInput]
    metrics: list[MetricComparison]


class RecommendedChange(_Out):
    """One input a rule would change."""

    key: str
    unit: str
    before: Any | None = None
    after: Any | None = None


class Recommendation(_Out):
    """One upgrade and what it would do (Output 6.1).

    Every figure is the difference between two engine runs, not an estimate
    from a table: changing one input moves the demand, the fuel and the roof
    area all at once.
    """

    rank: int
    id: str
    title: str
    #: The part of the balance this acts on; rules sharing one are alternatives.
    load: str
    reason: str
    trade_off: str
    #: Where the target value comes from. Provisional while Q6 is open.
    target_source: str
    changes: list[RecommendedChange]
    #: Improvement in each net-zero view; positive is closer to net zero.
    delta_all_kwh: float
    delta_elec_kwh: float
    #: Energy no longer bought. Zero for a rule that only adds generation.
    delta_consumption_kwh: float
    net_all_kwh: float
    net_elec_kwh: float
    consumption_kwh: float
    status_label: str
    #: Other recommendations acting on the same load. Their savings overlap.
    conflicts: list[str] = []


class RecommendationsBaseline(_Out):
    net_all_kwh: float
    net_elec_kwh: float
    consumption_kwh: float
    status_label: str


class RecommendationsResponse(_Out):
    """E6: the ranked list for one run."""

    run_id: str
    baseline: RecommendationsBaseline
    recommendations: list[Recommendation]
    rules_evaluated: int
    rules_triggered: int
    #: True while the upgrade targets are the code minimums standing in for
    #: GBTAC's answer to Q6.
    provisional: bool = False
    provisional_reason: str = ""


class ApplyRecommendation(_Out):
    """Accepting a recommendation: run the house again with that change."""

    rule_id: str


class InvalidInput(_Out):
    """One stored value the engine would not accept."""

    key: str
    message: str


class IncompleteInputs(_Out):
    """The single 422 body for a run that cannot be attempted.

    Three lists rather than three error shapes, so the front end parses one
    thing: `missing` has no value at all, `unconfirmed` is an OCR value nobody
    has confirmed, `invalid` has a value the engine rejected.

    `unconfirmed` is always empty here: E1 has no OCR values to check and E2
    owns the pre-run gate. The field exists now so the shape does not change
    under the front end when E2 lands.
    """

    missing: list[str] = []
    unconfirmed: list[str] = []
    invalid: list[InvalidInput] = []


def _consumption(totals: Totals) -> Consumption:
    """Output 3.6. The GJ figures are the engine's own, not converted here."""
    return Consumption(
        electricity_kwh=totals.electricity,
        gas_kwh=totals.gas,
        combined_kwh=totals.combined,
        combined_gj=totals.combined_gj,
        gas_gj=totals.gas_gj,
    )


def _balance(bal: EngineBalance) -> Balance:
    """Output 5.1: both net-zero views, each with the engine's own status label."""
    all_energy, elec = bal.all_energy, bal.electricity_only
    return Balance(
        all_energy=AllEnergyBalance(
            generation_kwh=all_energy.generation,
            consumption_kwh=all_energy.consumption,
            net_all_kwh=all_energy.net,
            status_label=all_energy.status,
        ),
        electricity_only=ElectricityBalance(
            pv_kwh=elec.pv,
            electricity_kwh=elec.electricity,
            net_elec_kwh=elec.net,
            gas_kwh=elec.gas,
            solar_thermal_offset_kwh=elec.solar_thermal_offset,
            status_label=elec.status,
        ),
    )


def build_outputs(results: Results, resolved: ResolvedInputs) -> Outputs:
    """Read the engine's results into the response shape. No arithmetic beyond
    unit conversion, which uses the engine's own kWh/GJ constant."""
    kwh_per_gj = resolved["constants.kwh_per_gj"]
    env, heat, gen = results.envelope, results.heating, results.generation

    return Outputs(
        heat_loss=HeatLoss(
            total_kwh=env.total_loss,
            by_component_kwh=dict(env.annual_loss),
            h_total_w_per_k=env.h_total,
            solar_gain_offset_kwh=heat.utilization * heat.solar_gain,
        ),
        space_heating=SpaceHeating(
            demand_kwh=heat.demand,
            demand_intensity_kwh_per_m2=heat.demand_intensity,
            loss_kwh=heat.loss,
            solar_gain_kwh=heat.solar_gain,
            solar_utilization=heat.utilization,
        ),
        consumption=_consumption(results.balance.totals),
        generation=Generation(
            total_kwh=gen.total,
            pv_kwh=gen.pv.yield_kwh,
            pv_kwp=gen.pv.kwp,
            pv_area_m2=gen.pv.area,
            pv_requested_kwp=gen.pv.requested_kwp,
            pv_limited_by_roof=gen.pv.limited_by_roof,
            solar_thermal_kwh=gen.solar_thermal.yield_kwh,
            solar_thermal_collector_area_m2=gen.solar_thermal.collector_area,
            ground_source_kwh=gen.ground_source,
            roof_poa_kwh_per_m2=gen.roof_poa,
            usable_roof_area_m2=gen.usable_roof_area,
        ),
        balance=_balance(results.balance),
        # E4: all three systems from this one run, each with the household
        # consumption and balance it would produce. engine.model.system_options
        # composes them from the finished run; no second engine call, and no
        # arithmetic here.
        heating_options=[
            HeatingOption(
                system=option.system,
                fuel=option.energy.fuel,
                efficiency=option.energy.efficiency,
                energy_kwh=option.energy.energy,
                energy_gj=option.energy.energy / kwh_per_gj,
                selected=option.system == heat.selected,
                consumption=_consumption(option.balance.totals),
                generation_kwh=option.generation.total,
                ground_source_kwh=option.generation.ground_source,
                balance=_balance(option.balance),
            )
            for option in system_options(resolved, results).values()
        ],
    )


def build_basis(results: Results, resolved: ResolvedInputs) -> RunBasis:
    return RunBasis(
        hdd18=results.hdd,
        station_name=resolved["location.station_name"],
        station_distance_km=resolved["location.station_distance_km"],
        weather_file=resolved["location.weather_file"],
    )

"""E8: a printable summary of one run (UC-12, Output spec order).

Leads with 5.1 (does it reach net zero), then 3.6 (energy used), 4.4 (energy
generated), 2.3 (space heating) and 6.1 (what would move it closer), and closes
with 7.2, the stated limits. Q7 is open; HTML the user prints is the agreed
fallback, so this is one self-contained file with no external assets - it opens
offline, prints as it looks, and survives being emailed.

Every figure comes from the run's stored payload. Nothing is recalculated here,
which is what makes "every figure matches the run it came from" checkable: the
only engine work is the recommendations, which are not stored.

On the visuals: the design language is the Streamlit app's (app/common.py) so
the printed summary and the screen agree - brand blue #2a78d6, the reserved
status trio, and its ink scale. Bars are a single hue and every bar is named in
text beside it, so identity is never carried by colour alone and the page is
still readable photocopied in black and white. The one colour that means
something is the net-zero status, which always ships with its label.
"""
from html import escape
from typing import Any

from api.compare import net_zero_gap

BRAND = "#2a78d6"
INK = "#1d2129"
INK_SOFT = "#4a5160"
INK_MUTED = "#6b7280"
RULE = "#e3e6ea"
TRACK = "#e8ebef"
SURFACE_SOFT = "#f7f8fa"

#: Reserved status colours (app/common.STATUS_FILL). Never reused for a series.
STATUS = {
    "Net zero": ("#1f9d55", "✓"),
    "Within model uncertainty": ("#e08a00", "!"),
    "Not net zero": ("#d64545", "✗"),
}

SYSTEM_NAMES = {
    "gas_furnace": "Gas furnace",
    "ashp": "Air-source heat pump",
    "gshp": "Ground-source heat pump",
}

STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#fff;color:%(ink)s;
     font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
     -webkit-print-color-adjust:exact;print-color-adjust:exact}
.page{max-width:760px;margin:0 auto;padding:40px 32px 64px}
h1{font-size:26px;letter-spacing:-.02em;margin:0 0 4px}
h2{font-size:17px;letter-spacing:-.01em;margin:36px 0 2px;padding-top:14px;border-top:1px solid %(rule)s}
h2 .oid{color:%(muted)s;font-weight:500;font-size:13px;margin-left:8px}
p{margin:8px 0}
.lead{color:%(soft)s}
.muted{color:%(muted)s;font-size:13px}
.notice{border:1px solid %(rule)s;border-left:3px solid %(brand)s;background:%(soft_bg)s;
        padding:12px 14px;margin:18px 0;font-size:14px;color:%(soft)s}
.hero{font-size:30px;font-weight:650;letter-spacing:-.02em;line-height:1.15;margin:4px 0 10px}
.track{position:relative;height:14px;border-radius:7px;background:%(track)s;margin:10px 0 6px}
.fill{height:100%%;border-radius:7px}
.scale{display:flex;justify-content:space-between;color:%(muted)s;font-size:12px}
.badge{display:inline-block;border-radius:4px;padding:2px 9px;font-size:13px;font-weight:600;color:#fff}
.kpis{display:flex;gap:10px;margin:16px 0 4px;flex-wrap:wrap}
.kpi{flex:1 1 150px;border:1px solid %(rule)s;border-radius:6px;padding:11px 13px}
.kpi .k{color:%(muted)s;font-size:12px;font-weight:500}
.kpi .v{font-size:21px;font-weight:600;letter-spacing:-.01em;margin-top:2px}
.kpi .n{color:%(muted)s;font-size:12px}
.bars{margin:14px 0 4px}
.bar{display:grid;grid-template-columns:150px 1fr 118px;align-items:center;gap:12px;margin:7px 0}
.bar .nm{font-size:14px;color:%(soft)s}
.bar .bt{height:12px;border-radius:6px;background:%(track)s;position:relative}
.bar .bf{height:100%%;border-radius:6px;background:%(brand)s}
.bar .vl{text-align:right;font-size:14px;font-variant-numeric:tabular-nums}
table{width:100%%;border-collapse:collapse;margin:12px 0;font-size:14px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid %(rule)s;vertical-align:top}
th{color:%(muted)s;font-size:12px;font-weight:600;text-transform:uppercase;letter-spacing:.04em}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.rec{border:1px solid %(rule)s;border-radius:6px;padding:12px 14px;margin:10px 0}
.rec .rt{font-weight:600}
.rec .rd{color:%(soft)s;font-size:14px;margin-top:5px}
.rec .rl{color:%(muted)s;font-size:13px;margin-top:6px}
.rec .eff{font-variant-numeric:tabular-nums;font-weight:600;color:%(brand)s;white-space:nowrap}
.rec .hd{display:flex;justify-content:space-between;gap:14px;align-items:baseline}
.limit{margin:11px 0}
.limit .lt{font-weight:600;font-size:14px}
.limit .ld{color:%(soft)s;font-size:14px}
footer{margin-top:34px;padding-top:14px;border-top:1px solid %(rule)s;color:%(muted)s;font-size:12px}
@media print{
  .page{padding:0 0 12px;max-width:none}
  h2,section,.rec,.kpi{break-inside:avoid;page-break-inside:avoid}
  h2{break-after:avoid;page-break-after:avoid}
  a{text-decoration:none;color:inherit}
}
""" % {"ink": INK, "soft": INK_SOFT, "muted": INK_MUTED, "rule": RULE, "brand": BRAND,
       "track": TRACK, "soft_bg": SURFACE_SOFT}


def _n(value: float | None, digits: int = 0) -> str:
    """A number for a reader: thousands separated, fixed decimals."""
    if value is None:
        return "—"
    return f"{value:,.{digits}f}"


def _signed(value: float, digits: int = 0) -> str:
    """A balance with its sign spelled out, so a surplus cannot be misread."""
    text = f"{abs(value):,.{digits}f}"
    if text.strip("0.,") == "":
        return text
    return ("+" if value > 0 else "−") + text


def _bar(name: str, value: float, largest: float, unit: str, digits: int = 0) -> str:
    """One named bar. The name carries identity; the colour carries nothing."""
    width = 0.0 if largest <= 0 else max(0.0, min(value / largest, 1.0)) * 100
    return (
        '<div class="bar">'
        f'<div class="nm">{escape(name)}</div>'
        f'<div class="bt"><div class="bf" style="width:{width:.1f}%"></div></div>'
        f'<div class="vl">{_n(value, digits)} {escape(unit)}</div>'
        "</div>"
    )


def _kpi(label: str, value: str, note: str = "") -> str:
    note_html = f'<div class="n">{escape(note)}</div>' if note else ""
    return (
        f'<div class="kpi"><div class="k">{escape(label)}</div>'
        f'<div class="v">{value}</div>{note_html}</div>'
    )


def _snapshot(run: dict) -> dict[str, Any]:
    return {row["key"]: row for row in run.get("resolved", [])}


def _house_line(run: dict) -> str:
    """One line describing the house, from the values the run actually used."""
    rows = _snapshot(run)
    basis = run["results"]["basis"]
    parts = []
    area = rows.get("building.floor_area_m2", {}).get("value")
    if area:
        parts.append(f"{_n(area, 1)} m² heated floor area")
    floors = rows.get("building.floors", {}).get("value")
    if floors:
        parts.append(f"{floors} storey{'s' if floors > 1 else ''} plus basement")
    system = rows.get("systems.heating_system", {}).get("value")
    if system:
        parts.append(SYSTEM_NAMES.get(system, str(system)).lower())
    # A test house sited on the station's own coordinates is "at" it, not
    # "0 km from" it.
    distance = basis["station_distance_km"]
    where = "at the" if distance < 0.5 else f"{_n(distance, 0)} km from the"
    parts.append(
        f"{where} {basis['station_name']} weather station ({_n(basis['hdd18'], 0)} HDD18)"
    )
    return " · ".join(parts)


def _disclaimer(text: str) -> str:
    """The reviewed wording from config/limits.yaml, first sentence as headline.

    Bolding its opening rather than writing our own version above it: the
    sentence that matters is already in the file the team reviewed, and saying
    it twice in two wordings reads like boilerplate nobody meant.
    """
    text = text.strip()
    if not text:
        return "<strong>This is an early-stage estimate, not a certification.</strong>"
    head, separator, rest = text.partition(". ")
    if not separator:
        return f"<strong>{escape(text)}</strong>"
    return f"<strong>{escape(head)}.</strong> {escape(rest)}"


def _balance_section(outputs: dict) -> str:
    """Output 5.1, the headline: does this house reach net zero?"""
    all_energy = outputs["5.1"]["all_energy"]
    elec = outputs["5.1"]["electricity_only"]
    covered, headline = net_zero_gap(all_energy["generation_kwh"], all_energy["consumption_kwh"])
    colour, mark = STATUS[all_energy["status_label"]]
    width = min(covered, 1.0) * 100

    return f"""
<section>
<h2>Does this house reach net zero?<span class="oid">Output 5.1</span></h2>
<div class="hero">{escape(headline)}</div>
<div class="track"><div class="fill" style="width:{width:.1f}%;background:{colour}"></div></div>
<div class="scale"><span>0 %</span><span>Net zero</span></div>
<p><span class="badge" style="background:{colour}">{mark} {escape(all_energy['status_label'])}</span></p>
<p class="lead">Over a year this house generates
{_n(all_energy['generation_kwh'])} kWh of the {_n(all_energy['consumption_kwh'])} kWh it uses
({covered:.0%}).</p>
<div class="kpis">
{_kpi("Net balance, all energy", f"{_signed(all_energy['net_all_kwh'])}", "kWh/yr · "
      + all_energy["status_label"])}
{_kpi("Net balance, electricity only", f"{_signed(elec['net_elec_kwh'])}",
      "kWh/yr · " + elec["status_label"])}
</div>
<p class="muted">Two views, because they answer different questions. All energy counts
every fuel against every on-site source, the way an EnerGuide figure does. Electricity
only compares solar electricity with the electricity used, and reports any gas separately
({_n(elec['gas_kwh'])} kWh/yr here) rather than offsetting it. A shortfall smaller than
{outputs['5.1']['uncertainty_band']:.0%} of consumption is reported as within the model's
own uncertainty, because the engine cannot tell it apart from zero.</p>
</section>"""


def _consumption_section(outputs: dict) -> str:
    """Output 3.6: what the house buys, by fuel, before any generation."""
    totals = outputs["3.6"]
    heating = outputs["2.3"]
    largest = max(totals["electricity_kwh"], totals["gas_kwh"], 1.0)
    return f"""
<section>
<h2>Energy used<span class="oid">Output 3.6</span></h2>
<p class="lead">Energy bought over a year, before anything generated on site is counted.</p>
<div class="bars">
{_bar("Electricity", totals["electricity_kwh"], largest, "kWh/yr")}
{_bar("Natural gas", totals["gas_kwh"], largest, "kWh/yr")}
</div>
<div class="kpis">
{_kpi("Total", _n(totals["combined_gj"], 1), f"GJ/yr · {_n(totals['combined_kwh'])} kWh/yr")}
{_kpi("Space heating", _n(heating["demand_intensity_kwh_per_m2"], 1), "kWh/m²/yr")}
</div>
</section>"""


def _generation_section(outputs: dict) -> str:
    """Output 4.4: what the house makes on site."""
    gen = outputs["4.4"]
    rows = [
        ("Solar electricity (PV)", gen["pv_kwh"]),
        ("Solar hot water", gen["solar_thermal_kwh"]),
        ("Heat from the ground", gen["ground_source_kwh"]),
    ]
    largest = max([value for _, value in rows] + [1.0])
    pv_note = (
        f"{_n(gen['pv_kwp'], 1)} kWp on {_n(gen['pv_area_m2'], 1)} m² of roof"
        + ("" if gen["pv_requested_kwp"] is not None else ", filling the usable roof")
    )
    limited = (
        f'<p class="muted">The roof fits only {_n(gen["pv_kwp"], 1)} kWp of the '
        f'{_n(gen["pv_requested_kwp"], 1)} kWp entered, so the figures are for what fits.</p>'
        if gen["pv_limited_by_roof"] else ""
    )
    return f"""
<section>
<h2>Energy generated<span class="oid">Output 4.4</span></h2>
<p class="lead">On-site generation over a year. Heat drawn from the ground counts here
because a ground-source heat pump delivers more heat than the electricity it uses.</p>
<div class="bars">
{"".join(_bar(name, value, largest, "kWh/yr") for name, value in rows)}
</div>
<div class="kpis">
{_kpi("Total generated", _n(gen["total_kwh"]), "kWh/yr")}
{_kpi("Solar array", _n(gen["pv_kwp"], 1), f"kWp · {pv_note}")}
</div>
{limited}
</section>"""


def _heating_section(outputs: dict) -> str:
    """Output 2.3, and the heating systems side by side (5.3) for context."""
    heating = outputs["2.3"]
    options = sorted(outputs["5.3"], key=lambda option: option["energy_kwh"])
    rows = "".join(
        "<tr>"
        f"<td>{escape(SYSTEM_NAMES.get(o['system'], o['system']))}"
        f"{' <strong>(this house)</strong>' if o['selected'] else ''}</td>"
        f"<td>{escape(o['fuel'])}</td>"
        f'<td class="n">{_n(o["efficiency"], 2)}</td>'
        f'<td class="n">{_n(o["energy_kwh"])}</td>'
        f'<td class="n">{_signed(o["balance"]["all_energy"]["net_all_kwh"])}</td>'
        "</tr>"
        for o in options
    )
    return f"""
<section>
<h2>Space heating<span class="oid">Output 2.3</span></h2>
<div class="kpis">
{_kpi("Heating demand", _n(heating["demand_kwh"]), "kWh/yr of heat the house needs")}
{_kpi("Per square metre", _n(heating["demand_intensity_kwh_per_m2"], 1), "kWh/m²/yr")}
</div>
<p class="muted">Demand is the heat the house loses
({_n(heating["loss_kwh"])} kWh/yr) less the useful part of the sunlight coming through
its windows. It is the heat needed, not the fuel bought: that depends on the system.</p>
<table>
<tr><th>Heating system</th><th>Fuel</th><th class="n">AFUE / COP</th>
    <th class="n">Fuel, kWh/yr</th><th class="n">Net balance, kWh/yr</th></tr>
{rows}
</table>
</section>"""


def _recommendations_section(recommendations: dict) -> str:
    """Output 6.1: what would move the house closer, ranked."""
    items = recommendations.get("recommendations") or []
    if not items:
        return """
<section>
<h2>What would move it closer<span class="oid">Output 6.1</span></h2>
<p class="lead">No upgrade in the current rule set applies to this house: everything it
checks is already at or beyond the target value.</p>
</section>"""

    provisional = (
        f'<p class="muted">{escape(recommendations.get("provisional_reason", ""))}. '
        "The target values are current code minimums standing in for a confirmed "
        "retrofit target, so treat the ranking as indicative.</p>"
        if recommendations.get("provisional") else ""
    )
    # Conflicts arrive as rule ids; a reader needs the name they just read.
    titles = {item["id"]: item["title"] for item in items}
    cards = []
    for item in items:
        changes = ", ".join(
            f"{escape(c['key'])}: {escape(str(c['before']))} → {escape(str(c['after']))}"
            for c in item["changes"]
        )
        conflicts = (
            f'<div class="rl"><strong>Alternative to:</strong> '
            f'{escape(", ".join(titles.get(c, c) for c in item["conflicts"]))}. '
            "Their savings overlap, so they do not add up.</div>"
            if item["conflicts"] else ""
        )
        cards.append(f"""
<div class="rec">
  <div class="hd">
    <div class="rt">{item['rank']}. {escape(item['title'])}</div>
    <div class="eff">{_signed(item['delta_all_kwh'])} kWh/yr</div>
  </div>
  <div class="rd">{escape(item['reason'])}</div>
  <div class="rl"><strong>Trade-off:</strong> {escape(item['trade_off'])}</div>
  <div class="rl"><strong>Change modelled:</strong> {changes} · leaves the house at
    {_signed(item['net_all_kwh'])} kWh/yr ({escape(item['status_label'])})
    and {'cuts' if item['delta_consumption_kwh'] > 0 else 'changes'} energy bought by
    {_n(abs(item['delta_consumption_kwh']))} kWh/yr</div>
  {conflicts}
</div>""")
    return f"""
<section>
<h2>What would move it closer<span class="oid">Output 6.1</span></h2>
<p class="lead">Ranked by how much closer each one takes the house to net zero. Each
figure is a full re-calculation with that change applied, not a rule of thumb.</p>
{provisional}
{"".join(cards)}
</section>"""


def _limits_section(run: dict, limits: dict) -> str:
    """Output 7.2: what this estimate cannot tell you."""
    rows = _snapshot(run)
    provisional = sum(1 for row in rows.values() if row.get("provisional"))
    placeholder = sum(1 for row in rows.values() if row.get("placeholder"))
    counts = (
        f'<p class="muted">Of the {len(rows)} values behind these figures, '
        f"{provisional} are not yet confirmed by the team or the client"
        + (f", and {placeholder} is a placeholder" if placeholder else "")
        + ". The assessment's Assumptions view lists every one of them with its source.</p>"
        if rows else ""
    )
    items = "".join(
        f'<div class="limit"><div class="lt">{escape(limit["title"])}</div>'
        f'<div class="ld">{escape(limit["detail"])}</div></div>'
        for limit in limits.get("limits", [])
    )
    return f"""
<section>
<h2>What this estimate cannot tell you<span class="oid">Output 7.2</span></h2>
{items}
{counts}
</section>"""


def build(run: dict, recommendations: dict, limits: dict) -> str:
    """The whole summary as one self-contained HTML document."""
    outputs = run["results"]["outputs"]
    disclaimer = _disclaimer(limits.get("disclaimer", ""))
    title = "Net-zero assessment summary"

    return f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>{STYLE}</style>
</head><body>
<div class="page">
<header>
  <h1>{title}</h1>
  <p class="lead">{escape(_house_line(run))}</p>
  <div class="notice">{disclaimer}</div>
</header>
{_balance_section(outputs)}
{_consumption_section(outputs)}
{_generation_section(outputs)}
{_heating_section(outputs)}
{_recommendations_section(recommendations)}
{_limits_section(run, limits)}
<footer>
  PBRA Net-Zero Advisor · early-stage estimate, not a certification ·
  run {escape(run["run_id"])} · calculated {escape(run["created_at"])} ·
  engine {escape(run["engine_version"])} · defaults {escape(run["defaults_hash"])}
</footer>
</div></body></html>
"""


def filename(run: dict) -> str:
    return f"pbra-summary-{run['run_id'][:8]}.html"

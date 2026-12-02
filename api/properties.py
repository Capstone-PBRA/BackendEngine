"""Property lookup on City of Calgary open data (D4): address search, map click, measurements.

A lookup starts from an address (picked from search) or a map click, and finds:
  - the house: for an address, the nearest house outline (address points sit
    beside the house, not on it); for a click, the house clicked on, else the
    nearest house within reach;
  - the address: for a click, the nearest address point;
  - the measurements the engine can use: footprint area and perimeter, the
    fitted rectangle (aspect ratio, orientation; api/property_geometry.py),
    height, and the distance to the weather station.

Values that can go straight into an option's inputs come back as input rows
tagged source "retrieved" (the same row shape as PATCH /v1/options/{id}/inputs);
writing them into an option is D5's job. Anything missing or doubtful is a flag,
never an exception: the user can still type the value in.

Only the current load of each dataset is read (opendata_datasets.is_current).
"""
import json
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import OperationalError

from api.db.models import ALBERTA_3TM, WGS84
from api.opendata import OpenDataConfig, normalize_address
from api.property_geometry import Point, fit
from engine.resolver import nearest_station


class OpenDataUnavailable(Exception):
    """No current open data in the database (never loaded), or the database is unreachable."""


class LookupNotFound(Exception):
    """The address or building id doesn't exist, or nothing is near the clicked point."""


# Severity: "blocking" stops the property being saved; "warning" asks the user
# to check a value; "info" explains where a value came from.
def _flag(code: str, severity: str, message: str) -> dict:
    return {"code": code, "severity": severity, "message": message}


@dataclass(frozen=True)
class _Current:
    addresses: dict
    buildings: dict
    buildings_3d: dict | None


_POINT = f"ST_SetSRID(ST_MakePoint(:lon, :lat), {WGS84})"
_POINT_3TM = f"ST_Transform({_POINT}, {ALBERTA_3TM})"

_ADDRESS_COLUMNS = f"""
    a.id, a.address, a.source_row_id, ST_Y(a.geom) AS latitude, ST_X(a.geom) AS longitude,
    ST_X(ST_Transform(a.geom, {ALBERTA_3TM})) AS x, ST_Y(ST_Transform(a.geom, {ALBERTA_3TM})) AS y
"""

_BUILDING_COLUMNS = """
    f.id, f.source_row_id, f.attrs, f.area_m2, f.height_m,
    ST_Perimeter(f.geom_3tm) AS perimeter_m,
    ST_AsGeoJSON(f.geom, 7) AS footprint,
    ST_AsGeoJSON(f.geom_3tm, 3) AS footprint_3tm,
    ST_Y(ST_Centroid(f.geom)) AS latitude, ST_X(ST_Centroid(f.geom)) AS longitude
"""


class OpenData:
    """Read-only queries on the loaded open data."""

    def __init__(self, engine: Engine, config: OpenDataConfig) -> None:
        self._engine = engine
        self._config = config
        self._limits = config.lookup

    # --- which load is current ----------------------------------------------------

    def _current(self, conn: Connection) -> _Current:
        rows = conn.execute(text(
            "SELECT id, source_id, name, version FROM opendata_datasets WHERE is_current"
        )).mappings().all()
        by_source = {r["source_id"]: dict(r) for r in rows}
        addresses = by_source.get(self._config.addresses.source_id)
        buildings = by_source.get(self._config.buildings.source_id)
        if addresses is None or buildings is None:
            raise OpenDataUnavailable("no open data loaded: run scripts/load_opendata.py")
        return _Current(addresses, buildings, by_source.get(self._config.buildings_3d.source_id))

    def _connect(self):
        try:
            return self._engine.connect()
        except OperationalError as err:
            raise OpenDataUnavailable("the open-data database can't be reached") from err

    # --- search -------------------------------------------------------------------

    def search(self, query: str, limit: int = 10) -> list[dict]:
        """Addresses matching what the user typed: prefix matches first, then close spellings."""
        q = normalize_address(query)
        if not q:
            return []
        with self._connect() as conn:
            current = self._current(conn)
            # <% compares against this threshold (default 0.6, too strict for a
            # typo). SET LOCAL lasts only until this connection's transaction ends.
            conn.execute(text("SELECT set_config('pg_trgm.word_similarity_threshold', :t, true)"),
                         {"t": str(self._limits.search_min_similarity)})
            rows = conn.execute(text(f"""
                SELECT {_ADDRESS_COLUMNS}
                FROM opendata_parcel_addresses a
                WHERE a.dataset_id = :dataset AND (a.address_norm LIKE :prefix OR :q <% a.address_norm)
                ORDER BY a.address_norm LIKE :prefix DESC,
                         word_similarity(:q, a.address_norm) DESC,
                         length(a.address_norm), a.address_norm
                LIMIT :limit
            """), {"dataset": current.addresses["id"], "q": q, "prefix": q + "%", "limit": limit}).mappings().all()
        return [{"address_id": r["id"], "address": r["address"],
                 "latitude": r["latitude"], "longitude": r["longitude"]} for r in rows]

    # --- single rows --------------------------------------------------------------

    def _address(self, conn, current, address_id: int) -> dict | None:
        return conn.execute(text(f"""
            SELECT {_ADDRESS_COLUMNS} FROM opendata_parcel_addresses a
            WHERE a.id = :id AND a.dataset_id = :dataset
        """), {"id": address_id, "dataset": current.addresses["id"]}).mappings().first()

    def _nearest_address(self, conn, current, lat: float, lon: float) -> dict | None:
        # <-> on lat/long picks a few candidates fast (index); the exact
        # distance in metres then decides between them.
        row = conn.execute(text(f"""
            SELECT * FROM (
                SELECT {_ADDRESS_COLUMNS}, ST_Distance(ST_Transform(a.geom, {ALBERTA_3TM}), {_POINT_3TM}) AS distance_m
                FROM opendata_parcel_addresses a
                WHERE a.dataset_id = :dataset
                ORDER BY a.geom <-> {_POINT}
                LIMIT 5
            ) near ORDER BY distance_m LIMIT 1
        """), {"dataset": current.addresses["id"], "lat": lat, "lon": lon}).mappings().first()
        if row is None or row["distance_m"] > self._limits.max_address_distance_m:
            return None
        return row

    def _building(self, conn, current, building_id: int) -> dict | None:
        return conn.execute(text(f"""
            SELECT {_BUILDING_COLUMNS}, NULL::float AS distance_m
            FROM opendata_building_footprints f
            WHERE f.id = :id AND f.dataset_id = :dataset
        """), {"id": building_id, "dataset": current.buildings["id"]}).mappings().first()

    def _building_near(self, conn, current, lat: float, lon: float, *, inside_any: bool) -> dict | None:
        """The house at or nearest the point.

        Order of preference: a house containing the point; the nearest house
        within reach; for a map click (inside_any), whatever building was
        clicked on (a garage, a school), which the lookup then flags.
        """
        params = {"dataset": current.buildings["id"], "lat": lat, "lon": lon,
                  "house": self._limits.house_type, "reach": self._limits.max_building_distance_m}
        house = conn.execute(text(f"""
            SELECT {_BUILDING_COLUMNS}, ST_Distance(f.geom_3tm, {_POINT_3TM}) AS distance_m
            FROM opendata_building_footprints f
            WHERE f.dataset_id = :dataset AND f.attrs->>'bldg_code_desc' = :house
            ORDER BY f.geom_3tm <-> {_POINT_3TM}
            LIMIT 1
        """), params).mappings().first()
        if house is not None and house["distance_m"] <= self._limits.max_building_distance_m:
            return house
        if inside_any:
            return conn.execute(text(f"""
                SELECT {_BUILDING_COLUMNS}, 0.0::float AS distance_m
                FROM opendata_building_footprints f
                WHERE f.dataset_id = :dataset AND ST_Intersects(f.geom, {_POINT})
                ORDER BY f.area_m2 DESC
                LIMIT 1
            """), params).mappings().first()
        return None

    # --- the lookup ---------------------------------------------------------------

    def lookup(self, *, location_defaults: dict, address_id: int | None = None,
               latitude: float | None = None, longitude: float | None = None,
               building_id: int | None = None) -> dict:
        """Everything known about one property. Give address_id, or latitude and longitude."""
        with self._connect() as conn:
            current = self._current(conn)
            address = building = None

            if address_id is not None:
                address = self._address(conn, current, address_id)
                if address is None:
                    raise LookupNotFound(f"no address {address_id}")
            if building_id is not None:
                building = self._building(conn, current, building_id)
                if building is None:
                    raise LookupNotFound(f"no building {building_id}")

            if address is not None and building is None:
                building = self._building_near(conn, current, address["latitude"], address["longitude"],
                                               inside_any=False)
            if address is None and latitude is not None:
                if building is None:
                    building = self._building_near(conn, current, latitude, longitude, inside_any=True)
                near = building or {"latitude": latitude, "longitude": longitude}
                address = self._nearest_address(conn, current, near["latitude"], near["longitude"])
            if address is None and building is None:
                raise LookupNotFound("no address or building near this point")

        return self._assemble(current, address, building, location_defaults)

    def _assemble(self, current: _Current, address, building, location_defaults: dict) -> dict:
        limits = self._limits
        flags: list[dict] = []
        anchor = building or address
        lat, lon = anchor["latitude"], anchor["longitude"]

        station, station_km = nearest_station(lat, lon, location_defaults)
        max_km = location_defaults["max_station_distance_km"]["value"]
        if station_km > max_km:
            flags.append(_flag("outside_weather_range", "blocking",
                               f"{station_km:.0f} km from the {station['name']} weather station; "
                               f"only properties within {max_km} km can be assessed."))

        def ref(dataset: dict, row: dict) -> str:
            return f"{dataset['source_id']}@{dataset['version']}#{row['source_row_id']}"

        address_out = None
        if address is None:
            flags.append(_flag("no_address", "info", "No address point within "
                               f"{limits.max_address_distance_m:.0f} m of this building."))
        else:
            address_out = {"address_id": address["id"], "address": address["address"],
                           "latitude": address["latitude"], "longitude": address["longitude"]}

        building_out = measurements = None
        location_ref = ref(current.addresses, address) if address is not None else None
        inputs: dict[str, dict] = {}
        if building is None:
            flags.append(_flag("no_building", "warning",
                               f"No house outline within {limits.max_building_distance_m:.0f} m: "
                               "enter the building's size and orientation by hand."))
        else:
            attrs = building["attrs"] or {}
            kind = attrs.get("bldg_code_desc")
            building_out = {"building_id": building["id"], "type": kind,
                            "distance_m": _round(building["distance_m"], 1),
                            "footprint": json.loads(building["footprint"])}
            location_ref = ref(current.buildings, building)
            toward: Point | None = (address["x"], address["y"]) if address is not None else None
            shape = fit(_outline_points(building["footprint_3tm"]), building["area_m2"], toward)
            measurements = {
                "footprint_area_m2": _round(building["area_m2"], 1),
                "perimeter_m": _round(building["perimeter_m"], 1),
                "length_m": shape.length_m,
                "width_m": shape.width_m,
                "aspect_ratio": shape.aspect_ratio,
                "orientation_deg": shape.orientation_deg,
                "orientation_compass": shape.orientation_compass,
                "rectangularity": shape.rectangularity,
                "height_m": building["height_m"],
            }
            building_ref = ref(current.buildings, building)
            inputs["building.orientation_deg"] = _retrieved(shape.orientation_deg, "deg", building_ref)
            inputs["building.aspect_ratio"] = _retrieved(shape.aspect_ratio, "length/width", building_ref)

            flags.append(_flag("includes_eaves", "info",
                               "The outline is the roof edge, so it includes the eaves overhang; "
                               "walls enclose a little less area."))
            if kind != limits.house_type:
                flags.append(_flag("not_a_house", "warning",
                                   f"The selected building is a '{kind}', not a house outline."))
            if building["height_m"] is None:
                flags.append(_flag("no_height", "warning",
                                   "No height for this building (newer than the 2023 3D survey): "
                                   "enter the number of storeys."))
            if shape.aspect_ratio < limits.ambiguous_aspect_ratio:
                flags.append(_flag("orientation_ambiguous", "warning",
                                   f"Nearly square (aspect {shape.aspect_ratio}): which side is the "
                                   "long side, and so the orientation, is uncertain."))
            if shape.rectangularity < limits.irregular_rectangularity:
                flags.append(_flag("irregular_shape", "warning",
                                   f"The outline fills {shape.rectangularity:.0%} of its rectangle "
                                   "(an L-shape or wings); length and width are approximate."))
            if shape.street_faces_short_side:
                flags.append(_flag("street_faces_short_side", "info",
                                   "The street is on a short side. The front is still taken as the long "
                                   "side nearer the street; this doesn't change the energy results."))
            if not shape.front_known:
                flags.append(_flag("front_unknown", "info",
                                   "No address point to show the street side; the front is the long side "
                                   "facing more south. This doesn't change the energy results."))

        inputs = {"location.latitude": _retrieved(round(lat, 6), "deg", location_ref),
                  "location.longitude": _retrieved(round(lon, 6), "deg", location_ref), **inputs}
        datasets = [current.addresses, current.buildings] + ([current.buildings_3d] if current.buildings_3d else [])
        return {
            "address": address_out,
            "building": building_out,
            "location": {"latitude": round(lat, 6), "longitude": round(lon, 6),
                         "station_name": station["name"], "station_distance_km": round(station_km, 1)},
            "measurements": measurements,
            "inputs": inputs,
            "flags": flags,
            "datasets": [{"source_id": d["source_id"], "name": d["name"], "version": d["version"]}
                         for d in datasets],
        }


def _round(value, digits):
    return None if value is None else round(value, digits)


def _retrieved(value, unit: str, source_ref: str | None) -> dict:
    return {"value": value, "unit": unit, "source": "retrieved", "source_ref": source_ref}


def _outline_points(geojson_3tm: str) -> list[Point]:
    """Every corner of the outer rings of a MultiPolygon (holes can't change the hull)."""
    shape = json.loads(geojson_3tm)
    return [(x, y) for polygon in shape["coordinates"] for x, y in polygon[0]]


def is_blocking(lookup: dict) -> bool:
    return any(f["severity"] == "blocking" for f in lookup["flags"])

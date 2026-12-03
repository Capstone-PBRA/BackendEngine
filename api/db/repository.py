"""The Repository (api/deps.py) on PostgreSQL: the real store behind the API (D2).

It reproduces the in-memory stub (api/repository_stub.py) exactly, and
tests/test_repository_contract.py runs the same tests against both. Every
method is one short transaction and returns plain dicts and lists, so callers
can change what they get back without touching what is stored.

Timestamps come back as UTC ISO strings, like the stub's, so responses look the
same whichever store is behind them.
"""
import json
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Engine, delete, exists, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError

from api.db import models as m
from api.repository_errors import OptionNameTaken, UnknownDocument, UnknownOption, UnknownProject

DEFAULT_OPTION_NAME = "Default"


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat()


# The property lookup (D4) is kept whole in `lookup`; its address, point and
# outline are also copied into real columns so they can be queried spatially.
# Anything shaped differently (older or hand-made dicts) just leaves them empty.

def _address_text(prop: dict) -> str | None:
    address = prop.get("address")
    if isinstance(address, dict):
        return address.get("address")
    return address if isinstance(address, str) else None


def _location(prop: dict):
    location = prop.get("location")
    if isinstance(location, dict) and {"latitude", "longitude"} <= location.keys():
        return func.ST_SetSRID(func.ST_MakePoint(location["longitude"], location["latitude"]), m.WGS84)
    return None


def _footprint(prop: dict):
    building = prop.get("building")
    if isinstance(building, dict) and isinstance(building.get("footprint"), dict):
        shape = json.dumps(building["footprint"])
        return func.ST_Multi(func.ST_SetSRID(func.ST_GeomFromGeoJSON(shape), m.WGS84))
    return None


def _new_id() -> str:
    return uuid4().hex


def _option(row) -> dict:
    return {
        "option_id": row.id,
        "project_id": row.project_id,
        "name": row.name,
        "is_default": row.is_default,
        "created_at": _iso(row.created_at),
    }


class PostgresRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def ping(self) -> None:
        """Fail now if the database can't be reached (checked at start-up)."""
        with self._engine.connect() as conn:
            conn.execute(select(1))

    def close(self) -> None:
        self._engine.dispose()

    # --- checks used inside a transaction ---------------------------------------

    @staticmethod
    def _require(conn, table, id_value: str, error: type[LookupError]) -> None:
        if not conn.execute(select(exists().where(table.c.id == id_value))).scalar():
            raise error(id_value)

    # --- projects and options -----------------------------------------------------

    def create_project(self, name: str) -> str:
        project_id = _new_id()
        with self._engine.begin() as conn:
            conn.execute(insert(m.projects).values(id=project_id, name=name))
            # The default option shares the project's id, so a project id can
            # always be used where an option id is expected (E9, the tests).
            conn.execute(insert(m.options).values(
                id=project_id, project_id=project_id, name=DEFAULT_OPTION_NAME, is_default=True,
            ))
        return project_id

    def create_option(self, project_id: str, name: str, copy_from: str | None = None) -> str:
        option_id = _new_id()
        try:
            with self._engine.begin() as conn:
                self._require(conn, m.projects, project_id, UnknownProject)
                if copy_from is not None:
                    self._require(conn, m.options, copy_from, UnknownOption)
                conn.execute(insert(m.options).values(id=option_id, project_id=project_id, name=name))
                if copy_from is not None:
                    source = conn.execute(
                        select(m.input_sets.c.inputs).where(m.input_sets.c.option_id == copy_from)
                    ).scalar()
                    if source is not None:
                        conn.execute(insert(m.input_sets).values(option_id=option_id, inputs=source))
        except IntegrityError as exc:
            if "uq_options_project_id_name" in str(exc.orig):
                raise OptionNameTaken(name) from None
            raise
        return option_id

    def get_project(self, project_id: str) -> dict | None:
        with self._engine.connect() as conn:
            project = conn.execute(select(m.projects).where(m.projects.c.id == project_id)).first()
            if project is None:
                return None
            rows = conn.execute(
                select(m.options)
                .where(m.options.c.project_id == project_id)
                .order_by(m.options.c.created_at, m.options.c.is_default.desc())
            ).all()
        return {
            "project_id": project.id,
            "name": project.name,
            "created_at": _iso(project.created_at),
            "options": [_option(r) for r in rows],
        }

    def get_option(self, option_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(m.options).where(m.options.c.id == option_id)).first()
        return _option(row) if row is not None else None

    # --- inputs ---------------------------------------------------------------------

    def save_inputs(self, option_id: str, inputs: dict) -> None:
        """Replace the option's whole input set (never a merge)."""
        with self._engine.begin() as conn:
            self._require(conn, m.options, option_id, UnknownOption)
            stmt = pg_insert(m.input_sets).values(option_id=option_id, inputs=inputs)
            conn.execute(stmt.on_conflict_do_update(
                index_elements=[m.input_sets.c.option_id],
                set_={
                    "inputs": stmt.excluded.inputs,
                    "revision": m.input_sets.c.revision + 1,
                    "updated_at": func.now(),
                },
            ))

    def get_inputs(self, option_id: str) -> dict | None:
        """None if never saved; {} if an empty set was saved."""
        with self._engine.connect() as conn:
            return conn.execute(
                select(m.input_sets.c.inputs).where(m.input_sets.c.option_id == option_id)
            ).scalar()

    # --- runs -----------------------------------------------------------------------

    def save_run(
        self,
        option_id: str,
        resolved: list[dict] | dict,
        results: dict,
        engine_version: str,
        defaults_hash: str,
        parent_run_id: str | None = None,
        inputs: dict | None = None,
    ) -> str:
        """Write a run once; the database refuses any later change (write-once trigger)."""
        run_id = _new_id()
        with self._engine.begin() as conn:
            self._require(conn, m.options, option_id, UnknownOption)
            conn.execute(insert(m.assessment_runs).values(
                id=run_id,
                option_id=option_id,
                parent_run_id=parent_run_id,
                input_snapshot=inputs,
                resolved=resolved,
                results=results,
                engine_version=engine_version,
                defaults_hash=defaults_hash,
            ))
            # E9 stores its checks inside the results; keep them in their own
            # table as well, so validation history can be queried directly.
            if isinstance(results, dict) and results.get("validation") is not None:
                conn.execute(insert(m.validation_results).values(run_id=run_id, report=results["validation"]))
        return run_id

    def get_run(self, run_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(m.assessment_runs).where(m.assessment_runs.c.id == run_id)).first()
        if row is None:
            return None
        return {
            "run_id": row.id,
            # project_id holds the option id: what E1-E9 already read.
            "project_id": row.option_id,
            "option_id": row.option_id,
            "parent_run_id": row.parent_run_id,
            "created_at": _iso(row.created_at),
            "engine_version": row.engine_version,
            "defaults_hash": row.defaults_hash,
            "resolved": row.resolved,
            "results": row.results,
        }

    def list_runs(self, option_id: str) -> list[dict]:
        t = m.assessment_runs
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(t.c.id, t.c.parent_run_id, t.c.created_at, t.c.engine_version, t.c.defaults_hash)
                .where(t.c.option_id == option_id)
                .order_by(t.c.created_at)
            ).all()
        return [
            {"run_id": r.id, "parent_run_id": r.parent_run_id, "created_at": _iso(r.created_at),
             "engine_version": r.engine_version, "defaults_hash": r.defaults_hash}
            for r in rows
        ]

    # --- documents and extracted fields ----------------------------------------------

    def create_document(
        self, option_id: str, filename: str, content_type: str, size_bytes: int, sha256: str, blob_path: str
    ) -> str:
        document_id = _new_id()
        with self._engine.begin() as conn:
            self._require(conn, m.options, option_id, UnknownOption)
            conn.execute(insert(m.documents).values(
                id=document_id, option_id=option_id, filename=filename, content_type=content_type,
                size_bytes=size_bytes, sha256=sha256, blob_path=blob_path,
            ))
        return document_id

    def get_document(self, document_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(m.documents).where(m.documents.c.id == document_id)).first()
        if row is None:
            return None
        return {
            "document_id": row.id,
            "option_id": row.option_id,
            "filename": row.filename,
            "content_type": row.content_type,
            "size_bytes": row.size_bytes,
            "sha256": row.sha256,
            "blob_path": row.blob_path,
            "status": row.status,
            "ocr_raw": row.ocr_raw,
            "error": row.error,
            "uploaded_at": _iso(row.uploaded_at),
        }

    def set_document_status(
        self, document_id: str, status: str, ocr_raw: dict | None = None, error: str | None = None
    ) -> None:
        if status not in m.DOCUMENT_STATUSES:
            raise ValueError(f"unknown document status {status!r}")
        values = {"status": status, "error": error}
        if ocr_raw is not None:       # leave an earlier raw result in place, like the stub
            values["ocr_raw"] = ocr_raw
        with self._engine.begin() as conn:
            updated = conn.execute(update(m.documents).where(m.documents.c.id == document_id).values(**values))
            if updated.rowcount == 0:
                raise UnknownDocument(document_id)

    def save_extracted_fields(self, document_id: str, fields: list[dict]) -> None:
        """Replace the document's fields, keeping their order."""
        with self._engine.begin() as conn:
            conn.execute(delete(m.extracted_fields).where(m.extracted_fields.c.document_id == document_id))
            if fields:
                conn.execute(insert(m.extracted_fields), [
                    {"document_id": document_id, "ordinal": i, "field": f} for i, f in enumerate(fields)
                ])
            conn.execute(
                pg_insert(m.extraction_sets).values(document_id=document_id)
                .on_conflict_do_nothing(index_elements=[m.extraction_sets.c.document_id])
            )

    def get_extracted_fields(self, document_id: str) -> list[dict] | None:
        """None if never saved; [] if saved empty."""
        with self._engine.connect() as conn:
            saved = conn.execute(
                select(exists().where(m.extraction_sets.c.document_id == document_id))
            ).scalar()
            if not saved:
                return None
            return list(conn.execute(
                select(m.extracted_fields.c.field)
                .where(m.extracted_fields.c.document_id == document_id)
                .order_by(m.extracted_fields.c.ordinal)
            ).scalars())

    # --- property (open-data lookup, D4) ---------------------------------------------

    def save_property(self, project_id: str, prop: dict) -> str:
        """Attach the looked-up property to a project, replacing any earlier one."""
        property_id = _new_id()
        with self._engine.begin() as conn:
            self._require(conn, m.projects, project_id, UnknownProject)
            conn.execute(delete(m.properties).where(m.properties.c.project_id == project_id))
            conn.execute(insert(m.properties).values(
                id=property_id,
                project_id=project_id,
                parcel_id=prop.get("parcel_id"),
                address=_address_text(prop),
                location=_location(prop),
                footprint=_footprint(prop),
                lookup=prop,
            ))
        return property_id

    def get_property(self, project_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(select(m.properties).where(m.properties.c.project_id == project_id)).first()
        if row is None:
            return None
        return {"property_id": row.id, "project_id": row.project_id,
                "saved_at": _iso(row.saved_at), "lookup": row.lookup}

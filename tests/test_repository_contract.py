"""The Repository contract (api/deps.py), checked against every implementation.

Every test runs twice: against the in-memory stub, and against PostgreSQL
(api/db/repository.py). Passing the same tests is what lets the database
replace the stub with no route changes. The Postgres runs are skipped unless
PBRA_TEST_DATABASE_URL is set (tests/db.py).
"""
import math
from datetime import datetime, timedelta

import pytest

from api import repository_stub
from api.db.repository import PostgresRepository
from api.repository_errors import OptionNameTaken, UnknownDocument, UnknownOption, UnknownProject
from tests.db import clean_db, pg_engine  # noqa: F401  (pytest fixtures)

ROW = {"value": 2.5, "unit": "1/h", "source": "user", "source_ref": None}


@pytest.fixture(params=["memory", "postgres"])
def repo(request):
    if request.param == "postgres":
        yield PostgresRepository(request.getfixturevalue("clean_db"))
        return
    repository_stub.reset()
    yield repository_stub
    repository_stub.reset()


def save_run(repo, option_id, **kw):
    args = {"resolved": [{"key": "a"}], "results": {"status_label": "Net zero"},
            "engine_version": "abc123", "defaults_hash": "0123456789ab"}
    return repo.save_run(option_id, **{**args, **kw})


# --- projects and options -------------------------------------------------------

def test_project_id_works_as_its_default_option_id(repo):
    pid = repo.create_project("House")
    option = repo.get_option(pid)
    assert option["project_id"] == pid and option["is_default"] is True
    repo.save_inputs(pid, {"envelope.ach50": ROW})
    assert repo.get_inputs(pid) == {"envelope.ach50": ROW}


def test_ids_are_32_char_hex(repo):
    pid = repo.create_project("House")
    oid = repo.create_option(pid, "Retrofit A")
    for i in (pid, oid, save_run(repo, oid)):
        assert len(i) == 32 and int(i, 16) >= 0


def test_project_lists_its_options_oldest_first(repo):
    pid = repo.create_project("House")
    a = repo.create_option(pid, "Retrofit A")
    b = repo.create_option(pid, "Retrofit B")
    project = repo.get_project(pid)
    assert project["name"] == "House"
    assert [o["option_id"] for o in project["options"]] == [pid, a, b]


def test_option_copies_inputs_from_another(repo):
    pid = repo.create_project("House")
    repo.save_inputs(pid, {"envelope.ach50": ROW})
    oid = repo.create_option(pid, "Retrofit A", copy_from=pid)
    assert repo.get_inputs(oid) == {"envelope.ach50": ROW}
    # a copy, not a link
    repo.save_inputs(oid, {})
    assert repo.get_inputs(pid) == {"envelope.ach50": ROW}


def test_option_without_copy_has_no_inputs(repo):
    pid = repo.create_project("House")
    assert repo.get_inputs(repo.create_option(pid, "Blank")) is None


def test_option_name_is_unique_within_a_project(repo):
    pid = repo.create_project("House")
    repo.create_option(pid, "Retrofit A")
    with pytest.raises(OptionNameTaken):
        repo.create_option(pid, "Retrofit A")
    repo.create_option(repo.create_project("Other"), "Retrofit A")   # fine elsewhere


def test_option_needs_a_real_project_and_source(repo):
    with pytest.raises(UnknownProject):
        repo.create_option("0" * 32, "Retrofit A")
    pid = repo.create_project("House")
    with pytest.raises(UnknownOption):
        repo.create_option(pid, "Retrofit A", copy_from="0" * 32)


@pytest.mark.parametrize("bad", ["0" * 32, "no-such-id", ""])
def test_unknown_ids_read_as_none(repo, bad):
    assert repo.get_project(bad) is None
    assert repo.get_option(bad) is None
    assert repo.get_inputs(bad) is None
    assert repo.get_run(bad) is None
    assert repo.get_document(bad) is None
    assert repo.get_extracted_fields(bad) is None
    assert repo.get_property(bad) is None
    assert repo.list_runs(bad) == []


# --- inputs ---------------------------------------------------------------------

def test_never_saved_is_none_but_saved_empty_is_empty(repo):
    pid = repo.create_project("House")
    assert repo.get_inputs(pid) is None
    repo.save_inputs(pid, {})
    assert repo.get_inputs(pid) == {}


def test_save_inputs_replaces_never_merges(repo):
    pid = repo.create_project("House")
    repo.save_inputs(pid, {"envelope.ach50": ROW, "operating.dhw_draw": ROW})
    repo.save_inputs(pid, {"envelope.ach50": ROW})
    assert repo.get_inputs(pid) == {"envelope.ach50": ROW}


def test_inputs_are_copied_in_and_out(repo):
    pid = repo.create_project("House")
    rows = {"envelope.ach50": dict(ROW)}
    repo.save_inputs(pid, rows)
    rows["envelope.ach50"]["value"] = 99          # caller changes its dict afterwards
    got = repo.get_inputs(pid)
    got["envelope.ach50"]["value"] = 77           # caller changes what it read
    assert repo.get_inputs(pid)["envelope.ach50"]["value"] == 2.5


def test_row_shapes_survive_exactly(repo):
    pid = repo.create_project("House")
    rows = {
        "envelope.rsi_above_grade_wall": {"value": {"rsi": 3.5}, "unit": "m2K/W", "source": "document",
                                          "source_ref": "p.2", "confirmed": False},
        "building.floors": {"value": 2, "unit": "storeys", "source": "user", "source_ref": None},
        "roof.solar_thermal_enabled": {"value": False, "unit": "-", "source": "user", "source_ref": None},
    }
    repo.save_inputs(pid, rows)
    assert repo.get_inputs(pid) == rows


def test_inputs_need_a_known_option(repo):
    with pytest.raises(UnknownOption):
        repo.save_inputs("0" * 32, {})


# --- runs -----------------------------------------------------------------------

def test_run_record_has_the_agreed_keys(repo):
    pid = repo.create_project("House")
    run = repo.get_run(save_run(repo, pid))
    assert set(run) == {"run_id", "project_id", "option_id", "parent_run_id", "created_at",
                        "engine_version", "defaults_hash", "resolved", "results"}
    # project_id holds the option id, which is what E1-E9 read today
    assert run["project_id"] == run["option_id"] == pid
    assert run["parent_run_id"] is None
    assert run["engine_version"] == "abc123" and run["defaults_hash"] == "0123456789ab"


def test_created_at_is_utc_iso(repo):
    pid = repo.create_project("House")
    created = datetime.fromisoformat(repo.get_run(save_run(repo, pid))["created_at"])
    assert created.utcoffset() == timedelta(0)


def test_every_save_is_a_new_run(repo):
    pid = repo.create_project("House")
    assert save_run(repo, pid) != save_run(repo, pid)


def test_parent_run_is_kept(repo):
    pid = repo.create_project("House")
    first = save_run(repo, pid)
    second = save_run(repo, pid, parent_run_id=first)
    assert repo.get_run(second)["parent_run_id"] == first


@pytest.mark.parametrize("resolved", [[{"key": "a", "value": 1}], {"a": {"value": 1}}])
def test_resolved_round_trips_as_list_or_dict(repo, resolved):
    pid = repo.create_project("House")
    assert repo.get_run(save_run(repo, pid, resolved=resolved))["resolved"] == resolved


def test_a_run_is_not_changed_by_later_input_edits(repo):
    pid = repo.create_project("House")
    repo.save_inputs(pid, {"envelope.ach50": ROW})
    run_id = save_run(repo, pid, inputs=repo.get_inputs(pid))
    before = repo.get_run(run_id)
    repo.save_inputs(pid, {})
    assert repo.get_run(run_id) == before


def test_run_results_are_copied_out(repo):
    pid = repo.create_project("House")
    run_id = save_run(repo, pid)
    repo.get_run(run_id)["results"]["status_label"] = "changed"
    assert repo.get_run(run_id)["results"]["status_label"] == "Net zero"


def test_runs_need_a_known_option(repo):
    with pytest.raises(UnknownOption):
        save_run(repo, "0" * 32)


def test_list_runs_oldest_first_per_option(repo):
    pid = repo.create_project("House")
    other = repo.create_option(pid, "Retrofit A")
    a = save_run(repo, pid)
    save_run(repo, other)
    b = save_run(repo, pid, parent_run_id=a)
    runs = repo.list_runs(pid)
    assert [r["run_id"] for r in runs] == [a, b]
    assert runs[1]["parent_run_id"] == a


# --- documents and extracted fields ---------------------------------------------

def make_document(repo, option_id):
    return repo.create_document(option_id, "sheet.pdf", "application/pdf", 1234, "f" * 64,
                                f"documents/{option_id}/sheet.pdf")


def test_document_lifecycle(repo):
    pid = repo.create_project("House")
    doc_id = make_document(repo, pid)
    doc = repo.get_document(doc_id)
    assert doc["status"] == "uploaded" and doc["option_id"] == pid and doc["size_bytes"] == 1234
    repo.set_document_status(doc_id, "extracted", ocr_raw={"pages": [1, 2, 3]})
    doc = repo.get_document(doc_id)
    assert doc["status"] == "extracted" and doc["ocr_raw"] == {"pages": [1, 2, 3]}
    repo.set_document_status(doc_id, "failed", error="timeout")
    assert repo.get_document(doc_id)["error"] == "timeout"


def test_document_needs_a_known_option_and_status(repo):
    with pytest.raises(UnknownOption):
        make_document(repo, "0" * 32)
    with pytest.raises(UnknownDocument):
        repo.set_document_status("0" * 32, "extracted")
    doc_id = make_document(repo, repo.create_project("House"))
    with pytest.raises(ValueError):
        repo.set_document_status(doc_id, "lost")


def test_extracted_fields_keep_order_extra_keys_and_replace(repo):
    fields = [
        {"label": "Heated floor area", "value": "286.3 m2", "confidence": 0.98, "pageNumber": 1},
        {"label": "Main walls", "value": "5.18", "confidence": 0.91, "page": 2, "area": 153.3, "extra": "x"},
    ]
    repo.save_extracted_fields("d" * 32, fields)
    assert repo.get_extracted_fields("d" * 32) == fields
    repo.save_extracted_fields("d" * 32, fields[:1])
    assert repo.get_extracted_fields("d" * 32) == fields[:1]


def test_extracted_fields_none_vs_empty(repo):
    assert repo.get_extracted_fields("d" * 32) is None
    repo.save_extracted_fields("d" * 32, [])
    assert repo.get_extracted_fields("d" * 32) == []


# --- property -------------------------------------------------------------------

def test_property_is_saved_per_project_and_replaced(repo):
    pid = repo.create_project("House")
    repo.save_property(pid, {"address": "1 Main St", "footprint_area_m2": 120.0})
    repo.save_property(pid, {"address": "2 Main St", "footprint_area_m2": 95.5})
    saved = repo.get_property(pid)
    assert saved["project_id"] == pid
    assert saved["lookup"] == {"address": "2 Main St", "footprint_area_m2": 95.5}


def test_property_needs_a_known_project(repo):
    with pytest.raises(UnknownProject):
        repo.save_property("0" * 32, {})


# --- Postgres only ----------------------------------------------------------------

@pytest.fixture
def pg_repo(clean_db):  # noqa: F811
    return PostgresRepository(clean_db)


def test_nan_is_refused_with_a_clear_error(pg_repo):
    # PostgreSQL can't store NaN in JSON; refuse it in Python, before the driver.
    pid = pg_repo.create_project("House")
    with pytest.raises(ValueError):
        save_run(pg_repo, pid, results={"value": math.nan})


def test_saving_inputs_again_bumps_the_revision(pg_repo):
    from sqlalchemy import text
    pid = pg_repo.create_project("House")
    pg_repo.save_inputs(pid, {})
    pg_repo.save_inputs(pid, {"envelope.ach50": ROW})
    with pg_repo._engine.connect() as conn:
        assert conn.execute(text("SELECT revision FROM input_sets WHERE option_id = :o"), {"o": pid}).scalar() == 2


def test_validation_report_is_also_kept_in_its_own_table(pg_repo):
    from sqlalchemy import text
    pid = pg_repo.create_project("Validation")
    run_id = save_run(pg_repo, pid, results={"status_label": "x", "validation": {"checks": [1, 2]}})
    with pg_repo._engine.connect() as conn:
        report = conn.execute(text("SELECT report FROM validation_results WHERE run_id = :r"), {"r": run_id}).scalar()
    assert report == {"checks": [1, 2]}

"""E7: review and confirm the fields OCR read off a document (UC-03, UC-16).

Two endpoints, the Table 37 names:

  GET  /v1/documents/{id}          what the sheet gave us, with everything
                                   doubtful flagged
  POST /v1/documents/{id}/confirm  the review submitted: keep, correct or drop
                                   each field

Correcting is part of confirming rather than a third endpoint, because that is
how the screen works: the reviewer goes down the list, edits what is wrong,
ticks what is right and submits once.

Uploading and OCR itself are D6 (David's lane). This reads what D6 stored.
"""
from fastapi import APIRouter, Depends, HTTPException, status

from api import deps, documents as documents_data, readiness
from api.schemas import ConfirmFields, ConfirmResult, DocumentReview

router = APIRouter(prefix="/v1", tags=["documents"])

#: Q4 is unconfirmed, so the only document this map covers is the EnerGuide
#: homeowner sheet; the reference names it rather than just saying "document".
SHEET_LABEL = "EnerGuide sheet"


def _review(repo, document_id: str, field_map, threshold: float) -> dict:
    extracted = repo.get_extracted_fields(document_id)
    if extracted is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no document {document_id}")

    body = documents_data.review(extracted, field_map, threshold, document_id)
    # Table 38: the roof type comes from which ceiling assembly the sheet named.
    derived = documents_data.derived_roof_type(body["fields"])
    if derived is not None:
        body["fields"].append(derived)
        body["ready"] += 1
    return body


@router.get(
    "/documents/{document_id}",
    response_model=DocumentReview,
    summary="Fields read off a document, mapped to inputs (E7)",
)
def get_document(
    document_id: str,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    field_map: tuple = Depends(deps.field_map),
    threshold: float = Depends(deps.confidence_threshold),
) -> DocumentReview:
    """Every sheet item this map recognises, with its page and its flags.

    Nothing here has been written into the inputs: reading a document is not
    agreeing with it.
    """
    return DocumentReview.model_validate(_review(repo, document_id, field_map, threshold))


@router.post(
    "/documents/{document_id}/confirm",
    response_model=ConfirmResult,
    summary="Confirm or correct the fields read off a document (E7)",
)
def confirm_document(
    document_id: str,
    body: ConfirmFields,
    repo: deps.Repository = Depends(deps.repository),
    user: deps.User = Depends(deps.current_user),
    field_map: tuple = Depends(deps.field_map),
    threshold: float = Depends(deps.confidence_threshold),
) -> ConfirmResult:
    """Write the reviewed values into the option's inputs, tagged "document".

    Every mapped value is written, confirmed or not. An unconfirmed one is
    stored with confirmed: false, which keeps E2's gate closed and makes it
    name the field: a sheet nobody has read through must not quietly become an
    assessment. Discarding a field leaves it out altogether, which is what the
    reviewer wants for a reading that is simply wrong (UC-16).

    Values already in the option's inputs from elsewhere are left alone unless
    this document fills the same key.
    """
    if repo.get_inputs(body.option_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no inputs for option {body.option_id}")

    review = _review(repo, document_id, field_map, threshold)
    mapped = documents_data.input_rows(review["fields"], SHEET_LABEL)
    decisions = {d.input_key: d for d in body.decisions}

    unknown = sorted(set(decisions) - set(mapped))
    if unknown:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"document {document_id} has no value for: {', '.join(unknown)}",
        )

    stored = repo.get_inputs(body.option_id) or {}
    confirmed_keys, pending_keys, discarded_keys = [], [], []
    for key, row in mapped.items():
        decision = decisions.get(key)
        if decision is not None and decision.discard:
            # Drop a reading the reviewer rejected, and any earlier version of
            # it from this document, rather than leaving it to block the run.
            stored.pop(key, None)
            discarded_keys.append(key)
            continue
        if decision is not None and decision.value is not None:
            # A correction is the user's number, read off the same page.
            row = {**row, "value": decision.value, "source_ref": f"{row['source_ref']} (corrected)"}
        row = {**row, "confirmed": bool(decision and decision.confirmed)}
        stored[key] = row
        (confirmed_keys if row["confirmed"] else pending_keys).append(key)

    repo.save_inputs(body.option_id, stored)

    # Re-read the review so the response shows which rows are now confirmed.
    for row in review["fields"]:
        row["confirmed"] = row["input_key"] in confirmed_keys

    ready = readiness.check(stored)
    return ConfirmResult.model_validate({
        "document_id": document_id,
        "option_id": body.option_id,
        "review": review,
        "confirmed_keys": sorted(confirmed_keys),
        "pending_keys": sorted(pending_keys),
        "discarded_keys": sorted(discarded_keys),
        "missing": ready.missing,
        "unconfirmed": ready.unconfirmed,
        "can_run": ready.ok,
    })

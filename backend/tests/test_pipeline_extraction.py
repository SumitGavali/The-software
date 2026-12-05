import pytest

from app.models import SourceDocument
from app.services.pipeline import SourceSlice, _source_candidates


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Qty: 500", {"500"}),
        ("Required quantity: 500 Nos", {"500"}),
        ("Order quantity - 500", {"500"}),
        ("500 pieces", {"500"}),
        ("Qty: 500 pcs / 5,000 pcs", {"500", "5,000"}),
    ],
)
def test_extracts_explicit_quantity_phrases(text, expected):
    source = SourceSlice(text, None, None, None, "email", "email")
    document = SourceDocument(original_filename="request.eml")

    candidates = _source_candidates(source, document)

    assert {
        candidate.value for candidate in candidates if candidate.field_name == "quantity"
    } == expected


def test_does_not_infer_quantity_from_dates_dimensions_or_reference_numbers():
    source = SourceSlice(
        "Date: 2026-12-03\nDrawing Number: NSI-BRK-204\nSlot dimension: 500 mm",
        None,
        None,
        None,
        "email",
        "email",
    )
    document = SourceDocument(original_filename="request.eml")

    candidates = _source_candidates(source, document)

    assert not [item for item in candidates if item.field_name == "quantity"]


def test_extracts_material_and_thickness_from_prose_and_drawing_notes():
    source = SourceSlice(
        "Material shall be stainless steel grade 304.\n"
        "GENERAL NOTES\n"
        "1. MATERIAL: SS304, 1.5 mm THK",
        1,
        None,
        None,
        "pdf_text",
        "pdf",
    )
    document = SourceDocument(original_filename="drawing.pdf")

    candidates = _source_candidates(source, document)

    assert any(
        item.field_name == "material" and item.value == "stainless steel grade 304"
        for item in candidates
    )
    assert any(item.field_name == "thickness" and item.value == "1.5 mm" for item in candidates)

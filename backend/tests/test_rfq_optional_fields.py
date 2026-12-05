import pytest


@pytest.mark.parametrize(
    ("due_date", "owner_id"),
    [
        ("", ""),
        ("2026-12-20", ""),
        ("", "valid-owner"),
        ("2026-12-20", "valid-owner"),
    ],
)
def test_create_rfq_accepts_blank_optional_fields(test_context, due_date, owner_id):
    client = test_context["client"]
    headers = test_context["headers"]
    if owner_id == "valid-owner":
        owner_id = test_context["user"].id
    response = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={
            "customer_id": test_context["customer"].id,
            "customer_rfq_reference": f"OPTIONAL-{due_date or 'NONE'}-{owner_id or 'NONE'}",
            "received_date": "2026-12-01",
            "due_date": due_date,
            "process": "sheet_metal",
            "owner_id": owner_id,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["due_date"] == (due_date or None)
    assert (response.json()["owner"] or {}).get("id") == (owner_id or None)


def test_create_rfq_rejects_invalid_nonempty_optional_values(test_context):
    client = test_context["client"]
    headers = test_context["headers"]
    payload = {
        "customer_id": test_context["customer"].id,
        "customer_rfq_reference": "INVALID-OPTIONALS",
        "received_date": "2026-12-01",
        "process": "sheet_metal",
    }

    invalid_date = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={**payload, "due_date": "not-a-date"},
    )
    invalid_owner = client.post(
        "/api/v1/rfqs",
        headers=headers,
        json={**payload, "owner_id": "not-a-member"},
    )

    assert invalid_date.status_code == 422
    assert invalid_owner.status_code == 422

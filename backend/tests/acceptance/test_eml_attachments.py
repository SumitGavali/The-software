import time
from email.message import EmailMessage

import pymupdf


def _new_rfq(context, reference):
    response = context["client"].post(
        "/api/v1/rfqs",
        headers=context["headers"],
        json={
            "customer_id": context["customer"].id,
            "customer_rfq_reference": reference,
            "received_date": "2026-12-03",
            "process": "sheet_metal",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _pdf(text):
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((60, 70), text)
    content = document.tobytes()
    document.close()
    return content


def _upload_eml(context, rfq_id, attachments=(), raw=None):
    message = EmailMessage()
    message["Subject"] = "Attached RFQ source"
    message["From"] = "customer@example.invalid"
    message.set_content("Please review the attached source documents.")
    for filename, content, maintype, subtype in attachments:
        message.add_attachment(content, maintype=maintype, subtype=subtype, filename=filename)
    content = raw if raw is not None else message.as_bytes()
    response = context["client"].post(
        f"/api/v1/rfqs/{rfq_id}/documents",
        headers=context["headers"],
        files={"files": ("source.eml", content, "message/rfc822")},
    )
    assert response.status_code == 201, response.text
    return response.json()[0]["id"]


def _wait_for_attachment_processing(context, rfq_id, parent_id):
    client = context["client"]
    headers = context["headers"]
    for _ in range(300):
        documents = client.get(
            f"/api/v1/rfqs/{rfq_id}/documents", headers=headers
        ).json()["items"]
        parent = next(item for item in documents if item["id"] == parent_id)
        child_ids = [
            item.get("child_document_id")
            for item in parent.get("attachment_report", [])
            if item.get("child_document_id")
        ]
        children = [item for item in documents if item["id"] in child_ids]
        jobs = client.get(
            "/api/v1/processing/jobs",
            headers=headers,
            params={"limit": 200},
        ).json()["items"]
        parent_job = next(
            (job for job in jobs if job["document_id"] == parent_id),
            None,
        )
        if (
            parent_job
            and parent_job["status"] in {"completed", "failed"}
            and all(item["processing_status"] not in {"queued", "processing"} for item in children)
        ):
            documents = client.get(
                f"/api/v1/rfqs/{rfq_id}/documents", headers=headers
            ).json()["items"]
            parent = next(item for item in documents if item["id"] == parent_id)
            child_ids = [
                item.get("child_document_id")
                for item in parent.get("attachment_report", [])
                if item.get("child_document_id")
            ]
            children = [item for item in documents if item["id"] in child_ids]
            if (
                parent["processing_status"] not in {"queued", "processing"}
                and all(item["processing_status"] not in {"queued", "processing"} for item in children)
            ):
                return parent, children
        time.sleep(0.05)
    raise AssertionError("EML and attachment processing did not finish in time.")


def test_eml_supported_pdf_is_extracted_as_child_source(test_context):
    context = test_context
    rfq_id = _new_rfq(context, "EML-PDF")
    pdf = _pdf("Part Number: ATT-1\nQuantity: 500")
    parent_id = _upload_eml(
        context,
        rfq_id,
        [("part.pdf", pdf, "application", "pdf")],
    )

    parent, children = _wait_for_attachment_processing(context, rfq_id, parent_id)

    assert parent["processing_status"] == "completed"
    assert len(children) == 1
    assert children[0]["original_filename"] == "part.pdf"
    assert children[0]["parent_document_id"] == parent_id
    assert children[0]["parent_document_name"] == "source.eml"
    assert children[0]["processing_status"] == "completed"
    fields = context["client"].get(
        f"/api/v1/rfqs/{rfq_id}/extractions",
        headers=context["headers"],
    ).json()["items"]
    assert any(item["part_number"] == "ATT-1" and item["value"] == "500" for item in fields)


def test_eml_multiple_attachments_are_processed_and_duplicate_hash_is_reused(test_context):
    context = test_context
    rfq_id = _new_rfq(context, "EML-MULTIPLE")
    pdf = _pdf("Part Number: ATT-2\nQuantity: 20")
    attachments = [
        ("part.pdf", pdf, "application", "pdf"),
        ("parts.csv", b"Part Number,Quantity\nATT-3,30\n", "text", "csv"),
        ("duplicate.pdf", pdf, "application", "pdf"),
    ]
    parent_id = _upload_eml(context, rfq_id, attachments)

    parent, children = _wait_for_attachment_processing(context, rfq_id, parent_id)

    report = parent["attachment_report"]
    assert len(report) == 3
    assert len({item["child_document_id"] for item in report}) == 2
    assert len(children) == 2
    assert all(item["processing_status"] == "completed" for item in children)
    assert all(item["status"] == "completed" for item in report)
    assert all(item["child_document_id"] for item in report)


def test_eml_without_attachments_completes_without_warning(test_context):
    context = test_context
    rfq_id = _new_rfq(context, "EML-NONE")
    parent_id = _upload_eml(context, rfq_id)

    parent, children = _wait_for_attachment_processing(context, rfq_id, parent_id)

    assert parent["processing_status"] == "completed"
    assert parent["attachment_report"] == []
    assert not parent["extraction_warning"]
    assert children == []


def test_corrupt_mime_attachment_is_reported_as_needs_attention(test_context):
    context = test_context
    rfq_id = _new_rfq(context, "EML-CORRUPT")
    raw = (
        b"From: customer@example.invalid\r\n"
        b"Subject: Corrupt attachment\r\n"
        b"MIME-Version: 1.0\r\n"
        b"Content-Type: multipart/mixed; boundary=broken\r\n\r\n"
        b"--broken\r\nContent-Type: application/pdf\r\n"
        b"Content-Disposition: attachment; filename=broken.pdf\r\n"
        b"Content-Transfer-Encoding: base64\r\n\r\n"
        b"%%%%not-base64%%%%\r\n--broken--\r\n"
    )
    parent_id = _upload_eml(context, rfq_id, raw=raw)

    parent, children = _wait_for_attachment_processing(context, rfq_id, parent_id)

    assert parent["processing_status"] == "needs_attention"
    assert parent["attachment_report"][0]["filename"] == "broken.pdf"
    assert parent["attachment_report"][0]["mime_type"] == "application/pdf"
    assert parent["attachment_report"][0]["status"] == "skipped"
    assert parent["attachment_report"][0]["reason"]
    assert "broken.pdf" in parent["extraction_warning"]
    assert children == []

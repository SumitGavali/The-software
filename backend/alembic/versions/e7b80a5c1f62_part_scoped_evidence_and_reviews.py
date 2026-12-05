"""add part-scoped extraction, review and evidence records

Revision ID: e7b80a5c1f62
Revises: 98c36ed67e78
"""
import json
from uuid import uuid4

import sqlalchemy as sa
from alembic import op


revision = "e7b80a5c1f62"
down_revision = "98c36ed67e78"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("parts", sa.Column("drawing_number", sa.String(length=160), nullable=True))

    with op.batch_alter_table("part_revisions") as batch:
        batch.add_column(sa.Column("revision_namespace", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("status", sa.String(length=24), nullable=True))
        batch.add_column(sa.Column("superseded_by_revision", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("supersession_evidence_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_part_revisions_supersession_evidence",
            "evidence_references",
            ["supersession_evidence_id"],
            ["id"],
        )
    op.execute("UPDATE part_revisions SET revision_namespace = 'drawing' WHERE revision_namespace IS NULL")
    op.execute("UPDATE part_revisions SET status = 'current' WHERE status IS NULL")
    with op.batch_alter_table("part_revisions") as batch:
        batch.alter_column("revision_namespace", existing_type=sa.String(length=40), nullable=False)
        batch.alter_column("status", existing_type=sa.String(length=24), nullable=False)

    op.create_table(
        "revision_supersessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("organisation_id", sa.String(length=36), nullable=False),
        sa.Column("rfq_id", sa.String(length=36), nullable=False),
        sa.Column("part_id", sa.String(length=36), nullable=False),
        sa.Column("revision_namespace", sa.String(length=40), nullable=False),
        sa.Column("from_revision", sa.String(length=80), nullable=False),
        sa.Column("to_revision", sa.String(length=80), nullable=False),
        sa.Column("evidence_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id"]),
        sa.ForeignKeyConstraint(["rfq_id"], ["rfqs.id"]),
        sa.ForeignKeyConstraint(["part_id"], ["parts.id"]),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence_references.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_revision_supersessions_organisation_id", "revision_supersessions", ["organisation_id"])
    op.create_index("ix_revision_supersessions_rfq_id", "revision_supersessions", ["rfq_id"])
    op.create_index("ix_revision_supersessions_part_id", "revision_supersessions", ["part_id"])
    op.create_index("ix_revision_supersessions_evidence_id", "revision_supersessions", ["evidence_id"])

    with op.batch_alter_table("extracted_fields") as batch:
        batch.add_column(sa.Column("field_scope", sa.String(length=24), nullable=True))
        batch.add_column(sa.Column("association_status", sa.String(length=24), nullable=True))
        batch.add_column(sa.Column("revision_namespace", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("revision_label", sa.String(length=80), nullable=True))
    op.execute(
        "UPDATE extracted_fields SET part_id = NULL, field_scope = 'needs_review', "
        "association_status = 'needs_review', "
        "review_reason = COALESCE(review_reason, 'Legacy part association requires review.')"
    )
    with op.batch_alter_table("extracted_fields") as batch:
        batch.alter_column("field_scope", existing_type=sa.String(length=24), nullable=False)
        batch.alter_column("association_status", existing_type=sa.String(length=24), nullable=False)

    with op.batch_alter_table("gap_findings") as batch:
        batch.drop_constraint("uq_gap_rfq_item", type_="unique")
        batch.add_column(sa.Column("field_scope", sa.String(length=24), nullable=True))
        batch.add_column(sa.Column("evidence_ids", sa.JSON(), nullable=True))
        batch.create_unique_constraint(
            "uq_gap_rfq_item_part",
            ["organisation_id", "rfq_id", "item_id", "part_id"],
        )
    connection = op.get_bind()
    connection.execute(sa.text(
        "UPDATE gap_findings SET field_scope = CASE WHEN part_id IS NULL THEN 'rfq' ELSE 'part' END"
    ))
    for row in connection.execute(sa.text("SELECT id, evidence_id FROM gap_findings")).mappings():
        evidence_ids = json.dumps([row["evidence_id"]] if row["evidence_id"] else [])
        connection.execute(sa.text(
            "UPDATE gap_findings SET evidence_ids = :evidence_ids WHERE id = :id"
        ), {"evidence_ids": evidence_ids, "id": row["id"]})
    with op.batch_alter_table("gap_findings") as batch:
        batch.alter_column("field_scope", existing_type=sa.String(length=24), nullable=False)
        batch.alter_column("evidence_ids", existing_type=sa.JSON(), nullable=False)

    with op.batch_alter_table("conflict_findings") as batch:
        batch.add_column(sa.Column("part_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("field_scope", sa.String(length=24), nullable=True))
        batch.add_column(sa.Column("revision_namespace", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("revision_label", sa.String(length=80), nullable=True))
        batch.create_foreign_key("fk_conflict_findings_part", "parts", ["part_id"], ["id"])
    op.execute(
        "UPDATE conflict_findings SET part_id = NULL, field_scope = 'needs_review', "
        "status = CASE WHEN status = 'open' THEN 'needs_review' ELSE status END, "
        "reason = CASE WHEN status = 'needs_review' THEN "
        "COALESCE(reason, 'Legacy RFQ-wide conflict needs part and revision verification.') ELSE reason END"
    )
    with op.batch_alter_table("conflict_findings") as batch:
        batch.create_index("ix_conflict_findings_part_id", ["part_id"])
        batch.alter_column("field_scope", existing_type=sa.String(length=24), nullable=False)

    with op.batch_alter_table("cost_driver_flags") as batch:
        batch.drop_constraint("uq_flag_match", type_="unique")
        batch.add_column(sa.Column("part_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("requirement_key", sa.String(length=180), nullable=True))
        batch.add_column(sa.Column("revision_namespace", sa.String(length=40), nullable=True))
        batch.add_column(sa.Column("revision_label", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("duplicate_of_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key("fk_cost_driver_flags_part", "parts", ["part_id"], ["id"])
        batch.create_foreign_key(
            "fk_cost_driver_flags_duplicate", "cost_driver_flags", ["duplicate_of_id"], ["id"]
        )
    op.execute("UPDATE cost_driver_flags SET requirement_key = '' WHERE requirement_key IS NULL")
    with op.batch_alter_table("cost_driver_flags") as batch:
        batch.alter_column("requirement_key", existing_type=sa.String(length=180), nullable=False)
    op.create_index(
        "ix_flags_scope",
        "cost_driver_flags",
        ["organisation_id", "rfq_id", "part_id", "rule_id", "requirement_key", "revision_namespace", "revision_label"],
    )
    op.create_index("ix_cost_driver_flags_part_id", "cost_driver_flags", ["part_id"])
    op.create_table(
        "cost_driver_flag_evidence",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("organisation_id", sa.String(length=36), nullable=False),
        sa.Column("flag_id", sa.String(length=36), nullable=False),
        sa.Column("evidence_id", sa.String(length=36), nullable=False),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id"]),
        sa.ForeignKeyConstraint(["flag_id"], ["cost_driver_flags.id"]),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence_references.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organisation_id", "flag_id", "evidence_id", name="uq_flag_evidence"),
    )
    op.create_index("ix_cost_driver_flag_evidence_organisation_id", "cost_driver_flag_evidence", ["organisation_id"])
    op.create_index("ix_cost_driver_flag_evidence_flag_id", "cost_driver_flag_evidence", ["flag_id"])
    op.create_index("ix_cost_driver_flag_evidence_evidence_id", "cost_driver_flag_evidence", ["evidence_id"])
    for row in connection.execute(sa.text(
        "SELECT organisation_id, id, evidence_id FROM cost_driver_flags WHERE evidence_id IS NOT NULL"
    )).mappings():
        connection.execute(sa.text(
            "INSERT INTO cost_driver_flag_evidence (id, organisation_id, flag_id, evidence_id) "
            "VALUES (:id, :organisation_id, :flag_id, :evidence_id)"
        ), {
            "id": str(uuid4()),
            "organisation_id": row["organisation_id"],
            "flag_id": row["id"],
            "evidence_id": row["evidence_id"],
        })

    with op.batch_alter_table("revision_comparisons") as batch:
        batch.add_column(sa.Column("part_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("from_revision_label", sa.String(length=80), nullable=True))
        batch.add_column(sa.Column("to_revision_label", sa.String(length=80), nullable=True))
        batch.create_foreign_key("fk_revision_comparisons_part", "parts", ["part_id"], ["id"])
    op.create_index("ix_revision_comparisons_part_id", "revision_comparisons", ["part_id"])

    with op.batch_alter_table("revision_change_items") as batch:
        batch.add_column(sa.Column("document_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("affected_fields", sa.JSON(), nullable=True))
        batch.create_foreign_key(
            "fk_revision_change_items_document", "source_documents", ["document_id"], ["id"]
        )
    op.execute("UPDATE revision_change_items SET affected_fields = '[]' WHERE affected_fields IS NULL")
    with op.batch_alter_table("revision_change_items") as batch:
        batch.alter_column("affected_fields", existing_type=sa.JSON(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("revision_change_items") as batch:
        batch.drop_constraint("fk_revision_change_items_document", type_="foreignkey")
        batch.drop_column("affected_fields")
        batch.drop_column("document_id")
    op.drop_index("ix_revision_comparisons_part_id", table_name="revision_comparisons")
    with op.batch_alter_table("revision_comparisons") as batch:
        batch.drop_constraint("fk_revision_comparisons_part", type_="foreignkey")
        batch.drop_column("to_revision_label")
        batch.drop_column("from_revision_label")
        batch.drop_column("part_id")
    op.drop_index("ix_cost_driver_flag_evidence_evidence_id", table_name="cost_driver_flag_evidence")
    op.drop_index("ix_cost_driver_flag_evidence_flag_id", table_name="cost_driver_flag_evidence")
    op.drop_index("ix_cost_driver_flag_evidence_organisation_id", table_name="cost_driver_flag_evidence")
    op.drop_table("cost_driver_flag_evidence")
    op.drop_index("ix_flags_scope", table_name="cost_driver_flags")
    op.drop_index("ix_cost_driver_flags_part_id", table_name="cost_driver_flags")
    with op.batch_alter_table("cost_driver_flags") as batch:
        batch.drop_constraint("fk_cost_driver_flags_duplicate", type_="foreignkey")
        batch.drop_constraint("fk_cost_driver_flags_part", type_="foreignkey")
        batch.drop_column("duplicate_of_id")
        batch.drop_column("revision_label")
        batch.drop_column("revision_namespace")
        batch.drop_column("requirement_key")
        batch.drop_column("part_id")
        batch.create_unique_constraint("uq_flag_match", ["organisation_id", "rfq_id", "rule_id", "evidence_id"])
    with op.batch_alter_table("conflict_findings") as batch:
        batch.drop_index("ix_conflict_findings_part_id")
        batch.drop_constraint("fk_conflict_findings_part", type_="foreignkey")
        batch.drop_column("revision_label")
        batch.drop_column("revision_namespace")
        batch.drop_column("field_scope")
        batch.drop_column("part_id")
    with op.batch_alter_table("gap_findings") as batch:
        batch.drop_constraint("uq_gap_rfq_item_part", type_="unique")
        batch.drop_column("evidence_ids")
        batch.drop_column("field_scope")
        batch.create_unique_constraint("uq_gap_rfq_item", ["organisation_id", "rfq_id", "item_id"])
    with op.batch_alter_table("extracted_fields") as batch:
        batch.drop_column("revision_label")
        batch.drop_column("revision_namespace")
        batch.drop_column("association_status")
        batch.drop_column("field_scope")
    op.drop_index("ix_revision_supersessions_evidence_id", table_name="revision_supersessions")
    op.drop_index("ix_revision_supersessions_part_id", table_name="revision_supersessions")
    op.drop_index("ix_revision_supersessions_rfq_id", table_name="revision_supersessions")
    op.drop_index("ix_revision_supersessions_organisation_id", table_name="revision_supersessions")
    op.drop_table("revision_supersessions")
    with op.batch_alter_table("part_revisions") as batch:
        batch.drop_constraint("fk_part_revisions_supersession_evidence", type_="foreignkey")
        batch.drop_column("supersession_evidence_id")
        batch.drop_column("superseded_by_revision")
        batch.drop_column("status")
        batch.drop_column("revision_namespace")
    op.drop_column("parts", "drawing_number")

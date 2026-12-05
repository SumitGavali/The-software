"""track extracted EML attachments and their source email

Revision ID: f2a91c6d4e08
Revises: e7b80a5c1f62
"""
import sqlalchemy as sa
from alembic import op


revision = "f2a91c6d4e08"
down_revision = "e7b80a5c1f62"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("source_documents") as batch:
        batch.add_column(sa.Column("parent_document_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("attachment_report", sa.JSON(), nullable=True))
        batch.create_foreign_key(
            "fk_source_documents_parent_document",
            "source_documents",
            ["parent_document_id"],
            ["id"],
        )
    op.execute("UPDATE source_documents SET attachment_report = '[]' WHERE attachment_report IS NULL")
    with op.batch_alter_table("source_documents") as batch:
        batch.alter_column("attachment_report", existing_type=sa.JSON(), nullable=False)
    op.create_index(
        "ix_source_documents_parent_document_id",
        "source_documents",
        ["parent_document_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_source_documents_parent_document_id", table_name="source_documents")
    with op.batch_alter_table("source_documents") as batch:
        batch.drop_constraint("fk_source_documents_parent_document", type_="foreignkey")
        batch.drop_column("attachment_report")
        batch.drop_column("parent_document_id")

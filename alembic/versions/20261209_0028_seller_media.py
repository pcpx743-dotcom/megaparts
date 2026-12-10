"""Seller pictures (app/media.py): the shop logo and photos of each part a seller lists.

Revision ID: 20261209_0028
Revises: 20261208_0027
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261209_0028"
down_revision: str | None = "20261208_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "media_images",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("supplier_id", sa.BigInteger(), sa.ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("content_type", sa.String(40), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("thumb", sa.LargeBinary(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("kind", "owner_id", "position", name="uq_media_owner_position"),
    )
    op.create_index("ix_media_images_owner_id", "media_images", ["owner_id"])
    op.create_index("ix_media_images_supplier_id", "media_images", ["supplier_id"])
    op.add_column("suppliers", sa.Column("logo_version", sa.Integer()))
    op.add_column("supplier_offers", sa.Column("photo_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("supplier_offers", sa.Column("photo_version", sa.Integer()))


def downgrade() -> None:
    op.drop_column("supplier_offers", "photo_version")
    op.drop_column("supplier_offers", "photo_count")
    op.drop_column("suppliers", "logo_version")
    op.drop_index("ix_media_images_supplier_id", table_name="media_images")
    op.drop_index("ix_media_images_owner_id", table_name="media_images")
    op.drop_table("media_images")

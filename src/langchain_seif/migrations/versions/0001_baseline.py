"""Baseline schema for langchain-seif (c20-decision-2026-12-28-sweep-lote-2#26).

Revision ID: 0001_baseline
Revises: None
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from langchain_seif import models  # noqa: F401
from langchain_seif.database import Base

revision: str = "0001_baseline"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    """Keep adopted and baseline tables intact; the first revision owns no safe drops."""

"""Many new rows must go to the database in one statement (PLAN.md §25.1: a commit of 5,000
rows in under 10 seconds)."""

from __future__ import annotations

import pytest
from sqlalchemy import UUID, Table

import app.models.account
import app.models.advisory
import app.models.client
import app.models.holder
import app.models.holdings
import app.models.instrument
import app.models.job
import app.models.product
import app.models.report
import app.models.template_version
import app.models.upload
import app.models.user  # noqa: F401
from app.db.base import Base

KEYED = [
    t
    for t in Base.metadata.sorted_tables
    if "id" in t.c and t.c.id.primary_key and isinstance(t.c.id.type, UUID)
]


def test_the_tables_are_found() -> None:
    assert len(KEYED) >= 20


@pytest.mark.parametrize("table", KEYED, ids=lambda t: t.name)
def test_ids_are_made_here_and_mark_the_rows(table: Table) -> None:
    """Without both, SQLAlchemy silently inserts row by row."""
    assert table.c.id.default is not None
    assert table.c.id._insert_sentinel

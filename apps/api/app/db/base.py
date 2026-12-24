"""Declarative base with a fixed naming convention, so Alembic names constraints predictably.

Primary keys are UUIDs made here (`default=uuid.uuid4`) as well as by the database, and marked
`insert_sentinel`: only with both does SQLAlchemy insert many rows in one statement. Otherwise
it sends them one by one, which is slow for an upload of thousands of lines.
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

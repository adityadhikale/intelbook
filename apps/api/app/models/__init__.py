"""SQLAlchemy models for ib_ tables. Import every model here so Alembic sees them."""

from app.models.account import Account
from app.models.audit import AuditLog
from app.models.client import Client, ClientBusinessLine
from app.models.holder import Holder
from app.models.instrument import Instrument, InstrumentAlias
from app.models.job import Job
from app.models.product import ClientInvestment, FeeSchedule, Product
from app.models.setting import Setting
from app.models.upload import Upload, UploadIssue
from app.models.user import User, UserSession

__all__ = [
    "Account",
    "AuditLog",
    "Client",
    "ClientBusinessLine",
    "ClientInvestment",
    "FeeSchedule",
    "Holder",
    "Instrument",
    "InstrumentAlias",
    "Job",
    "Product",
    "Setting",
    "Upload",
    "UploadIssue",
    "User",
    "UserSession",
]

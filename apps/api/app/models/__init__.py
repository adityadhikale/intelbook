"""SQLAlchemy models for ib_ tables. Import every model here so Alembic sees them."""

from app.models.account import Account
from app.models.advisory import (
    ActionItem,
    AllocationPlan,
    AllocationPlanLine,
    ClientView,
    DataRequest,
    FirmView,
    ReconciliationNote,
    ReviewNote,
)
from app.models.audit import AuditLog
from app.models.client import Client, ClientBusinessLine
from app.models.derived import DailyValue, PerformanceCache
from app.models.holder import Holder
from app.models.holdings import CashFlow, HoldingLine, PmsStatementSummary, Snapshot
from app.models.instrument import Instrument, InstrumentAlias
from app.models.job import Job
from app.models.market import (
    Benchmark,
    BenchmarkValue,
    FxRate,
    MarketDataRun,
    MarketHoliday,
    Price,
)
from app.models.product import ClientInvestment, FeeSchedule, Product, ProductNav
from app.models.report import Report
from app.models.setting import Setting
from app.models.template_version import TemplateVersion
from app.models.upload import Upload, UploadBatch, UploadChange, UploadIssue
from app.models.user import User, UserSession

__all__ = [
    "Account",
    "ActionItem",
    "AllocationPlan",
    "AllocationPlanLine",
    "AuditLog",
    "Benchmark",
    "BenchmarkValue",
    "CashFlow",
    "Client",
    "ClientBusinessLine",
    "ClientInvestment",
    "ClientView",
    "DailyValue",
    "DataRequest",
    "FeeSchedule",
    "FirmView",
    "FxRate",
    "Holder",
    "HoldingLine",
    "Instrument",
    "InstrumentAlias",
    "Job",
    "MarketDataRun",
    "MarketHoliday",
    "PerformanceCache",
    "PmsStatementSummary",
    "Price",
    "Product",
    "ProductNav",
    "ReconciliationNote",
    "Report",
    "ReviewNote",
    "Setting",
    "Snapshot",
    "TemplateVersion",
    "Upload",
    "UploadBatch",
    "UploadChange",
    "UploadIssue",
    "User",
    "UserSession",
]

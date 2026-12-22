"""Builds a template download for a client (PLAN.md §9.5, M3).

Blank: empty sheets, the global lists and, when the client exists, its Client ID. Current data
and next update: the client, its holders (PAN masked), accounts and the products and fee terms
now in force, and the live advisory rows with their IDs. Holdings and cash flows fill in as
their tables arrive (snapshots, Phase 1 week 5). The download is audited (TEMPLATE_EXPORT).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.holder import Holder
from app.models.product import ClientInvestment, FeeSchedule, Product
from app.models.user import User
from app.services import clients as clients_service
from app.services.advisory import held_advisory
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.template_holdings import held_holdings
from app.template.spec import LoadedSpec
from app.template.writer import (
    Mode,
    TemplateData,
    TemplateRequest,
    template_filename,
    write_template,
)

PAN_MASK = "XXXXXX"


async def _lists(db: AsyncSession) -> dict[str, list[str]]:
    products = (
        await db.execute(
            select(Product.name).where(Product.is_deleted.is_(False), Product.status == "active")
        )
    ).scalars()
    users = (
        await db.execute(
            select(User.full_name).where(User.is_active.is_(True)).order_by(User.full_name)
        )
    ).scalars()
    return {"products": sorted(set(products)), "users": list(dict.fromkeys(users))}


async def current_data(db: AsyncSession, client_id: uuid.UUID) -> TemplateData:
    """The client, holders, accounts and products as the template shows them now."""
    return await _data(db, client_id)


async def _data(db: AsyncSession, client_id: uuid.UUID) -> TemplateData:
    row = await clients_service.get_client(db, client_id)
    client = row.client
    holders = (
        (
            await db.execute(
                select(Holder)
                .where(Holder.client_id == client_id, Holder.is_deleted.is_(False))
                .order_by(Holder.holder_code)
            )
        )
        .scalars()
        .all()
    )
    holder_code = {h.id: h.holder_code for h in holders}
    accounts = (
        await db.execute(
            select(Account, Product.name)
            .outerjoin(Product, Product.id == Account.product_id)
            .where(Account.client_id == client_id, Account.is_deleted.is_(False))
            .order_by(Account.account_code)
        )
    ).all()
    account_code = {a.id: a.account_code for a, _ in accounts}
    investments = (
        await db.execute(
            select(ClientInvestment, Product.name)
            .join(Product, Product.id == ClientInvestment.product_id)
            .where(
                ClientInvestment.account_id.in_(list(account_code)),
                ClientInvestment.is_deleted.is_(False),
            )
            .order_by(ClientInvestment.start_date)
        )
    ).all()
    fees = (
        (
            await db.execute(
                select(FeeSchedule).where(
                    FeeSchedule.scope.in_(("client_investment", "crest_client")),
                    FeeSchedule.scope_id.in_([i.id for i, _ in investments] + [client_id]),
                    FeeSchedule.effective_to.is_(None),
                    FeeSchedule.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    by_scope = {(f.scope, f.scope_id, f.fee_party): f for f in fees}

    products: list[dict[str, Any]] = []
    crest = by_scope.get(("crest_client", client_id, "crest"))
    for inv, product_name in investments:
        own = by_scope.get(("client_investment", inv.id, "product_manager"))
        crest_own = by_scope.get(("client_investment", inv.id, "crest"))
        line: dict[str, Any] = {
            "account_code": account_code[inv.account_id],
            "product": product_name,
            "start_date": inv.start_date,
            "end_date": inv.end_date,
            "committed_amount": inv.committed_amount,
            "subscribed_amount": inv.subscribed_amount,
        }
        if own is not None:
            line.update(
                operation_fee_pct=own.operation_fee_pct,
                management_fee_pct=own.management_fee_pct,
                performance_fee_pct=own.performance_fee_pct,
                hurdle_pct=own.hurdle_pct,
                high_water_mark=own.high_water_mark,
                effective_from=own.effective_from,
            )
        # CREST's own fee: this investment's, else the client's.
        crest_terms = crest_own or crest
        if crest_terms is not None and crest_terms.management_fee_pct is not None:
            line["crest_fee_pct"] = crest_terms.management_fee_pct
            line.setdefault("effective_from", crest_terms.effective_from)
        products.append(line)
    return TemplateData(
        client={
            "name": client.name,
            "client_type": client.client_type,
            "relationship_manager": row.manager.full_name if row.manager else None,
            "risk_profile": client.risk_profile,
            "onboarding_date": client.onboarding_date,
            "status": client.status,
            "notes": client.notes,
        },
        tables={
            "Holders": [
                {
                    "holder_code": h.holder_code,
                    "name": h.name,
                    "holder_type": h.holder_type,
                    "relation": h.relation,
                    "pan": f"{PAN_MASK}{h.pan_last_four}" if h.pan_last_four else None,
                    "date_of_birth": h.date_of_birth,
                    "tax_status": h.tax_status,
                    "notes": h.notes,
                }
                for h in holders
            ],
            "Accounts": [
                {
                    "account_code": a.account_code,
                    "holder_code": holder_code.get(a.holder_id),
                    "label": a.label,
                    "account_type": a.account_type,
                    "provider": a.provider,
                    "external_ref": a.external_ref,
                    "depository": a.depository,
                    "currency": a.currency,
                    "is_advised": a.is_advised,
                    "product": product_name,
                    "sleeve": a.sleeve,
                    "status": a.status,
                    "opened_on": a.opened_on,
                    "closed_on": a.closed_on,
                    "notes": a.notes,
                }
                for a, product_name in accounts
            ],
            "Products & Fees": products,
            **await held_advisory(db, client_id),
        },
    )


async def export_template(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    loaded: LoadedSpec,
    *,
    mode: Mode,
    client_id: uuid.UUID | None,
) -> tuple[str, bytes]:
    """The file name and bytes. Audited, because the file holds client data."""
    now = datetime.now(UTC)
    lists = await _lists(db)
    if client_id is None:
        if mode != "blank":
            raise ValueError("a pre-filled template is made for a client")
        request = TemplateRequest(mode=mode, exported_by=str(auth.user.id), lists=lists, now=now)
        name = template_filename(None, mode, now.date())
        return name, write_template(loaded, request)
    row = await clients_service.get_client(db, client_id)
    data = TemplateData() if mode == "blank" else await _data(db, client_id)
    if mode != "blank":
        holdings = await held_holdings(db, client_id, loaded.spec, next_update=mode == "next")
        data = TemplateData(client=data.client, tables={**data.tables, **holdings})
    request = TemplateRequest(
        mode=mode,
        client_code=row.client.client_code,
        data_version=row.client.data_version,
        exported_by=str(auth.user.id),
        lists=lists,
        data=data,
        now=now,
    )
    content = write_template(loaded, request)
    await write_audit(
        db,
        AuditEvent(
            event_type="TEMPLATE_EXPORT",
            entity_type="client",
            entity_id=client_id,
            client_id=client_id,
            user_id=auth.user.id,
            session_id=auth.session.id,
            after_state={"mode": mode, "template_version": loaded.spec.version},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )
    await db.commit()
    return template_filename(row.client.client_code, mode, now.date()), content

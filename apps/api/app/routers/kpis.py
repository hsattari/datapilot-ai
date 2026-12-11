"""KPI definitions and the scorecard. Defining or changing a KPI needs analyst or admin; everyone can read the scorecard
(each figure is still governed by what that person is allowed to query)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Principal, get_principal, require_writer
from ..services import kpis
from ..services.common import audit, owned

router = APIRouter(prefix="/api/v1")


@router.get("/kpis")
def scorecard(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return kpis.scorecard(db, p)


def _check_runs(db: Session, p: Principal, k: m.Kpi) -> None:
    r = kpis.evaluate(db, p, k)
    if r["status"] == "unavailable":
        raise HTTPException(422, r["message"])


@router.post("/kpis", status_code=201)
def create(body: dict, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    if db.scalar(select(func.count()).select_from(m.Kpi).where(m.Kpi.tenant_id == p.tenant_id)) >= kpis.MAX_KPIS:
        raise HTTPException(429, f"At most {kpis.MAX_KPIS} KPIs per workspace.")
    try:
        k = m.Kpi(tenant_id=p.tenant_id, created_by=p.user_id, **kpis.validate(db, p.tenant_id, body))
    except kpis.KpiInvalid as e:
        raise HTTPException(422, str(e)) from None
    _check_runs(db, p, k)
    db.add(k)
    audit(db, p, "kpi.created", name=k.name, metric=k.metric, target=k.target)
    db.commit()
    return kpis.evaluate(db, p, k)


@router.put("/kpis/{kpi_id}")
def update(kpi_id: str, body: dict, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    k = owned(db, m.Kpi, kpi_id, p.tenant_id)
    try:
        for f, v in kpis.validate(db, p.tenant_id, body, existing=k).items():
            setattr(k, f, v)
    except kpis.KpiInvalid as e:
        raise HTTPException(422, str(e)) from None
    _check_runs(db, p, k)
    audit(db, p, "kpi.updated", name=k.name, target=k.target)
    db.commit()
    return kpis.evaluate(db, p, k)


@router.delete("/kpis/{kpi_id}", status_code=204)
def delete(kpi_id: str, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    k = owned(db, m.Kpi, kpi_id, p.tenant_id)
    audit(db, p, "kpi.deleted", name=k.name)
    db.delete(k)
    db.commit()


# ---------------------------------------------------------------- report library

LIBRARY = [
    ("revenue_month", "Revenue", "Net revenue by month", "net_revenue", "Net revenue by month", "How sales moved month by month."),
    ("revenue_product", "Revenue", "Net revenue by product", "net_revenue", "Net revenue by product", "Which products bring in the money."),
    ("revenue_region", "Revenue", "Net revenue by region", "net_revenue", "Net revenue by region", "Where sales come from."),
    ("revenue_customer", "Customers", "Net revenue by customer", "net_revenue", "Net revenue by customer", "Your biggest customers and how dependent you are on them."),
    ("revenue_segment", "Customers", "Net revenue by customer segment", "net_revenue", "Net revenue by segment", "Which customer groups buy the most (needs a customer list with segments)."),
    ("revenue_category", "Revenue", "Net revenue by product category", "net_revenue", "Net revenue by category", "Sales by product family (needs a product list with categories)."),
    ("revenue_recent", "Revenue", "Net revenue by product for the last 3 months", "net_revenue", "Recent revenue by product", "What is selling now."),
    ("revenue_product_month", "Revenue", "Net revenue by product for each month", "net_revenue", "Revenue by product and month", "Product trends side by side."),
    ("profit_month", "Profit", "Gross profit by month", "gross_profit", "Gross profit by month", "Whether profit keeps pace with sales."),
    ("profit_product", "Profit", "Gross profit by product", "gross_profit", "Gross profit by product", "Which products really make money."),
    ("profit_region", "Profit", "Gross profit by region", "gross_profit", "Gross profit by region", "Where profit is made."),
    ("profit_customer", "Profit", "Gross profit by customer", "gross_profit", "Gross profit by customer", "Customers worth keeping."),
    ("orders_month", "Orders", "Orders by month", "orders", "Orders by month", "Volume of business over time."),
    ("orders_region", "Orders", "Orders by region", "orders", "Orders by region", "Activity by area."),
    ("why_revenue", "Explain", "Why did net revenue change?", "net_revenue", "Why did net revenue change?", "What drove the latest change, split by product, region and customer."),
    ("why_profit", "Explain", "Why did gross profit change?", "gross_profit", "Why did gross profit change?", "What drove the change in profit."),
]


@router.get("/reports/library")
def library(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    """Ready-made report questions. 'available' is false while the metric behind one is not approved yet."""
    approved = {x.name for x in db.scalars(select(m.Metric).where(m.Metric.tenant_id == p.tenant_id, m.Metric.status == "approved"))}
    return [{"key": k, "category": c, "question": q, "metric": met, "title": t, "description": d, "available": met in approved}
            for k, c, q, met, t, d in LIBRARY] + [{"key": "scorecard", "category": "KPIs", "question": None, "metric": None,
                                                    "title": "KPI scorecard", "description": "Every KPI you defined, against its target. Can be e-mailed weekly or monthly.",
                                                    "available": True}]


@router.post("/reports/scorecard", status_code=201)
def save_scorecard(p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Save the KPI scorecard as a report (so it can be run, e-mailed on a schedule, or sent now)."""
    r = m.Report(tenant_id=p.tenant_id, title="KPI scorecard", question="KPI scorecard", plan={"intent": "scorecard"}, created_by=p.user_id)
    db.add(r)
    audit(db, p, "report.created", title=r.title)
    db.commit()
    return {"id": r.id, "title": r.title}

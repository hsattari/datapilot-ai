"""Data-source health, refresh expectations and management summaries (always scoped to the caller's organisation)."""
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Principal, get_principal, require_writer
from ..services import health, insights, recommendations, summaries
from ..services.common import audit, owned
from ..services.query_engine import QueryRejected

router = APIRouter(prefix="/api/v1")


@router.get("/health")
def get_health(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return {"sources": health.sources(db, p.tenant_id), "issues": health.issues(db, p.tenant_id)}


class SourcePatch(BaseModel):
    expected_every_days: int | None = Field(default=None, ge=0, le=365)   # 0 or null = no expectation


@router.patch("/data-sources/{source_id}")
def patch_source(source_id: str, body: SourcePatch, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    s = owned(db, m.DataSource, source_id, p.tenant_id)
    s.expected_every_days = body.expected_every_days or None
    audit(db, p, "source.updated", source_id=s.id, expected_every_days=s.expected_every_days)
    db.commit()
    return {"id": s.id, "name": s.name, "expected_every_days": s.expected_every_days}


def _json(x: m.Summary, full: bool = True) -> dict:
    out = {"id": x.id, "kind": x.kind, "period_start": x.period_start, "period_end": x.period_end,
           "created_at": x.created_at.isoformat(), "headline": (x.content or {}).get("headline")}
    if full:
        out["content"] = x.content
    return out


@router.get("/summaries")
def list_summaries(p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    rows = db.scalars(select(m.Summary).where(m.Summary.tenant_id == p.tenant_id)
                      .order_by(m.Summary.period_start.desc(), m.Summary.created_at.desc()).limit(12)).all()
    return [_json(x, full=False) for x in rows]


@router.get("/summaries/{summary_id}")
def get_summary(summary_id: str, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return _json(owned(db, m.Summary, summary_id, p.tenant_id))


@router.post("/summaries/generate", status_code=201)
def generate_summary(p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """A summary of the last 7 days on request (the worker also creates one each week)."""
    end = date.today()
    row = summaries.upsert(db, p.tenant_id, "on_demand", end - timedelta(days=6), end)
    if row is None:
        raise HTTPException(422, "There is nothing to summarise yet: upload data and build the model first.")
    audit(db, p, "summary.generated", summary_id=row.id)
    db.commit()
    return _json(row)


@router.get("/recommendations")
def get_recommendations(include_dismissed: bool = False, p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    return recommendations.build(db, p, include_dismissed)


class ActionIn(BaseModel):
    status: Literal["open", "acted", "dismissed"]
    note: str | None = Field(default=None, max_length=300)


@router.put("/recommendations/{rec_id:path}/status")
def set_recommendation_status(rec_id: str, body: ActionIn, p: Principal = Depends(require_writer), db: Session = Depends(get_db)):
    """Record what the team did. Only ids the engine can produce are accepted, so the table cannot be filled with junk."""
    current = {r["id"] for r in recommendations.build(db, p, include_dismissed=True)["recommendations"]}
    if rec_id not in current:
        raise HTTPException(404, "That recommendation does not apply any more")
    row = db.scalar(select(m.RecommendationAction).where(m.RecommendationAction.tenant_id == p.tenant_id,
                                                         m.RecommendationAction.rec_id == rec_id))
    if row is None:
        row = m.RecommendationAction(tenant_id=p.tenant_id, rec_id=rec_id, status=body.status)
        db.add(row)
    row.status, row.note, row.user_id, row.updated_at = body.status, (body.note or "").strip() or None, p.user_id, datetime.now(timezone.utc)
    audit(db, p, "recommendation.status", rec_id=rec_id, status=body.status)
    db.commit()
    return {"id": rec_id, "status": row.status, "note": row.note}


@router.get("/forecast")
def get_forecast(metric: str, months: int = 3, method: str = "auto", p: Principal = Depends(get_principal), db: Session = Depends(get_db)):
    try:
        return insights.forecast(db, p, metric, months, method)
    except insights.NotEnoughData as e:
        raise HTTPException(422, str(e)) from None
    except QueryRejected as e:
        raise HTTPException(422, str(e)) from None

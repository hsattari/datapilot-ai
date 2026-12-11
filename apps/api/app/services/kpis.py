"""KPI scorecard: customer-defined targets on approved metrics (or on a ratio of two), judged on complete months.

Every number comes from the same governed engine as the rest of the product (approval, scope, classification and the
caller's role are re-checked on each run), so a KPI can never show a figure the person could not otherwise ask for.
"""
from datetime import date
from math import isfinite

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..deps import Principal
from . import insights
from .query_engine import QueryRejected

MAX_KPIS = 25
UNITS = ("number", "percent", "currency")


class KpiInvalid(ValueError):
    pass


def _status(value: float, target: float, direction: str, warn: float) -> tuple[str, float | None]:
    """(status, attainment). Attainment 1.0 = exactly on target; for 'lower is better' it is target / value."""
    if direction == "higher":
        att = value / target if target > 0 else None
        ok = value >= target
    else:
        att = target / value if value > 0 else None
        ok = value <= target
    if ok:
        return "on_track", att
    if att is not None and att >= warn:
        return "at_risk", att
    return "off_track", att


def _monthly(db: Session, p: Principal, k: m.Kpi) -> tuple[dict[str, float], date | None, list[str]]:
    a, ra = insights._series(db, p, k.metric)
    caveats = list(ra.get("caveats", []))[:2]
    fr = ra.get("freshness") or {}
    latest = date.fromisoformat(fr["latest_order_date"]) if fr.get("latest_order_date") else None
    if not k.denominator_metric:
        return a, latest, caveats
    b, _ = insights._series(db, p, k.denominator_metric)
    out = {mo: a[mo] / b[mo] for mo in a if b.get(mo)}          # a month without a denominator has no ratio
    return out, latest, caveats


def evaluate(db: Session, p: Principal, k: m.Kpi) -> dict:
    base = {"id": k.id, "name": k.name, "description": k.description, "metric": k.metric, "denominator_metric": k.denominator_metric,
            "unit": k.unit, "target": k.target, "direction": k.direction, "owner": k.owner}
    scale = 100.0 if k.unit == "percent" and k.denominator_metric else 1.0
    try:
        series, latest, caveats = _monthly(db, p, k)
    except QueryRejected as e:
        return {**base, "status": "unavailable", "message": str(e)}
    except Exception:  # noqa: BLE001 - e.g. no approved model yet
        return {**base, "status": "unavailable", "message": "There is no approved data for this KPI right now."}
    months, excluded = insights.complete_months(series, latest)
    months = [x for x in months if x in series]
    if not months:
        return {**base, "status": "no_data", "message": "No complete month of data yet."}
    vals = [series[x] * scale for x in months]
    status, att = _status(vals[-1], k.target, k.direction, k.warn_ratio)
    prev = vals[-2] if len(vals) > 1 else None
    change = ((vals[-1] - prev) / abs(prev) * 100) if prev not in (None, 0) else None
    return {**base, "status": status, "month": months[-1], "value": round(vals[-1], 4), "previous": None if prev is None else round(prev, 4),
            "change_pct": None if change is None else round(change, 1), "attainment": None if att is None else round(att, 3),
            "trend": [{"month": mo, "value": round(v, 4)} for mo, v in zip(months[-6:], vals[-6:])],
            "caveats": caveats + ([f"{excluded} is still in progress and is not counted."] if excluded else [])}


def scorecard(db: Session, p: Principal) -> dict:
    rows = db.scalars(select(m.Kpi).where(m.Kpi.tenant_id == p.tenant_id).order_by(m.Kpi.name)).all()
    items = [evaluate(db, p, k) for k in rows]
    counts = {s: sum(1 for i in items if i["status"] == s) for s in ("on_track", "at_risk", "off_track", "no_data", "unavailable")}
    return {"kpis": items, "counts": counts}


def validate(db: Session, tenant_id: str, body: dict, existing: m.Kpi | None = None) -> dict:
    name = str(body.get("name", "")).strip()
    if not 1 <= len(name) <= 80:
        raise KpiInvalid("Give the KPI a name (up to 80 characters).")
    dup = db.scalar(select(m.Kpi).where(m.Kpi.tenant_id == tenant_id, m.Kpi.name == name))
    if dup is not None and (existing is None or dup.id != existing.id):
        raise KpiInvalid("A KPI with this name already exists.")
    approved = {x.name for x in db.scalars(select(m.Metric).where(m.Metric.tenant_id == tenant_id, m.Metric.status == "approved"))}
    metric, den = body.get("metric"), body.get("denominator_metric") or None
    if metric not in approved:
        raise KpiInvalid("Pick an approved metric (a metric that is waiting for approval cannot carry a KPI yet).")
    if den is not None and (den not in approved or den == metric):
        raise KpiInvalid("The metric to divide by must be a different approved metric.")
    unit = body.get("unit", "number")
    if unit not in UNITS:
        raise KpiInvalid("Unit is number, percent or currency.")
    if unit == "percent" and not den:
        raise KpiInvalid("A percent KPI divides one metric by another (for example gross profit by net revenue).")
    direction = body.get("direction", "higher")
    if direction not in ("higher", "lower"):
        raise KpiInvalid("Direction is higher or lower.")
    try:
        target, warn = float(body.get("target")), float(body.get("warn_ratio", 0.9))
    except (TypeError, ValueError):
        raise KpiInvalid("The target must be a number.") from None
    if not isfinite(target) or abs(target) > 1e15:
        raise KpiInvalid("That target is not usable.")
    if not 0.5 <= warn <= 0.99:
        raise KpiInvalid("The at-risk threshold is between 0.5 and 0.99 of the target.")
    desc, owner = (body.get("description") or "").strip()[:300] or None, (body.get("owner") or "").strip()[:120] or None
    return {"name": name, "description": desc, "metric": metric, "denominator_metric": den, "unit": unit, "target": target,
            "direction": direction, "warn_ratio": warn, "owner": owner}

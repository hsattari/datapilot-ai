"""Driver analysis ("why did it change?") and automatic insights, computed only from approved metrics.

Everything here is arithmetic on the same governed query path as every other answer (run_plan): no model decides
numbers. The output is a decomposition, not an explanation of cause, and says so. A month that may still be
incomplete is excluded and named, history that is too short is refused, and numbers that do not reconcile are
disclosed.
"""
import statistics
from calendar import monthrange
from datetime import date

from sqlalchemy.orm import Session

from ..deps import Principal
from .common import run_plan
from .query_engine import Plan, QueryRejected

DIMENSIONS = ["product", "region", "customer", "category", "segment"]
TOP_DRIVERS = 5
ANOMALY_Z = 2.0
BASELINE_MONTHS = 6
MIN_BASELINE = 4


class NotEnoughData(Exception):
    """The question is valid but the data cannot support it; the message is shown to the person."""


def _ym(s: str) -> tuple[int, int]:
    return int(s[:4]), int(s[5:7])


def _month_range(first: str, last: str) -> list[str]:
    (y, m), (y2, m2) = _ym(first), _ym(last)
    out = []
    while (y, m) <= (y2, m2):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _label(months: list[str]) -> str:
    return months[0] if len(months) == 1 else f"{months[0]} to {months[-1]}"


def _num(v) -> float:
    return float(v) if v is not None else 0.0


def complete_months(series: dict[str, float], latest: date | None) -> tuple[list[str], str | None]:
    """Calendar months from the first to the last month with data. The month of the latest order is excluded unless
    that order is on the last day of the month (otherwise the month may be partial). Returns (months, excluded)."""
    if not series:
        return [], None
    months = _month_range(min(series), max(series))
    excluded = None
    if latest is not None:
        ly, lm = latest.year, latest.month
        last = f"{ly:04d}-{lm:02d}"
        if months and months[-1] == last and latest.day < monthrange(ly, lm)[1]:
            excluded = months.pop()
    return months, excluded


def _series(db: Session, p: Principal, metric: str) -> tuple[dict[str, float], dict]:
    res = run_plan(db, p, Plan(intent="compare_metric_over_time", metric=metric, dimensions=["month"],
                               visualization="table"))
    return {str(r[0]): _num(r[1]) for r in res["rows"] if r[0] is not None}, res


def _anomaly(values: list[float], months: list[str]) -> dict | None:
    """Latest complete month against up to six before it; needs at least four to say anything."""
    if len(values) < MIN_BASELINE + 1:
        return None
    base = values[-1 - BASELINE_MONTHS:-1]
    if len(base) < MIN_BASELINE:
        return None
    sd = statistics.pstdev(base)
    mean = statistics.fmean(base)
    if sd == 0:
        return None
    z = (values[-1] - mean) / sd
    return {"month": months[-1], "value": round(values[-1], 2), "baseline_mean": round(mean, 2),
            "baseline_months": len(base), "z_score": round(z, 2), "flagged": abs(z) >= ANOMALY_Z}


def explain_change(db: Session, p: Principal, metric: str, n: int = 1) -> dict:
    """Compare the last `n` complete months with the `n` before them and attribute the change to each dimension."""
    if not 1 <= n <= 12:
        raise NotEnoughData("Choose a period between 1 and 12 months.")
    series, base_res = _series(db, p, metric)
    latest = None
    if base_res["freshness"]["latest_order_date"]:
        latest = date.fromisoformat(base_res["freshness"]["latest_order_date"])
    months, excluded = complete_months(series, latest)
    if len(months) < 2 * n:
        raise NotEnoughData(
            f"I need at least {2 * n} complete months of data to compare the last {n} month{'s' if n > 1 else ''} with the "
            f"{n} before; there {'is' if len(months) == 1 else 'are'} {len(months)}"
            + (f" ({excluded} is still in progress and is not used)." if excluded else "."))
    cur, prev = months[-n:], months[-2 * n:-n]
    values = [series.get(mo, 0.0) for mo in months]
    cur_total, prev_total = sum(series.get(mo, 0.0) for mo in cur), sum(series.get(mo, 0.0) for mo in prev)
    delta = cur_total - prev_total
    pct = None if prev_total == 0 else delta / abs(prev_total) * 100
    label = base_res["metric"]["label"]
    sqls = [base_res["sql"]]
    caveats = list(base_res["caveats"])
    caveats.append("This breaks the change down by group; it shows where the change happened, not why it happened. "
                   "Check the business reason before acting on it.")
    if excluded:
        caveats.append(f"{excluded} is still in progress (latest order {latest}) and is not included.")
    gaps = [mo for mo in months if mo not in series]
    if gaps:
        caveats.append("No data for " + ", ".join(gaps) + "; those months are counted as zero.")
    if len(months) < 6:
        caveats.append(f"Only {len(months)} complete months of history: treat patterns with caution.")

    drivers: dict[str, list[dict]] = {}
    truncated = False
    for dim in DIMENSIONS:
        try:
            res = run_plan(db, p, Plan(intent="compare_metric_over_time", metric=metric,
                                       dimensions=["month", dim], visualization="table"))
        except Exception:  # noqa: BLE001 - the dimension is simply not available for this organisation
            continue
        sqls.append(res["sql"])
        agg: dict[str, list[float]] = {}
        for mo, member, val in ((str(r[0]), r[1], _num(r[2])) for r in res["rows"]):
            name = "(blank)" if member in (None, "") else str(member)
            a = agg.setdefault(name, [0.0, 0.0])
            if mo in cur:
                a[0] += val
            elif mo in prev:
                a[1] += val
        if len(res["rows"]) >= 10_000:
            truncated = True
        rows = []
        for name, (c, pv) in agg.items():
            d = c - pv
            if abs(d) < 0.005 and c == 0 and pv == 0:
                continue
            rows.append({"member": name, "current": round(c, 2), "previous": round(pv, 2), "change": round(d, 2),
                         "share_of_change": None if abs(delta) < 0.005 else round(d / delta * 100, 1),
                         "status": "new" if pv == 0 and c != 0 else "stopped" if c == 0 and pv != 0 else "changed"})
        rows.sort(key=lambda r: abs(r["change"]), reverse=True)
        gap = round(delta - sum(r["change"] for r in rows), 2)
        if abs(gap) > 0.01:
            caveats.append(f"By {dim}, the groups add up to a change that differs from the total by {gap}; "
                           "some rows may not be assigned to a group.")
        if rows:
            drivers[dim] = rows[:TOP_DRIVERS]
    if truncated:
        caveats.append("Some breakdowns hit the result limit and may be incomplete.")
    if not drivers:
        caveats.append("No product, region or customer breakdown is available yet, so only the total change is shown.")

    direction = "was unchanged" if abs(delta) < 0.005 else ("rose" if delta > 0 else "fell")
    amount = "" if direction == "was unchanged" else f" by {abs(delta):,.2f}"
    pct_txt = "" if pct is None or direction == "was unchanged" else f" ({abs(pct):.1f}%)"
    headline = (f"{label} {direction}{amount}{pct_txt} in {_label(cur)} compared with {_label(prev)} "
                f"({cur_total:,.2f} vs {prev_total:,.2f}).")
    top = None
    for dim, rows in drivers.items():
        if rows and (top is None or abs(rows[0]["change"]) > abs(top[1]["change"])):
            top = (dim, rows[0])
    if top and abs(delta) >= 0.005:
        dim, r = top
        headline += f" The largest single change was {dim} '{r['member']}' ({r['change']:+,.2f})."

    return {"metric": base_res["metric"], "n_months": n,
            "period": {"current": cur, "previous": prev, "excluded_in_progress": excluded},
            "total": {"current": round(cur_total, 2), "previous": round(prev_total, 2), "change": round(delta, 2),
                      "percent": None if pct is None else round(pct, 1)},
            "drivers": drivers, "anomaly": _anomaly(values, months), "headline": headline, "caveats": caveats,
            "freshness": base_res["freshness"], "sql": sqls}


def overview(db: Session, p: Principal, metrics: list[str]) -> list[dict]:
    """One short insight per approved metric for the Home page: month-over-month change and any anomaly."""
    out = []
    for name in metrics:
        try:
            e = explain_change(db, p, name, 1)
        except (NotEnoughData, QueryRejected):
            continue
        except Exception:  # noqa: BLE001 - one metric with no usable data must not hide the others
            continue
        top = None
        for dim, rows in e["drivers"].items():
            if rows and (top is None or abs(rows[0]["change"]) > abs(top["change"])):
                top = {"dimension": dim, **rows[0]}
        out.append({"metric": e["metric"]["name"], "label": e["metric"]["label"], "headline": e["headline"],
                    "total": e["total"], "top_driver": top, "anomaly": e["anomaly"] if e["anomaly"] and e["anomaly"]["flagged"] else None,
                    "period": e["period"], "caveats": e["caveats"][:3]})
    return out


FORECAST_MIN, FORECAST_WINDOW, FORECAST_MAX_AHEAD = 6, 12, 6


def _next_month(month: str, k: int = 1) -> str:
    y, mth = _ym(month)
    mth += k
    y += (mth - 1) // 12
    return f"{y:04d}-{(mth - 1) % 12 + 1:02d}"


def _seasonal(series: dict, months: list[str], ahead: int) -> dict | None:
    """Same month last year, scaled by how the last 12 months compare with the 12 before. The range comes from how far
    that rule was off over the last 12 months. Needs 24+ complete months in a row."""
    last12, prior12 = months[-12:], months[-24:-12]
    a, b = sum(series.get(x, 0.0) for x in last12), sum(series.get(x, 0.0) for x in prior12)
    if b <= 0:
        return None
    g = a / b
    errs = [series.get(mo, 0.0) - series.get(months[-24 + i], 0.0) * g for i, mo in enumerate(last12)]
    sd = statistics.pstdev(errs) if len(errs) > 1 else 0.0
    pts = []
    for k in range(1, ahead + 1):
        mo = _next_month(months[-1], k)
        base = series.get(_next_month(mo, -12), 0.0)       # the same calendar month a year earlier
        exp = base * g
        pts.append({"month": mo, "expected": round(exp, 2), "low": round(exp - 1.28 * sd, 2), "high": round(exp + 1.28 * sd, 2)})
    return {"history": [{"month": mo, "value": round(series.get(mo, 0.0), 2)} for mo in months[-24:]],
            "trend_per_month": round((a - b) / 12 / 12, 2), "forecast": pts,
            "method": "seasonal: same month last year, scaled by the year-on-year change, 80% range",
            "caveats": [f"Based on the same month a year earlier, scaled by the last 12 months being {(g - 1) * 100:+.1f}% against the 12 before.",
                        "It assumes next year follows the pattern of this one. It does not know about promotions, price changes or stock.",
                        "The range covers about 80% of how far this rule was off over the last 12 months."]}


def forecast(db: Session, p: Principal, metric: str, ahead: int = 3, method: str = "auto") -> dict:
    """A deliberately simple, explainable projection: a straight line through the last (up to) 12 complete months,
    with a range that widens with how far the months scatter around that line. No seasonality, no external factors:
    the answer says so. Same governed query path as everything else (approval, scope, classification re-checked)."""
    if not 1 <= ahead <= FORECAST_MAX_AHEAD:
        raise NotEnoughData(f"Choose between 1 and {FORECAST_MAX_AHEAD} months ahead.")
    series, res = _series(db, p, metric)
    latest = date.fromisoformat(res["freshness"]["latest_order_date"]) if res["freshness"]["latest_order_date"] else None
    months, excluded = complete_months(series, latest)
    if len(months) < FORECAST_MIN:
        raise NotEnoughData(f"A projection needs at least {FORECAST_MIN} complete months of data; there "
                            f"{'is' if len(months) == 1 else 'are'} {len(months)}"
                            + (f" ({excluded} is still in progress and is not used)." if excluded else "."))
    if method not in ("auto", "linear", "seasonal"):
        raise NotEnoughData("Method is auto, linear or seasonal.")
    contiguous = len(months) >= 24 and all(_next_month(a) == b for a, b in zip(months, months[1:]))
    if method == "seasonal" and not contiguous:
        raise NotEnoughData(f"A seasonal projection needs 24 complete months in a row; this data has {len(months)}"
                            + (", with gaps." if len(months) >= 24 else "."))
    if method in ("auto", "seasonal") and contiguous:
        sea = _seasonal(series, months, ahead)
        if sea is not None:
            return {**sea, "metric": res["metric"], "freshness": res["freshness"], "sql": res.get("sql"),
                    "caveats": [*sea["caveats"], *res.get("caveats", [])[:3]]}
        if method == "seasonal":
            raise NotEnoughData("A seasonal projection needs positive sales in the year before the last one.")
    months = months[-FORECAST_WINDOW:]
    y = [series.get(mo, 0.0) for mo in months]
    n = len(y)
    xs = list(range(n))
    mx, my = statistics.fmean(xs), statistics.fmean(y)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (v - my) for x, v in zip(xs, y)) / sxx
    icpt = my - slope * mx
    resid = [v - (icpt + slope * x) for x, v in zip(xs, y)]
    se = (sum(r * r for r in resid) / (n - 2)) ** 0.5
    last = months[-1]
    pts = []
    for k in range(1, ahead + 1):
        x = n - 1 + k
        # standard error of a new observation from a fitted line; 80% range (1.28 standard errors)
        sd = se * (1 + 1 / n + (x - mx) ** 2 / sxx) ** 0.5
        exp = icpt + slope * x
        yy, mm = _ym(last)
        mm += k
        yy += (mm - 1) // 12
        mm = (mm - 1) % 12 + 1
        pts.append({"month": f"{yy:04d}-{mm:02d}", "expected": round(exp, 2), "low": round(exp - 1.28 * sd, 2), "high": round(exp + 1.28 * sd, 2)})
    caveats = ["A straight-line extension of recent months. It does not know about seasons, promotions, price changes or stock.",
               "The range covers about 80% of the scatter seen in past months; real results can fall outside it.",
               *res.get("caveats", [])[:3]]
    if n < 12:
        caveats.append(f"Only {n} months of history were available; more history makes the line more reliable.")
    return {"metric": res["metric"], "history": [{"month": mo, "value": round(v, 2)} for mo, v in zip(months, y)],
            "trend_per_month": round(slope, 2), "forecast": pts, "method": "linear trend, 80% range", "caveats": caveats,
            "freshness": res["freshness"], "sql": res.get("sql")}

"""Skill-demand and career intelligence from the jobs actually collected."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .db import now_iso
from .models import skill_matches
from .profile import load_evidence


def skill_demand(db, *, days: int = 60, limit: int = 50) -> list[dict[str, Any]]:
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = db.query(
        "SELECT r.skill, r.kind, COUNT(DISTINCT j.id) AS n FROM job_requirement r "
        "JOIN job j ON j.id = r.job_id WHERE j.status IN ('new','active','unverified') "
        "AND COALESCE(j.published_date, j.discovered_at) >= ? GROUP BY r.skill, r.kind",
        (since,),
    )
    agg: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = agg.setdefault(row["skill"], {"skill": row["skill"], "demand": 0, "required": 0, "preferred": 0})
        item["demand"] += int(row["n"])
        if row["kind"] == "mandatory":
            item["required"] += int(row["n"])
        elif row["kind"] == "preferred":
            item["preferred"] += int(row["n"])
    return sorted(agg.values(), key=lambda x: (-x["required"], -x["demand"]))[:limit]


def certification_demand(db, *, days: int = 90) -> list[dict[str, Any]]:
    since = (date.today() - timedelta(days=days)).isoformat()
    return [dict(r) for r in db.query(
        "SELECT r.skill AS certification, COUNT(DISTINCT j.id) AS n FROM job_requirement r "
        "JOIN job j ON j.id = r.job_id WHERE r.kind = 'certification' AND j.status IN ('new','active','unverified') "
        "AND COALESCE(j.published_date, j.discovered_at) >= ? GROUP BY r.skill ORDER BY n DESC", (since,)
    )]


def gap_analysis(db, settings, *, days: int = 60) -> dict[str, Any]:
    evidence, status = load_evidence(db, settings)
    tokens = evidence.all_skill_tokens() if evidence else set()
    demand = skill_demand(db, days=days)
    for item in demand:
        direct, transferable = skill_matches(tokens, item["skill"])
        item["have"] = direct
        item["transferable"] = transferable
        item["missing"] = not (direct or transferable)
    have = [i for i in demand if i["have"]]
    missing = [i for i in demand if i["missing"]]
    certifications = certification_demand(db, days=max(days, 90))
    for cert in certifications:
        cert["have"] = any(cert["certification"].lower() in c.lower() or c.lower() in cert["certification"].lower()
                           for c in (evidence.certifications if evidence else []))
    recommendations = []
    for item in missing[:6]:
        recommendations.append({
            "skill": item["skill"],
            "demand": item["required"],
            "type": "project" if item["required"] >= item["preferred"] else "learning",
            "action": f"Build and document a small project using {item['skill']} to create real evidence. "
                      f"Do not add it to the resume until it is genuinely done.",
        })
    for cert in [c for c in certifications if not c["have"]][:3]:
        recommendations.append({
            "skill": cert["certification"], "demand": cert["n"], "type": "certification",
            "action": f"{cert['certification']} appears in {cert['n']} posting(s). Check the official page for cost "
                      f"and value before committing; do not claim it until earned.",
        })
    return {
        "window_days": days, "profile": status, "demand": demand,
        "have": have, "missing": missing, "certifications": certifications,
        "recommendations": recommendations,
    }


def save_gap_snapshot(db, settings, *, days: int = 30) -> dict[str, Any]:
    result = gap_analysis(db, settings, days=days)
    end = date.today()
    start = end - timedelta(days=days)
    for item in result["demand"]:
        db.execute(
            "INSERT INTO skill_gap(window_start, window_end, skill, demand_count, required_count, "
            "preferred_count, have, missing, category, recommendation, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (start.isoformat(), end.isoformat(), item["skill"], item["demand"], item["required"],
             item["preferred"], 1 if item["have"] else 0, 1 if item["missing"] else 0, None, None, now_iso()),
        )
    return result


def monthly_report(db, settings) -> dict[str, Any]:
    demand = gap_analysis(db, settings, days=30)
    return {
        "month": date.today().strftime("%Y-%m"),
        "top_required": [d for d in demand["demand"] if d["required"] > 0][:10],
        "emerging": [d for d in demand["demand"] if d["preferred"] >= d["required"] and d["demand"] >= 2][:10],
        "certifications": demand["certifications"][:10],
        "recommendations": demand["recommendations"],
    }

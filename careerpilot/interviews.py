"""Role-specific interview preparation with evidence-backed answers.

Answer scoring is explicitly heuristic (coverage, structure, evidence, clarity)
and is never presented as a factual judgement of correctness.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .db import new_id, now_iso
from .profile import load_evidence
from .requirements import load_requirements
from .store import get_job

TECHNICAL_BANK: dict[str, list[str]] = {
    "Penetration testing": [
        "Walk through your methodology for a web application penetration test from scoping to reporting.",
        "How do you prioritise findings when a client has limited remediation capacity?",
    ],
    "Vulnerability assessment": [
        "How do you distinguish a false positive from a real vulnerability during assessment?",
        "Describe how you validate and rate a finding before including it in a report.",
    ],
    "Network security": [
        "A workstation is beaconing to an unknown external host. What do you check first?",
        "Explain how you would segment a flat office network without breaking business operations.",
    ],
    "Firewall": [
        "How do you review a firewall rulebase and identify risky rules?",
        "What is the difference between a stateful inspection rule and an application-layer policy?",
    ],
    "SIEM": [
        "How would you build a detection rule for repeated failed logins followed by a success?",
        "What causes alert fatigue in a SIEM and how do you reduce it?",
    ],
    "Security operations": [
        "Walk through your triage process for a suspected phishing email reported by a user.",
        "How do you decide whether an alert is a true positive under time pressure?",
    ],
    "Incident response": [
        "What are the first three actions when ransomware is confirmed on a file server?",
        "How do you preserve evidence while containing an incident?",
    ],
    "AI security": [
        "How would you assess an LLM application for prompt injection risk?",
        "What controls would you add before letting an AI agent call internal tools?",
    ],
    "AI red teaming": [
        "Design a red-team plan for an AI assistant with retrieval and tool access.",
        "How do you measure whether a model guardrail actually works?",
    ],
    "Python": [
        "How would you structure a Python script that scans a list of hosts safely and reports results?",
        "How do you handle timeouts and failures when calling multiple APIs concurrently?",
    ],
    "Linux administration": [
        "How do you investigate a Linux host that shows unexpected outbound connections?",
        "Explain how you would harden SSH on an internet-facing server.",
    ],
    "Routing and switching": [
        "A user cannot reach an internal server after a VLAN change. How do you troubleshoot it?",
        "Explain the difference between a routed and a switched network path.",
    ],
    "TCP/IP": [
        "Walk through what happens at the TCP layer when a client connects to a web server.",
        "How do you read a packet capture to prove packet loss?",
    ],
    "Cloud security": [
        "How would you review an AWS account for publicly exposed storage?",
        "What identity controls reduce the blast radius of a compromised cloud key?",
    ],
    "Wireshark": [
        "Which filters do you use to isolate a suspicious TLS session?",
        "How do you identify retransmissions and their cause?",
    ],
}

GENERIC_TECHNICAL = [
    "Describe a security problem you solved end to end. What was your specific contribution?",
    "How do you verify that a control you implemented actually works?",
    "Tell us about a time you found a risk others had missed. How did you report it?",
]

HR_QUESTIONS = [
    "Tell me about yourself and why this role interests you.",
    "Why do you want to work at this company specifically?",
    "Describe a time you had to learn a tool quickly to finish a task.",
    "How do you handle a disagreement about a technical finding?",
    "What are you studying or learning right now, and how does it apply to this role?",
    "Where do you see yourself in two years?",
]

SCENARIO_QUESTIONS = [
    "You have limited time before an interview and the job asks for a tool you have not used. What do you do?",
    "A client says a finding is wrong and refuses remediation. How do you respond?",
    "You notice a suspicious login on your own account. What are your first steps?",
]

COMPANY_QUESTIONS = [
    "What does this company actually do, and where would this role fit?",
    "Which of the company's products or services would you most want to help secure, and why?",
    "What recent development at this company made you apply?",
]


def _evidence_answer(evidence, skill: str) -> str:
    if evidence is None:
        return "No verified evidence on file. Do not claim this skill; explain honestly what you would learn."
    needle = skill.lower()
    candidates: list[str] = []
    for item in evidence.experience + evidence.internships:
        text = " ".join(item.get("bullets", []) + item.get("technologies", [])).lower()
        if needle in text:
            bullets = item.get("bullets", [])
            line = bullets[0] if bullets else f"worked with {skill}"
            candidates.append(f"{line} ({item.get('title')} at {item.get('organization')})")
    for project in evidence.projects:
        text = " ".join([project.get("description", "")] + project.get("technologies", []) + project.get("bullets", [])).lower()
        if needle in text:
            bullets = project.get("bullets", [])
            candidates.append(f"{bullets[0] if bullets else project.get('title')} (project {project.get('title')})")
    if candidates:
        return f"Use this verified evidence: {candidates[0]}. Then explain the method and the result."
    return (
        f"No verified {skill} evidence is in the profile projection. Say so plainly, and describe the closest "
        "transferable work without claiming the skill."
    )


def generate_preparation(db, settings, application_id: str) -> dict[str, Any]:
    app = db.one("SELECT * FROM application WHERE id = ?", (application_id,))
    if not app:
        raise ValueError(f"application not found: {application_id}")
    job = get_job(db, app["job_id"])
    req = load_requirements(db, app["job_id"])
    evidence, _status = load_evidence(db, settings)
    company_facts = []
    if job and job.get("company_id"):
        company_facts = [r["value"] for r in db.query(
            "SELECT value FROM company_research WHERE company_id = ? AND field IN ('description','industry') "
            "ORDER BY retrieved_at DESC LIMIT 2", (job["company_id"],)
        )]

    questions: list[dict[str, Any]] = []
    for skill in (req.mandatory + req.preferred)[:12]:
        bank = TECHNICAL_BANK.get(skill)
        if not bank:
            bank = [f"How have you used {skill} in practice? Describe the task and the outcome."]
        for q in bank[:2]:
            questions.append({"category": "technical", "skill": skill, "question": q,
                              "suggested_evidence": _evidence_answer(evidence, skill)})
    if not questions:
        for q in GENERIC_TECHNICAL:
            questions.append({"category": "technical", "skill": None, "question": q,
                              "suggested_evidence": "Use your strongest verified project or internship example."})

    for q in HR_QUESTIONS:
        questions.append({"category": "hr", "skill": None, "question": q,
                          "suggested_evidence": "Answer from verified facts only; keep it under two minutes."})
    for q in COMPANY_QUESTIONS:
        questions.append({
            "category": "company", "skill": None, "question": q,
            "suggested_evidence": ("Company facts on file: " + "; ".join(company_facts)) if company_facts
            else "Research the official website before the interview; no company facts are stored yet.",
        })
    for q in SCENARIO_QUESTIONS:
        questions.append({"category": "scenario", "skill": None, "question": q,
                          "suggested_evidence": "Explain your reasoning step by step and state what you would verify."})

    missing = []
    if evidence:
        from .models import skill_matches
        tokens = evidence.all_skill_tokens()
        missing = [s for s in req.mandatory if not skill_matches(tokens, s)[0]]
    study_plan = [
        {"skill": s, "why": "Requested as mandatory in the job description.",
         "action": f"Build a small, documented exercise using {s}, then add the verified result to your profile."}
        for s in missing
    ]
    for cert in req.certifications:
        study_plan.append({"skill": cert, "why": "Certification mentioned in the posting.",
                           "action": f"Check the official certification page for cost and scheduling; do not claim it until earned."})

    interview_id = new_id("int")
    db.execute(
        "INSERT INTO interview(id, application_id, round, status, notes, questions_json, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (interview_id, application_id, "preparation", "prepared",
         "Generated from the job description and verified profile projection.",
         json.dumps(questions, ensure_ascii=False), now_iso()),
    )
    db.audit("interview.prepared", "application", application_id, {"questions": len(questions)})
    return {"interview_id": interview_id, "questions": questions, "study_plan": study_plan,
            "missing_skills": missing, "disclaimer": "Suggested answers cite verified profile evidence only."}


STOPWORDS = {"the", "and", "for", "with", "that", "this", "you", "your", "have", "from", "would", "what", "when", "how", "are", "was", "were"}


def evaluate_answer(question: str, answer: str) -> dict[str, Any]:
    """Heuristic evaluation. Not a factual correctness test."""
    words = re.findall(r"[a-zA-Z0-9+#.-]+", (answer or "").lower())
    q_words = {w for w in re.findall(r"[a-zA-Z0-9+#.-]+", (question or "").lower()) if len(w) > 3 and w not in STOPWORDS}
    a_set = set(words)
    coverage = len(q_words & a_set) / len(q_words) if q_words else 0.0
    length_score = min(1.0, len(words) / 120)
    structure_hits = sum(1 for marker in ("first", "then", "because", "result", "so that", "verified", "checked", "found", "fixed") if marker in a_set)
    structure = min(1.0, structure_hits / 3)
    evidence = 1.0 if re.search(r"\b\d+\b|\bproject\b|\binternship\b|\bclient\b|\bcertif", (answer or "").lower()) else 0.3
    clarity = 1.0 if 20 <= len(words) <= 220 else (0.5 if len(words) >= 10 else 0.1)
    scores = {
        "technical_relevance": round(10 * coverage, 1),
        "practical_understanding": round(10 * structure, 1),
        "evidence": round(10 * evidence, 1),
        "clarity": round(10 * clarity, 1),
        "communication": round(10 * min(1.0, (length_score + structure) / 2), 1),
    }
    feedback = []
    if coverage < 0.2:
        feedback.append("Answer drifts from the question. Restate the question's key terms and answer directly.")
    if len(words) < 20:
        feedback.append("Too short. Add the situation, action and result.")
    if structure < 0.5:
        feedback.append("Use a clear structure: situation, action, result.")
    if evidence < 0.6:
        feedback.append("Add a concrete, verified example. Do not invent metrics.")
    if not feedback:
        feedback.append("Reasonable structure. Verify every claim against your real experience.")
    return {"scores": scores, "feedback": feedback,
            "disclaimer": "Heuristic evaluation of coverage, structure and evidence. Not a factual correctness check."}


def save_answer(db, interview_id: str, question: str, answer: str) -> dict[str, Any]:
    result = evaluate_answer(question, answer)
    db.execute(
        "INSERT INTO interview_answer(interview_id, question, answer, scores_json, evaluated_at) VALUES (?,?,?,?,?)",
        (interview_id, question, answer, json.dumps(result, ensure_ascii=False), now_iso()),
    )
    return result

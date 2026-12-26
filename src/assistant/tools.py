"""Tools of the Career Assistant. Each tool wraps an existing agent or a code-only helper.

Tools that need no AI (recommend, compare, details) use retrieval and the rule-based skill gap,
so they cost no LLM quota. Heavy tools (explain_match, skill_gap, interview_prep,
tailor_application) make LLM calls through the existing agents.

The four tracker tools (track_internship, update_application, list_applications,
upcoming_reminders) read and write the application tracker through src/tracker. They use no AI
beyond the router. There is deliberately no tool that deletes anything.
"""
from datetime import date

from src.assistant.session import Session
from src.interview.agent import prepare_interview
from src.matching.retrieve import retrieve_for_profile
from src.matching.score import score_job
from src.rag.search import search_jobs
from src.resume.agent import tailor_application
from src.skill_gap.agent import analyze_gap
from src.skill_gap.baseline import baseline_gap
from src.skill_gap.extras import experience_check, partially_demonstrated
from src.tracker import store
from src.tracker.logic import INTERVIEW_STATUSES, STATUSES, dashboard, filter_apps, parse_date, reminders
from src.tracker.store import TrackerError

TOOL_SPECS = {
    "search_internships": 'args {"query": str, "k": int 1-8 optional}. Search the internship knowledge base by free text (role, skill, domain, city). No AI scoring.',
    "recommend_internships": 'args {"k": int 1-8 optional}. Internships that fit the student, ranked by how many required skills the student already has. Use for "which internships suit me".',
    "explain_match": 'args {"job_id": str}. AI match score 0-100 with matched skills, missing skills and reasoning for ONE job. Use for "why is this a good or poor match".',
    "skill_gap": 'args {"job_id": str}. What the student is missing for ONE job, with priority, learning steps and a project idea.',
    "interview_prep": 'args {"job_id": str}. Interview questions of five types and a revision plan for ONE job.',
    "tailor_application": 'args {"job_id": str}. Tailored resume and cover letter for ONE job.',
    "compare_jobs": 'args {"job_ids": [str, str] or [str, str, str]}. Side-by-side comparison of 2 or 3 jobs (skills coverage, stipend, location).',
    "job_details": 'args {"job_id": str}. Responsibilities, requirements, stipend and location of ONE job. Use for questions about job requirements.',
}
_STATUS_NAMES = ", ".join(f'"{x}"' for x in STATUSES)
TOOL_SPECS.update({
    "track_internship": 'args {"job_id": str, "status": optional, "deadline": "YYYY-MM-DD" optional, "note": str optional}. '
                        'Adds ONE internship to the student\'s application tracker (default status "Saved"). Use ONLY when '
                        f'the student asks to add, save or track it. Valid statuses: {_STATUS_NAMES}.',
    "update_application": 'args {"job_id": str, "status": optional, "applied_date" / "deadline" / "interview_date" / '
                          '"follow_up_date": "YYYY-MM-DD" optional, "interview_status": one of "Not scheduled", "Scheduled", '
                          '"Completed", "Cancelled" optional, "note": str optional}. Changes an internship that is already in the '
                          'tracker. Use ONLY when the student says something changed (applied, interview date, rejected, '
                          f'offer) or asks to save a note. Valid statuses: {_STATUS_NAMES}.',
    "list_applications": 'args {"status": optional, "active_only": true or false optional}. The student\'s tracked applications '
                         'with status, deadline and interview date. Use for "show my applications", "which are pending".',
    "upcoming_reminders": 'args {}. Upcoming deadlines, interviews, follow-ups and pending applications from the tracker, '
                          'plus the dashboard counts. Use for "what is due", "my deadlines".',
})
NO_TOOL = "none"
JOB_TOOLS = {"explain_match", "skill_gap", "interview_prep", "tailor_application", "job_details"}
LIST_TOOLS = {"search_internships", "recommend_internships", "compare_jobs"}
DEFAULT_K, MAX_K = 5, 8
TRACKER_TOOLS = {"track_internship", "update_application", "list_applications", "upcoming_reminders"}
TRACKER_DATE_FIELDS = ("applied_date", "deadline", "interview_date", "follow_up_date")
TRACKER_ARGS = {   # which arguments each tracker tool accepts (others are ignored)
    "track_internship": {"status", "deadline", "note"},
    "update_application": {"status", "interview_status", "note", *TRACKER_DATE_FIELDS},
    "list_applications": {"status", "active_only"},
    "upcoming_reminders": set(),
}
MAX_LIST_ROWS = 10
# Confidence level of the free-text search: below this top-1 cosine similarity the results are flagged as a weak
# match. Chosen on 18 calibration queries of the RAG test (scripts/eval_rag_m4.py); on 18 other queries it kept 11 of
# 12 relevant queries and flagged all 6 off-topic and out-of-domain ones. A small experiment, not a guarantee.
WEAK_MATCH_SCORE = 0.652


def _norm_id(x) -> str:
    return str(x).strip().upper()


def validate_tool_call(name: str, args: dict, session: Session) -> tuple[list[str], dict]:
    """Return (problems, resolved_args). Missing job_id falls back to the selected job."""
    problems: list[str] = []
    args = dict(args or {})
    if name == NO_TOOL:
        return problems, {}
    if name not in TOOL_SPECS:
        return [f"unknown tool '{name}'; use one of: {', '.join(TOOL_SPECS)} or '{NO_TOOL}'"], {}

    if name in TRACKER_TOOLS:
        return _validate_tracker_call(name, args, session)

    out: dict = {}
    if name in JOB_TOOLS:
        job_id = args.get("job_id") or session.selected_job_id
        if not job_id:
            problems.append("no job is selected and no job_id was given; use tool 'none' and ask the student "
                            "which job they mean, or pick a job_id from the last list shown")
        elif _norm_id(job_id) not in session.jobs:
            problems.append(f"job_id '{job_id}' does not exist in the knowledge base")
        else:
            out["job_id"] = _norm_id(job_id)
    elif name == "compare_jobs":
        ids = args.get("job_ids")
        if not isinstance(ids, list) or not 2 <= len(ids) <= 3:
            problems.append("job_ids must be a list of 2 or 3 job ids")
        else:
            norm = [_norm_id(i) for i in ids]
            bad = [i for i in norm if i not in session.jobs]
            if bad:
                problems.append(f"job_ids {bad} do not exist in the knowledge base")
            if len(set(norm)) != len(norm):
                problems.append("job_ids must be different jobs")
            if not bad and len(set(norm)) == len(norm):
                out["job_ids"] = norm
    elif name == "search_internships":
        q = args.get("query")
        if not isinstance(q, str) or not q.strip() or len(q) > 200:
            problems.append("query must be a non-empty string of at most 200 characters")
        else:
            out["query"] = q.strip()

    if name in ("search_internships", "recommend_internships"):
        try:
            k = int(args.get("k", DEFAULT_K))
        except (TypeError, ValueError):
            k = -1
        if not 1 <= k <= MAX_K:
            problems.append(f"k must be an integer from 1 to {MAX_K}")
        else:
            out["k"] = k
    return problems, out


def _validate_tracker_call(name: str, args: dict, session: Session) -> tuple[list[str], dict]:
    problems: list[str] = []
    out: dict = {}
    allowed = TRACKER_ARGS[name]
    if name in ("track_internship", "update_application"):
        job_id = args.get("job_id") or session.selected_job_id
        if not job_id:
            problems.append("no job is selected and no job_id was given; use tool 'none' and ask the student "
                            "which job they mean, or pick a job_id from the last list shown")
        elif _norm_id(job_id) not in session.jobs:
            problems.append(f"job_id '{job_id}' does not exist in the knowledge base")
        else:
            out["job_id"] = _norm_id(job_id)

    status = args.get("status")
    if "status" in allowed and status not in (None, ""):
        canon = {x.lower(): x for x in STATUSES}.get(str(status).strip().lower())
        if canon is None:
            problems.append(f"status must be one of: {', '.join(STATUSES)}")
        else:
            out["status"] = canon

    istatus = args.get("interview_status")
    if "interview_status" in allowed and istatus not in (None, ""):
        canon = {x.lower(): x for x in INTERVIEW_STATUSES}.get(str(istatus).strip().lower())
        if canon is None:
            problems.append(f"interview_status must be one of: {', '.join(INTERVIEW_STATUSES)}")
        else:
            out["interview_status"] = canon

    for field in TRACKER_DATE_FIELDS:
        value = args.get(field)
        if field in allowed and value not in (None, ""):
            try:
                out[field] = parse_date(value).isoformat()
            except (ValueError, TypeError, AttributeError):
                problems.append(f"{field} must be a date written as YYYY-MM-DD")

    note = args.get("note")
    if "note" in allowed and note not in (None, ""):
        if not isinstance(note, str) or len(note.strip()) > 300:
            problems.append("note must be text of at most 300 characters")
        elif note.strip():
            out["note"] = note.strip()

    if "active_only" in allowed and args.get("active_only") not in (None, ""):
        raw = args["active_only"]
        value = raw if isinstance(raw, bool) else {"true": True, "false": False}.get(str(raw).strip().lower())
        if value is None:
            problems.append("active_only must be true or false")
        else:
            out["active_only"] = value

    if name == "update_application" and not problems:
        if not any(k in out for k in ("status", "interview_status", "note", *TRACKER_DATE_FIELDS)):
            problems.append("give at least one change: status, a date, interview_status or a note; "
                            "if the student did not say what changed, use tool 'none' and ask")
    return problems, ({} if problems else out)


def _app_row(a: dict) -> dict:
    return {"application_id": a["id"], "job_id": a["job_id"], "company": a["company"], "title": a["title"],
            "status": a["status"], "applied_date": a["applied_date"], "deadline": a["deadline"],
            "interview_status": a["interview_status"], "interview_date": a["interview_date"],
            "follow_up_date": a["follow_up_date"], "follow_up_note": a["follow_up_note"]}


def _tracker_error(message: str) -> dict:
    return {"ok": False, "error": message, "note": "Nothing was changed."}


def _run_tracker_tool(name: str, args: dict, session: Session) -> dict:
    """Run a validated tracker tool. Failures come back as {"ok": False, "error": ...}, never as exceptions."""
    sid = session.student_id
    if sid is None:
        return {"tool": name, "data": _tracker_error("The tracker is not available because no student is selected.")}
    today = date.today()

    if name == "track_internship":
        job = session.jobs[args["job_id"]]
        session.selected_job_id = args["job_id"]
        try:
            app_id = store.add_from_job(sid, job, status=args.get("status", "Saved"),
                                        note=args.get("note", ""), deadline=args.get("deadline"))
            data = {"ok": True, "action": "added", "application": _app_row(store.get_application(app_id))}
        except TrackerError as e:
            data = _tracker_error("; ".join(e.problems))

    elif name == "update_application":
        job_id = args["job_id"]
        session.selected_job_id = job_id
        app_id = store.find_application(sid, job_id)
        if app_id is None:
            data = _tracker_error(f"{job_id} is not in the tracker yet. Offer to add it first (track_internship).")
        else:
            before = store.get_application(app_id)
            changes = {k: args[k] for k in ("status", "interview_status", *TRACKER_DATE_FIELDS) if k in args}
            # an interview date means the interview is scheduled
            if "interview_date" in changes and "interview_status" not in changes \
                    and before["interview_status"] == "Not scheduled":
                changes["interview_status"] = "Scheduled"
            try:
                after = store.update_application(app_id, today=today, **changes) if changes else before
                if args.get("note"):
                    store.add_note(app_id, args["note"])
                changed = {k: [before[k], after[k]] for k in store.EDITABLE_FIELDS if before[k] != after[k]}
                data = {"ok": True, "action": "updated", "changed": changed,
                        "note_added": bool(args.get("note")), "application": _app_row(after)}
            except TrackerError as e:
                data = _tracker_error("; ".join(e.problems))

    else:  # list_applications / upcoming_reminders: read only
        apps = store.list_applications(sid)
        board = dashboard(apps, today)
        if name == "list_applications":
            shown = filter_apps(apps, statuses=[args["status"]] if "status" in args else None,
                                active=True if args.get("active_only") else
                                (False if args.get("active_only") is False else None))
            rows = [_app_row(a) for a in shown[:MAX_LIST_ROWS]]
            ids = [r["job_id"] for r in rows if r["job_id"]]
            if ids:
                session.last_job_ids = ids
            data = {"ok": True, "count": len(shown), "shown": len(rows), "applications": rows, "dashboard": board}
        else:
            items = [{"application_id": r.application_id, "kind": r.kind, "message": r.message,
                      "due": r.due.isoformat() if r.due else None, "days_left": r.days_left, "level": r.level}
                     for r in reminders(apps, today)]
            data = {"ok": True, "today": today.isoformat(), "reminders": items[:15], "dashboard": board}
    return {"tool": name, "data": data}


def _brief(job: dict) -> dict:
    return {key: job.get(key) for key in ("job_id", "title", "company", "location", "domain", "duration", "stipend")}


def _coverage_row(session: Session, job: dict) -> dict:
    b = baseline_gap(session.profile, job)
    return {**_brief(job), "required_coverage": b.required_coverage, "preferred_coverage": b.preferred_coverage,
            "missing_required": b.missing_required, "missing_preferred": b.missing_preferred}


def run_tool(name: str, args: dict, session: Session) -> dict:
    """Run a validated tool call. Returns {"tool", "data"}; updates the session memory."""
    p = session.profile
    if name in TRACKER_TOOLS:
        return _run_tracker_tool(name, args, session)
    if name == "recommend_internships":
        jobs = retrieve_for_profile(p, k=max(args["k"], DEFAULT_K))
        rows = [{**_coverage_row(session, j), "retrieval_score": j.get("retrieval_score")} for j in jobs]
        rows.sort(key=lambda r: (-(r["required_coverage"] or 0), -(r["retrieval_score"] or 0)))
        rows = rows[:args["k"]]
        session.last_job_ids = [r["job_id"] for r in rows]
        data = {"how": "retrieval from the knowledge base, ranked by required-skill coverage (rule-based, no AI score)",
                "internships": rows}
    elif name == "search_internships":
        hits = search_jobs(args["query"], k=args["k"])
        rows = []
        for h in hits:
            j = session.jobs[h["job_id"]]
            rows.append({**_brief(j), "required_skills": j.get("required_skills", [])[:6], "search_score": h.get("score")})
        session.last_job_ids = [r["job_id"] for r in rows]
        data = {"query": args["query"], "internships": rows}
        if max((h.get("score") or 0 for h in hits), default=0) < WEAK_MATCH_SCORE:
            data["weak_match"] = True
            data["note"] = ("Weak match: even the best result is below the confidence level of the search, so the "
                            "knowledge base probably has no good match for this request. The closest postings are "
                            "listed only as a suggestion.")
    elif name == "compare_jobs":
        rows = [_coverage_row(session, session.jobs[i]) for i in args["job_ids"]]
        session.last_job_ids = list(args["job_ids"])
        data = {"comparison": rows}
    else:
        job = session.jobs[args["job_id"]]
        session.selected_job_id = args["job_id"]
        if name == "job_details":
            data = {**_brief(job), **{k: job.get(k) for k in (
                "description", "responsibilities", "required_skills", "preferred_skills", "qualifications",
                "experience_required", "education_required")}}
        elif name == "explain_match":
            data = {"job": _brief(job), "match": score_job(p, job).model_dump()}
        elif name == "skill_gap":
            run = analyze_gap(p, job)
            data = {"job": _brief(job), "required_coverage": run.baseline.required_coverage,
                    "gaps": [g.model_dump() for g in sorted(run.analysis.gaps, key=lambda x: x.priority)],
                    "summary": run.analysis.summary, "partly_demonstrated": partially_demonstrated(p, job),
                    "experience": experience_check(p, job).status}
        elif name == "interview_prep":
            data = {"job": _brief(job), **prepare_interview(p, job).prep.model_dump()}
        else:  # tailor_application
            run = tailor_application(p, job)
            session.documents.pop(args["job_id"], None)   # a remade one becomes the latest
            session.documents[args["job_id"]] = {"resume_text": run.resume_text, "cover_letter": run.app.cover_letter}
            data = {"job": _brief(job), "resume_text": run.resume_text, "cover_letter": run.app.cover_letter}
    return {"tool": name, "data": data}


def compact_for_llm(result: dict) -> dict:
    """What the final-answer step sees: long texts are replaced by a note (the UI shows them as they are)."""
    data = dict(result["data"])
    if result["tool"] == "tailor_application":
        data = {"job": data["job"], "note": "A tailored resume and a cover letter were generated and are shown "
                "below your answer."}
    elif result["tool"] == "interview_prep":
        data = {"job": data["job"], "note": "Interview questions and a revision plan were generated and are "
                "shown below your answer.",
                "n_questions": len(data["questions"]),
                "revise_topics": [t["topic"] for t in data["revise_topics"]], "strategy": data["strategy"]}
    return {"tool": result["tool"], "data": data}
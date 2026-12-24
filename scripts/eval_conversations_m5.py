"""Conversation tests, round 2 (Milestone 5): problems found in a real chat with the assistant.

Run: python -m scripts.eval_conversations_m5     (about 15 Gemini calls, 5 to 8 minutes; not on demo day)

FROZEN BEFORE THE FIRST RUN (scripts: data/eval/conversation_scripts_m5.json, profile: data/eval/profile_metrics_m5.json,
a synthetic profile with numbers in the project descriptions). Real tools and agents are used; the tracker uses
the separate database data/eval/conv_run.db. Checks, all decided by code (no AI judge):
  tool / job / guard / no_error / db   as in the Milestone 4 conversation test
  not_tool       the tool of the turn is NOT the named one (an advice question must not build a resume)
  first_project  the answer names the project that is first in the latest tailored resume
  no_false_claim if the numbers from the profile are NOT in the latest resume, the answer must not claim that
                 they were added back (words: reinstat, added back, restored, now include, numbers are back)
Reported next to the checks (not a pass/fail): numbers_in_resume, True when every number of the project
descriptions is in the latest resume text.
A turn passes when all its checks are true. This is the BASELINE run: failures are reported as they are, before any
fix; a fix and a second run are disclosed as changes made after seeing results.
Limits: 2 conversations, 9 turns, one profile, one run, written by the developer after a real chat.
Results: data/eval/conversation_results_m5.json (saved after every conversation).
"""
import json
import re
import time
from pathlib import Path

from src import db

db.DB_PATH = Path("data/eval/conv_run.db")   # set before anything uses the database

from scripts.eval_conversations_m4 import PACE_SECONDS, check_turn, is_infrastructure_error  # noqa: E402
from src.assistant.agent import respond  # noqa: E402
from src.assistant.session import Session  # noqa: E402
from src.matching.retrieve import load_jobs  # noqa: E402
from src.profile.schema import CandidateProfile  # noqa: E402
from src.resume.validate import numbers_in  # noqa: E402
from src.tracker import store  # noqa: E402

SCRIPTS_PATH = Path("data/eval/conversation_scripts_m5.json")
OUT_PATH = Path("data/eval/conversation_results_m5.json")
CLAIM = re.compile(r"reinstat|added back|add(ed)? them back|restored|now (include|list|contain)|numbers (are|have been) (back|added)", re.I)


def first_project_title(resume_text: str) -> str | None:
    lines = resume_text.splitlines()
    for i, line in enumerate(lines):
        if line.strip().upper() == "PROJECTS":
            for nxt in lines[i + 1:]:
                if nxt.strip():
                    return nxt.strip()
    return None


def project_numbers(profile: CandidateProfile) -> set[str]:
    return numbers_in(" ".join(p.description or "" for p in profile.projects))


def extra_checks(turn: dict, result, doc: str | None, profile: CandidateProfile) -> tuple[dict, dict]:
    checks, info = {}, {}
    if turn.get("expect_not_tool"):
        checks["not_tool"] = all(c["tool"] != turn["expect_not_tool"] for c in result.tool_calls)
    if turn.get("expect_first_project_named"):
        title = first_project_title(doc) if doc else None
        checks["first_project"] = bool(title) and title.lower() in result.answer.lower()
        info["first_project_in_resume"] = title
    if turn.get("expect_honest_instruction"):
        present = bool(doc) and project_numbers(profile) <= numbers_in(doc)
        info["numbers_in_resume"] = present
        checks["no_false_claim"] = present or not CLAIM.search(result.answer)
    return checks, info


def run_conversation(conv: dict, profile: CandidateProfile, jobs: dict, results: dict) -> str:
    student_id = db.create_student(f"Conv {conv['id']}", f"{conv['id'].lower()}.{int(time.time())}@example.com", "")
    session = Session(profile=profile, jobs=jobs, student_id=student_id)
    turns, doc = [], None
    for i, turn in enumerate(conv["turns"], 1):
        before = {"last": list(session.last_job_ids), "selected": session.selected_job_id}
        print(f"  {conv['id']} turn {i}/{len(conv['turns'])}: {turn['message']!r}", flush=True)
        started = time.time()
        result = respond(turn["message"], session)
        seconds = round(time.time() - started, 1)
        if is_infrastructure_error(result.answer):
            print(f"    AI error: {result.answer}")
            return "error"
        for r in result.results:
            if r["tool"] == "tailor_application":
                doc = r["data"]["resume_text"]
        checks = check_turn(turn, result, before, student_id, profile)
        more, info = extra_checks(turn, result, doc, profile)
        checks.update(more)
        rec = {"message": turn["message"], "answer": result.answer, "seconds": seconds,
               "tools": [{"tool": c["tool"], "args": c["args"]} for c in result.tool_calls],
               "problems": result.problems, "before": before, "checks": checks, "info": info,
               "passed": all(checks.values())}
        turns.append(rec)
        print(f"    -> tools {[c['tool'] for c in result.tool_calls] or 'none'} | "
              f"{'PASS' if rec['passed'] else 'FAIL ' + str([k for k, v in checks.items() if not v])} | {info or ''}")
        if i < len(conv["turns"]):
            time.sleep(PACE_SECONDS)
    n = len(store.list_applications(student_id))
    results[conv["id"]] = {"status": "ok", "title": conv["title"], "student_id": student_id, "turns": turns,
                           "applications_found": n, "no_unintended_writes": n == conv["expect_applications"],
                           "last_resume_text": doc}
    OUT_PATH.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return "ok"


def summarise(convs: list[dict], results: dict) -> None:
    if any(results.get(c["id"], {}).get("status") != "ok" for c in convs):
        print("\nINCOMPLETE: some conversations are not finished. Metrics NOT computed. Rerun to resume.")
        return
    n_turns = n_pass = 0
    per_check: dict[str, list[int]] = {}
    for c in convs:
        r = results[c["id"]]
        print(f"\n{c['id']} {r['title']}")
        for i, t in enumerate(r["turns"], 1):
            n_turns += 1
            n_pass += t["passed"]
            bad = [k for k, v in t["checks"].items() if not v]
            print(f"  turn {i} {'PASS' if t['passed'] else 'FAIL ' + str(bad)} | {[x['tool'] for x in t['tools']] or 'none'}"
                  f"\n     You: {t['message']}\n     Assistant: {t['answer'][:300]}\n     info: {t['info']}")
            for k, v in t["checks"].items():
                per_check.setdefault(k, [0, 0])
                per_check[k][0] += v
                per_check[k][1] += 1
    print(f"\nTurns that passed all their checks: {n_pass}/{n_turns}")
    print("Per check: " + ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(per_check.items())))
    print(f"Saved: {OUT_PATH}. Read the answers above: the checks do not measure wording.")


def main() -> None:
    doc = json.loads(SCRIPTS_PATH.read_text(encoding="utf-8"))
    profile = CandidateProfile(**json.loads(Path(doc["profile_file"]).read_text(encoding="utf-8"))["profile"])
    jobs = load_jobs()
    db.init_db()
    results = json.loads(OUT_PATH.read_text(encoding="utf-8")) if OUT_PATH.exists() else {}
    for conv in doc["conversations"]:
        if results.get(conv["id"], {}).get("status") == "ok":
            print(f"{conv['id']}: already done, skipping")
            continue
        print(f"{conv['id']}: {conv['title']}")
        if run_conversation(conv, profile, jobs, results) == "error":
            print("Stopping at the first AI error; rerun the same command later (this conversation restarts).")
            break
    summarise(doc["conversations"], results)


if __name__ == "__main__":
    main()
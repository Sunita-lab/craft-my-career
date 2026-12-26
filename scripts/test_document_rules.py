"""Offline test: one set of documents per message, and every generated set stays available.

Run: python -m scripts.test_document_rules   (no LLM calls)
"""
from types import SimpleNamespace as NS

from src.assistant import agent, tools
from src.assistant.session import Session
from src.profile.schema import CandidateProfile

JOBS = {j: {"job_id": j, "title": "Intern", "company": j, "location": "Remote"} for j in ("JOB-004", "JOB-009")}


def main() -> None:
    queue = []
    agent.route = lambda message, session, tool_results=None: NS(
        tool=queue.pop(0) if queue else "none", args=NEXT.pop(0) if NEXT else {}, reason="", attempts=1,
        first_attempt_problems=[])
    agent.ask_llm = lambda *a, **k: "Here is your answer."
    tools.tailor_application = lambda p, job: NS(resume_text=f"RESUME {job['job_id']}",
                                                 app=NS(cover_letter=f"LETTER {job['job_id']}"))
    session = Session(profile=CandidateProfile(name="Test"), jobs=JOBS)
    checks = []

    queue[:] = ["tailor_application", "tailor_application"]
    NEXT[:] = [{"job_id": "JOB-004"}, {"job_id": "JOB-009"}]
    turn = agent.respond("resume for the second one", session)
    checks.append(("a second job in the same message is not generated",
                   len(turn.results) == 1 and list(session.documents) == ["JOB-004"]))

    queue[:] = ["tailor_application"]
    NEXT[:] = [{"job_id": "JOB-009"}]
    agent.respond("now JOB-009", session)
    text = agent.document_text(session)
    checks.append(("both documents stay available", "RESUME JOB-004" in text and "RESUME JOB-009" in text))
    checks.append(("the newer one is marked latest", text.index("(latest)") > text.index("RESUME JOB-004")))
    memory = session.memory_text()
    checks.append(("memory lists both jobs", "JOB-004" in memory and "JOB-009" in memory))

    session.page_list = [("JOB-004", 63)]
    session.last_job_ids = ["JOB-009"]           # a list Crafty made later
    memory = session.memory_text()
    checks.append(("the page list survives a later chat list",
                   "Opportunity Crafter page list" in memory and "score 63/100" in memory))

    session.page_list = [("JOB-009", 63)]
    session.documents.clear()
    session.last_job_ids, session.selected_job_id = ["JOB-004"], None
    checks.append(("the answer check accepts a job id from the page list",
                   "JOB-009" in agent._allowed_ids([], session, "list?")))

    for name, ok in checks:
        print(("OK   " if ok else "FAIL ") + name)
    print(f"{sum(ok for _, ok in checks)}/{len(checks)} checks OK")


NEXT: list = []

if __name__ == "__main__":
    main()

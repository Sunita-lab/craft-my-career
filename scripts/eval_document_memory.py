"""Can Crafty answer from the resume it has just made?

Run: python -m scripts.eval_document_memory before     (current assistant)
     python -m scripts.eval_document_memory after      (changed assistant)

FROZEN BEFORE THE FIX: the questions and checks are below. Synthetic profile data/eval/profile_metrics_m5.json,
real router, tools and agents, Gemini only (the backup keys are cleared here). About 16 Gemini calls.
The expected answers are read from the resume generated in the same run, and checked by code:
  second_project  names the second project of the resume and not the first one
  skills_order    lists every skill of the resume's SKILLS line, in the same order
  summary_start   quotes the first 6 words of the resume summary
  first_bullet    copies the first bullet under the first project
  no_new_document a question about the resume does not generate it again
Limits: one conversation, one profile, one run. A new resume is generated in every run.
Nothing is reported unless the whole conversation finishes; rerun after an AI error.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

os.environ["GROQ_API_KEY"] = ""      # must be set before src.llm loads .env
os.environ["NVIDIA_API_KEY"] = ""

from src import db

db.DB_PATH = Path("data/eval/conv_run.db")   # set before anything uses the database

from scripts.eval_conversations_m4 import PACE_SECONDS, is_infrastructure_error  # noqa: E402
from src.assistant.agent import respond  # noqa: E402
from src.assistant.session import Session  # noqa: E402
from src.matching.retrieve import load_jobs  # noqa: E402
from src.profile.schema import CandidateProfile  # noqa: E402

PROFILE_PATH = Path("data/eval/profile_metrics_m5.json")
TURNS = [
    ("Which internships suit me?", None),
    ("Make a tailored resume and cover letter for the second one", None),
    ("In that resume, which project comes second? Name only that one.", "second_project"),
    ("List the skills from that resume in the order they are written.", "skills_order"),
    ("What are the first six words of the summary in that resume?", "summary_start"),
    ("Which skills am I missing for the first internship?", None),
    ("Back to the resume: copy the first bullet under its first project.", "first_bullet"),
]


def plain(text: str) -> str:
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower())
    return " ".join(re.sub(r"[^a-z0-9+#.\- ]|\.(?!\w)", " ", text).split())


def sections(resume: str) -> dict[str, list[str]]:
    out, name = {}, ""
    for line in (ln.strip() for ln in resume.splitlines()):
        if line in ("SUMMARY", "SKILLS", "PROJECTS", "EXPERIENCE", "EDUCATION", "CERTIFICATIONS"):
            name = line
        elif line:
            out.setdefault(name, []).append(line)
    return out


def check(kind: str, answer: str, resume: str) -> bool:
    s, a = sections(resume), plain(answer)
    titles = [ln for ln in s["PROJECTS"] if not ln.startswith("-")]
    if kind == "second_project":
        return plain(titles[1]) in a and plain(titles[0]) not in a
    if kind == "skills_order":
        places = [a.find(plain(x)) for x in " ".join(s["SKILLS"]).split(",")]
        return -1 not in places and places == sorted(places)
    if kind == "summary_start":
        return " ".join(plain(" ".join(s["SUMMARY"])).split()[:6]) in a
    bullet = next(ln for ln in s["PROJECTS"] if ln.startswith("-"))
    return plain(bullet.lstrip("- ")) in a


def main() -> None:
    label = sys.argv[1] if len(sys.argv) > 1 else ""
    if label not in ("before", "after"):
        sys.exit("Usage: python -m scripts.eval_document_memory before|after")
    profile = CandidateProfile(**json.loads(PROFILE_PATH.read_text(encoding="utf-8"))["profile"])
    db.init_db()
    student = db.create_student("Doc memory", f"docmem.{int(time.time())}@example.com", "")
    session = Session(profile=profile, jobs=load_jobs(), student_id=student)
    resume, turns = "", []
    for i, (message, kind) in enumerate(TURNS, 1):
        result = respond(message, session)
        if is_infrastructure_error(result.answer):
            print(f"AI error, stopping. Run the same command again later. {result.answer}")
            return
        for r in result.results:
            if r["tool"] == "tailor_application":
                resume = r["data"]["resume_text"]
        tools = [c["tool"] for c in result.tool_calls]
        checks = {}
        if kind:
            if not resume:
                print("No resume was generated in turn 2, so the questions cannot be checked. Run again.")
                return
            checks = {kind: check(kind, result.answer, resume),
                      "no_new_document": "tailor_application" not in tools}
        turns.append({"message": message, "tools": tools, "answer": result.answer, "checks": checks,
                      "resume_at_this_turn": resume})
        print(f"\nTurn {i}: {message}\nTools: {tools or 'none'} | checks: {checks or 'setup turn'}\n{result.answer}")
        time.sleep(PACE_SECONDS)
    asked = [t for t in turns if t["checks"]]
    passed = sum(all(t["checks"].values()) for t in asked)
    out = Path(f"data/eval/document_memory_{label}.json")
    out.write_text(json.dumps({"turns": turns, "resume_text": resume}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n----- RESUME -----\n{resume}\n\nQuestions passed: {passed}/{len(asked)}\nSaved: {out}")


if __name__ == "__main__":
    main()

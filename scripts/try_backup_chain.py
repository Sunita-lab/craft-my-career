"""Informal check: can a backup provider do the resume parsing when Gemini is down? (3 synthetic resumes)

Gemini is made to fail on purpose (a fake 503), so ask_llm() has to use the backup provider you choose.
Metrics fixed before running: name, email and phone equal to the ground truth; the set of technical skills
equal to the ground-truth skills (ignoring upper/lower case); same number of education entries; same number
of projects. This is not an evaluation: 3 resumes, 1 run each, a proxy ground truth.

Run from the project root:   python -m scripts.try_backup_chain groq
                             python -m scripts.try_backup_chain nvidia
It makes a few requests to the chosen provider (3 seconds apart). Results: data/eval/backup_parse_check.json
"""
import json
import os
import sys
import time
from pathlib import Path

from google.genai import errors

import src.llm as llm
from src.resume_parser.extract_text import extract_text_from_pdf
from src.resume_parser.parse_resume import parse_resume

RESUMES = ["resume_01", "resume_04", "resume_07"]
RESUME_DIR = Path("data/resumes")
OUT_PATH = Path("data/eval/backup_parse_check.json")


def compare(profile, truth: dict) -> dict:
    """The fixed metrics, each True or False."""
    return {
        "name": profile.name == truth["name"],
        "email": profile.email == truth["email"],
        "phone": profile.phone == truth["phone"],
        "technical_skills": {s.lower() for s in profile.skills.technical} == {s.lower() for s in truth["skills"]},
        "education_count": len(profile.education) == len(truth["education"]),
        "project_count": len(profile.projects) == len(truth["projects"]),
    }


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in ("groq", "nvidia"):
        print("Usage: python -m scripts.try_backup_chain groq   (or nvidia)")
        return
    provider = sys.argv[1]
    other = "NVIDIA_API_KEY" if provider == "groq" else "GROQ_API_KEY"
    os.environ.pop(other, None)           # only the chosen backup stays in the chain

    def gemini_down(model, prompt, config):
        raise errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "simulated outage"}})

    llm._generate = gemini_down
    llm.time.sleep = lambda s: None       # do not wait for the Gemini retries

    results = json.loads(OUT_PATH.read_text(encoding="utf-8")) if OUT_PATH.exists() else {}
    results.setdefault(provider, {})
    for name in RESUMES:
        truth = json.loads((RESUME_DIR / f"{name}.json").read_text(encoding="utf-8"))
        text = extract_text_from_pdf(RESUME_DIR / f"{name}.pdf")
        started = time.time()
        try:
            profile = parse_resume(text)
            checks = compare(profile, truth)
            entry = {"seconds": round(time.time() - started, 1), "answered_by": llm.last_used(), "checks": checks}
        except Exception as e:  # report every failure, do not hide it
            entry = {"seconds": round(time.time() - started, 1), "failed": f"{type(e).__name__}: {str(e)[:200]}"}
        results[provider][name] = entry
        OUT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")   # saved after every resume
        print(name, entry)
        time.sleep(3)


if __name__ == "__main__":
    main()
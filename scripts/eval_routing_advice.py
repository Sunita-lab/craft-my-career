"""Routing test: an advice question must not build documents, an explicit request still must.

Run: python -m scripts.eval_routing_advice before     (current router)
     python -m scripts.eval_routing_advice after      (changed router)

One router decision per case (about 12 Gemini calls plus retries). Gemini only: the backup keys are
cleared here. Cases are frozen in data/eval/routing_scripts_advice.json. An advice case passes when the
tool is not tailor_application; a request case passes when it is tailor_application for the named job.
Saved after every case, so a rerun continues. Metrics are printed only when all cases are finished.
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ["GROQ_API_KEY"] = ""      # must be set before src.llm loads .env
os.environ["NVIDIA_API_KEY"] = ""

from src.assistant.router import RouterError, route  # noqa: E402
from src.assistant.session import Session  # noqa: E402
from src.llm import LLMError  # noqa: E402
from src.matching.retrieve import load_jobs  # noqa: E402
from src.profile.schema import CandidateProfile  # noqa: E402

CASES_PATH = Path("data/eval/routing_scripts_advice.json")
PROFILE_PATH = Path("data/eval/profile_metrics_m5.json")
PAUSE_SECONDS = 15


def passed(case: dict, tool: str | None, args: dict) -> bool:
    if tool is None:
        return False
    if case["kind"] == "advice":
        return tool != "tailor_application"
    return tool == "tailor_application" and args.get("job_id") == case["job_id"]


def main() -> None:
    label = sys.argv[1] if len(sys.argv) > 1 else ""
    if label not in ("before", "after"):
        sys.exit("Usage: python -m scripts.eval_routing_advice before|after")
    out = Path(f"data/eval/routing_advice_{label}.json")
    doc = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    profile = CandidateProfile(**json.loads(PROFILE_PATH.read_text(encoding="utf-8"))["profile"])
    jobs = load_jobs()
    results = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}

    for case in doc["cases"]:
        if case["id"] in results:
            continue
        session = Session(profile=profile, jobs=jobs, student_id=1)
        session.last_job_ids = list(doc["last_job_ids"])
        try:
            d = route(case["message"], session)
            rec = {"tool": d.tool, "args": d.args, "reason": d.reason, "attempts": d.attempts,
                   "first_attempt_problems": d.first_attempt_problems}
        except RouterError as e:
            rec = {"tool": None, "args": {}, "reason": str(e)[:200], "attempts": 3,
                   "first_attempt_problems": e.problems}
        except LLMError as e:
            print(f"{case['id']}: AI error, stopping. Run the same command again later. {str(e)[:150]}")
            return
        rec["passed"] = passed(case, rec["tool"], rec["args"])
        results[case["id"]] = {**case, **rec}
        out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"{case['id']} {'PASS' if rec['passed'] else 'FAIL'} | {rec['tool']} | {case['message']}")
        time.sleep(PAUSE_SECONDS)

    for kind in ("advice", "request"):
        rows = [results[c["id"]] for c in doc["cases"] if c["kind"] == kind]
        print(f"{kind}: {sum(r['passed'] for r in rows)}/{len(rows)} passed")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
"""Run the tests that need no API and no internet. Used by GitHub Actions.

Run: python -m scripts.run_offline_tests

A fake API key is set, so a test that tries a real call fails instead of spending quota.
A script fails if it exits with an error, prints a line starting with FAIL, reports
fewer passes than checks, or takes more than 120 seconds.
"""
import os
import re
import subprocess
import sys

TESTS = [
    "assistant_agent", "assistant_tools", "auth", "crafty_context", "document_rules", "guide",
    "has_skill_m4", "interview_agent", "interview_validate", "llm_errors", "llm_providers", "llm_retry",
    "match_store", "profile_page", "qualification_agent", "qualification_validate", "resume_agent",
    "resume_title_fix", "resume_validate", "router", "skill_gap_agent", "skill_gap_validate",
    "tracker_logic", "tracker_store", "tracker_tools",
]


def problem(name: str) -> str:
    env = {**os.environ, "GEMINI_API_KEY": "offline-fake-key", "GROQ_API_KEY": "", "NVIDIA_API_KEY": "",
           "PYTHONIOENCODING": "utf-8"}
    try:
        run = subprocess.run([sys.executable, "-m", f"scripts.test_{name}"], env=env, capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return "took more than 120 seconds"
    out = run.stdout + run.stderr
    failed = [ln for ln in out.splitlines() if ln.lstrip().startswith("FAIL")]
    short = [m.group(0) for m in re.finditer(r"(\d+)/(\d+) (?:checks OK|passed)", out) if m[1] != m[2]]
    if run.returncode != 0 or failed or short:
        return "\n".join(failed + short + out.splitlines()[-15:])
    return ""


def main() -> None:
    bad = 0
    for name in TESTS:
        found = problem(name)
        print(f"{'FAIL' if found else 'ok  '} test_{name}", flush=True)
        if found:
            bad += 1
            print(found)
    print(f"{len(TESTS) - bad}/{len(TESTS)} test scripts passed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

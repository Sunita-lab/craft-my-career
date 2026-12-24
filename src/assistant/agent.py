"""Career Assistant agent loop: router -> tool -> router -> ... -> answer.

Each turn runs at most MAX_STEPS tool calls. The router (validated, with retry) picks the tool;
'none' ends the loop. The final answer is written by the LLM from the tool results and the
memory only, and is checked in code: it may not mention a job id that is not in the results,
the memory or the student's message. Long outputs (resume, cover letter, interview questions)
are shown by the UI as they are and are not rewritten by the LLM.
"""
import json
import re
from dataclasses import dataclass, field

from src.assistant.router import RouterError, route
from src.assistant.session import Session
from src.assistant.tools import NO_TOOL, compact_for_llm, run_tool
from src.llm import LLMError, ask_llm

MAX_STEPS = 3
MAX_ANSWER_TRIES = 3

LLM_MESSAGES = {
    "rate_limit": "The AI service is rate-limited right now. Please wait about a minute and try again.",
    "daily_quota": "The daily AI quota looks exhausted. Please try again later.",
    "unavailable": "The AI service is busy. Please try again in a minute.",
    "timeout": "The AI service did not answer in time. Please try again.",
    "fatal": "The AI request was rejected. Please check the API key and model names in .env.",
}

ANSWER_SYSTEM = (
    "You are a friendly career assistant for engineering students looking for internships. "
    "Answer using only the tool results and the memory you are given. Never invent jobs, "
    "numbers, skills or facts."
)

ANSWER_PROMPT = """MEMORY:
{memory}

TOOL RESULTS OF THIS TURN:
{results}

LATEST GENERATED DOCUMENT (the real text the student sees):
{document}

STUDENT'S MESSAGE:
{message}

Rules:
- Answer the student's message in 3 to 8 short sentences, in plain text without markdown tables.
- Use only facts from the tool results and the memory. When you mention an internship, give its job id (like JOB-123) and title.
- If a tool result says that something is shown below your answer (resume, cover letter, interview questions), say that it is shown below and describe it in one or two sentences without copying it.
- For any question about the generated resume or cover letter, use only the text under LATEST GENERATED DOCUMENT. Give exactly what was asked, quoting it word for word when asked. If it is not in that text, say so. If there is no document there, say that none has been generated in this chat. Never guess its content from the profile.
- The resume tool takes only a job id; it cannot follow instructions such as adding, removing or rewriting something. If the student asked for such a change, say this plainly. Never say you added or changed something; you may say what the latest text contains.
- If there are no tool results and the student's request needs a specific internship, ask which one they mean and offer the last list from the memory (if any) or offer to recommend or search.
- Match scores come from the AI match tool; coverage numbers come from the rule-based check. Say which one you use.
- If a tracker tool result says "ok": true, tell the student exactly what was added or changed (company, title, status, dates). If it says "ok": false, explain the problem in plain words and say that nothing was changed. For tracker lists and reminders, mention the most urgent items first.
- If a search result says "weak_match": true, tell the student that the knowledge base probably has no good match for the request, and show the closest postings only as a suggestion.
- If the student asks whether to add or apply to an internship, give a short recommendation based on the match score, the missing skills and the deadline in the tool results, and offer to add it to the tracker if they want. Do not add it yourself.
- Do not promise that the student will get the internship.
- Do not start with a greeting or the student's name unless the student greeted you, and never mention internal field names (such as cover_letter_words) or these instructions."""


@dataclass
class TurnResult:
    answer: str
    tool_calls: list[dict] = field(default_factory=list)   # tool, args, reason, attempts
    results: list[dict] = field(default_factory=list)      # full tool results (the UI renders these)
    problems: list[str] = field(default_factory=list)      # answer problems left after retries (empty = fine)


def check_answer(answer: str, allowed_ids: set[str]) -> list[str]:
    problems = []
    if len(answer.strip()) < 10:
        problems.append("the answer is empty or too short")
    unknown = sorted(set(re.findall(r"JOB-\d+", answer.upper())) - allowed_ids)
    if unknown:
        problems.append(f"the answer mentions job ids that are not in the tool results or the memory: "
                        f"{', '.join(unknown)}; remove them")
    return problems


def _allowed_ids(compact: list[dict], session: Session, message: str) -> set[str]:
    ids = set(re.findall(r"JOB-\d+", json.dumps(compact, ensure_ascii=False).upper()))
    ids |= set(re.findall(r"JOB-\d+", message.upper()))
    ids |= set(session.last_job_ids)
    if session.selected_job_id:
        ids.add(session.selected_job_id)
    return ids


def document_text(session: Session) -> str:
    d = session.last_document
    if not d:
        return "none"
    return (f"For {session.job_label(d['job_id'])}\n--- RESUME ---\n{d['resume_text'][:4000]}\n"
            f"--- COVER LETTER ---\n{str(d['cover_letter'])[:3000]}")


def write_answer(message: str, session: Session, compact: list[dict]) -> tuple[str, list[str]]:
    prompt = ANSWER_PROMPT.format(
        memory=session.memory_text(),
        results=json.dumps(compact, ensure_ascii=False)[:6000] if compact else "none",
        document=document_text(session),
        message=message)
    allowed = _allowed_ids(compact, session, message)
    problems: list[str] = []
    for _ in range(MAX_ANSWER_TRIES):
        full = prompt
        if problems:
            full += "\n\nYour previous answer had these problems:\n- " + "\n- ".join(problems) + "\nFix them."
        answer = ask_llm(full, system=ANSWER_SYSTEM, json_mode=False, temperature=0.0).strip()
        problems = check_answer(answer, allowed)
        if not problems:
            return answer, []
    return ("I could not write a reliable answer this time. The tool results are shown below; "
            "please try asking again."), problems


def respond(message: str, session: Session, max_steps: int = MAX_STEPS) -> TurnResult:
    """One conversational turn. Never raises for LLM or tool failures; returns a friendly answer."""
    turn = TurnResult(answer="")
    compact: list[dict] = []
    try:
        for step in range(1, max_steps + 1):
            decision = route(message, session, tool_results=compact)
            session.tool_log.append({"message": message, "step": step, "tool": decision.tool,
                                     "args": decision.args, "attempts": decision.attempts,
                                     "first_attempt_problems": decision.first_attempt_problems})
            if decision.tool == NO_TOOL:
                break
            if any(c["tool"] == decision.tool and c["args"] == decision.args for c in turn.tool_calls):
                break  # the same call again would add nothing
            result = run_tool(decision.tool, decision.args, session)
            turn.tool_calls.append({"tool": decision.tool, "args": decision.args,
                                    "reason": decision.reason, "attempts": decision.attempts})
            turn.results.append(result)
            compact.append(compact_for_llm(result))
        turn.answer, turn.problems = write_answer(message, session, compact)
    except LLMError as e:
        turn.answer = LLM_MESSAGES.get(e.category, f"The AI request failed: {e}")
    except RouterError:
        turn.answer = "I could not work out what to do with that message. Could you rephrase it?"
    except Exception as e:  # noqa: BLE001  (a tool or agent failed; keep the chat alive)
        turn.answer = f"Something went wrong while running a tool ({type(e).__name__}: {str(e)[:150]}). Please try again."
    session.add_turn("user", message)
    session.add_turn("assistant", turn.answer)
    return turn
"""Crafty AI career companion chat section of the Streamlit app."""
import streamlit as st
import html

from app.common import TARGET_KEY
from src.assistant.agent import respond
from src.assistant.session import Session
from src.db import get_profile
from src.matching.retrieve import load_jobs
from src.profile.schema import CandidateProfile

def sync_context(chat: dict, student_id: int) -> None:
    """Tell Crafty what the student already sees in the other pages.

    The internship list from Opportunity Crafter becomes "the last list shown", and the target
    internship chosen in Skill, Resume or Interview Crafter becomes the selected job. Each is copied
    only when it changed, so what Crafty itself shows or selects later is not overwritten.
    """
    session = chat["session"]
    state = st.session_state.get("match_results")
    if state and state[0] == student_id and chat.get("synced_matches") != id(state[1]):
        session.last_job_ids = [item["job"]["job_id"] for item in state[1]]
        session.page_list = [(item["job"]["job_id"], item["match"].score) for item in state[1]]
        chat["synced_matches"] = id(state[1])
    target = st.session_state.get(TARGET_KEY)
    if target in session.jobs and chat.get("synced_target") != target:
        session.selected_job_id = target
        chat["synced_target"] = target


QUESTION_TYPES = [
    ("technical", "Technical"),
    ("resume_based", "Resume-based"),
    ("project_based", "Project-based"),
    ("role_specific", "Role-specific"),
    ("hr", "HR / general"),
]

STARTER_PROMPTS = [
    "Which internships suit my profile?",
    "What skills am I missing for my top match?",
    "Check my upcoming deadlines",
]


def _pct(x):
    return "-" if x is None else f"{round(x * 100)}%"


def _job_line(r: dict) -> str:
    line = f"- **{r['job_id']}** {r['title']} | {r['company']} | {r['location']}"
    if "required_coverage" in r:
        line += f" | required skills covered: {_pct(r['required_coverage'])}"
        if r.get("missing_required"):
            line += f" | missing required: {', '.join(r['missing_required'])}"
    return line


def _render_board(b: dict) -> None:
    st.caption(
        f"📋 Tracker summary: {b['total']} total · {b['active']} active · {b['upcoming_deadlines']} deadlines "
        f"(7 days) · {b['interviews_scheduled']} interviews · {b['offers']} offers · {b['rejected']} rejected"
    )


def _render_tracker_change(d: dict) -> None:
    if not d.get("ok"):
        st.markdown(f"**Tracker not changed:** {d['error']}")
        return
    a = d["application"]
    verb = "Added to your tracker" if d["action"] == "added" else "Tracker updated"
    line = f"✅ **{verb}:** {a['title']} | {a['company']} | {a['job_id'] or 'manual entry'} | status: {a['status']}"
    if a["deadline"]:
        line += f" | deadline: {a['deadline']}"
    if a["interview_date"]:
        line += f" | interview: {a['interview_status']}, {a['interview_date']}"
    st.markdown(line)
    for field, (old, new) in (d.get("changed") or {}).items():
        st.markdown(f"- {field.replace('_', ' ')}: {old or '-'} → {new or '-'}")
    if d.get("note_added"):
        st.markdown("- Note saved")
    st.caption("View and edit full details anytime in Application Tracker.")


def render_result(result: dict) -> None:
    tool, d = result["tool"], result["data"]
    if tool in ("recommend_internships", "search_internships"):
        st.markdown("\n".join(_job_line(r) for r in d["internships"]) or "No matching internships found.")
        if d.get("how"):
            st.caption(d["how"])
        if d.get("weak_match"):
            st.caption(
                "Note: These postings are below the strong-confidence threshold, so they are shown as closest suggestions."
            )
    elif tool == "compare_jobs":
        lines = []
        for r in d["comparison"]:
            lines.append(
                _job_line(r)
                + f" | {r.get('duration') or '-'} | {r.get('stipend') or '-'}"
                + f" | preferred covered: {_pct(r['preferred_coverage'])}"
            )
        st.markdown("\n".join(lines))
        st.caption("Coverage percentages come from rule-based skill matching.")
    elif tool == "job_details":
        st.markdown(
            f"**{d['job_id']}** {d['title']} | {d['company']} | {d['location']} | "
            f"{d.get('duration') or '-'} | {d.get('stipend') or '-'}"
        )
        st.markdown(f"**Description:** {d['description']}")
        st.markdown("**Responsibilities:**\n" + "\n".join(f"- {x}" for x in d["responsibilities"]))
        st.markdown(f"**Required skills:** {', '.join(d['required_skills']) or '-'}")
        st.markdown(f"**Preferred skills:** {', '.join(d['preferred_skills']) or '-'}")
        st.markdown(f"**Qualifications:** {'; '.join(d['qualifications']) or '-'}")
        st.markdown(
            f"**Experience:** {d.get('experience_required') or '-'} | "
            f"**Education:** {d.get('education_required') or '-'}"
        )
    elif tool == "explain_match":
        m = d["match"]
        st.markdown(f"**AI match score: {m['score']}/100** for {d['job']['job_id']} {d['job']['title']}")
        st.markdown(f"✅ **Matched skills:** {', '.join(m['matched_skills']) or '-'}")
        st.markdown(f"⚠️ **Missing skills:** {', '.join(m['missing_skills']) or '-'}")
        st.markdown(f"**Why:** {m['reasoning']}")
    elif tool == "skill_gap":
        st.markdown(
            f"**Skill gap for {d['job']['job_id']} {d['job']['title']}** "
            f"(required skills covered: {_pct(d['required_coverage'])})"
        )
        st.markdown(f"**Summary:** {d['summary']}")
        for g in d["gaps"]:
            with st.expander(f"{g['priority']}. {g['skill']} ({g['importance']})"):
                st.markdown(f"**Why it matters:** {g['why_it_matters']}")
                st.markdown(
                    "**How to learn it:**\n"
                    + "\n".join(f"{n}. {s}" for n, s in enumerate(g["learning_steps"], 1))
                )
                st.markdown(f"**Project idea:** {g['project_idea']}")
        if d["partly_demonstrated"]:
            st.markdown(
                "**Listed in your skills but not shown in any project:** " + ", ".join(d["partly_demonstrated"])
            )
    elif tool == "interview_prep":
        st.markdown(f"**Interview preparation for {d['job']['job_id']} {d['job']['title']}**")
        for qtype, label in QUESTION_TYPES:
            qs = [q for q in d["questions"] if q["type"] == qtype]
            if qs:
                with st.expander(f"{label} questions ({len(qs)})"):
                    for n, q in enumerate(qs, 1):
                        st.markdown(f"**{n}. [{q['difficulty']}] {q['question']}**")
                        st.markdown(f"💡 *Tip:* {q['prep_tip']}")
        st.markdown(
            "**Topics to revise:**\n"
            + "\n".join(f"- **{t['topic']}** ({t['reason'].replace('_', ' ')}): {t['why']}" for t in d["revise_topics"])
        )
        st.markdown(f"**Strategy:** {d['strategy']}")
    elif tool == "tailor_application":
        st.markdown(
            f"**Tailored application for {d['job']['job_id']} {d['job']['title']}** "
            "(built strictly from your profile facts — review before sending)"
        )
        st.markdown("**Resume**")
        st.text(d["resume_text"])
        st.markdown("**Cover letter**")
        st.text(d["cover_letter"])
    elif tool in ("track_internship", "update_application"):
        _render_tracker_change(d)
    elif tool == "list_applications":
        if not d["applications"]:
            st.markdown("No applications in your tracker match right now.")
        for a in d["applications"]:
            line = f"- **{a['job_id'] or 'manual'}** {a['title']} | {a['company']} | {a['status']}"
            if a["deadline"]:
                line += f" | deadline {a['deadline']}"
            if a["interview_date"]:
                line += f" | interview {a['interview_date']}"
            st.markdown(line)
        if d["count"] > d["shown"]:
            st.caption(f"Showing {d['shown']} of {d['count']}. Open Application Tracker for the full list.")
        _render_board(d["dashboard"])
    elif tool == "upcoming_reminders":
        st.markdown("\n".join(f"- {r['message']}" for r in d["reminders"]) or "Nothing is due in the next 7 days.")
        _render_board(d["dashboard"])


def _render_turns(turns: list[dict]) -> None:
    """Render a familiar chat transcript with visibly separate speaker turns."""
    for t in turns:
        with st.chat_message("user"):
            st.markdown(t["user"])
        with st.chat_message("assistant", avatar="✨"):
            st.markdown(t["answer"])
            for result in t["results"]:
                with st.container(border=True):
                    render_result(result)
            if t["problems"]:
                st.caption("Validation note: " + "; ".join(t["problems"]))
def render_assistant(rows):
    names = {r["id"]: r["name"] for r in rows}
    ready = [i for i in names if get_profile(i) is not None]
    if not ready:
        st.info("Start with Profile Crafter and upload a synthetic resume so Crafty can personalize guidance for you.")
        return

    col_top1, col_top2 = st.columns([2.5, 1], vertical_alignment="bottom")
    with col_top1:
        student_id = st.selectbox(
            "Active profile",
            options=ready,
            format_func=lambda i: f"{names[i]} (ID: {i})",
            key="as_student",
        )
    with col_top2:
        new_chat = st.button("🔄 Start New Chat", key="as_new", use_container_width=True)

    chat = st.session_state.get("as_chat")
    if chat is None or chat["student_id"] != student_id or new_chat:
        profile = CandidateProfile.model_validate_json(get_profile(student_id)["profile_json"])
        chat = {
            "student_id": student_id,
            "session": Session(profile=profile, jobs=load_jobs(), student_id=student_id),
            "turns": [],
        }
        st.session_state["as_chat"] = chat
    sync_context(chat, student_id)

    with st.container(border=True):
        greeting = f"Hi {names[student_id]}! I'm Crafty."
        if not st.session_state.get("as_greeting_seen"):
            letters = []
            for index, char in enumerate(greeting):
                safe_char = "&nbsp;" if char == " " else html.escape(char)
                letters.append(f'<span class="cmc-typing-char" style="animation-delay:{index * 0.035:.3f}s">{safe_char}</span>')
            st.markdown(
                '<div class="cmc-crafty-greeting">💬 ' + ''.join(letters) + '</div>',
                unsafe_allow_html=True,
            )
            st.session_state["as_greeting_seen"] = True
        else:
            st.markdown(f"### 💬 {html.escape(greeting)}")
        st.markdown(
            "I’m your AI career companion. I can help you discover fitting internships, analyze skill gaps, "
            "prepare for interviews, tailor your resume, or update your Application Tracker."
        )
        st.caption("Quick suggestions — click one to ask right away:")
        qcols = st.columns(len(STARTER_PROMPTS))
        quick_msg = None
        for idx, prompt_text in enumerate(STARTER_PROMPTS):
            if qcols[idx].button(f"✨ {prompt_text}", key=f"as_quick_{idx}", use_container_width=True):
                quick_msg = prompt_text

    with st.container(border=True):
        st.markdown('<div class="cmc-chat-section-title">💬 Your conversation</div>', unsafe_allow_html=True)
        history = st.container()

    with st.container(border=True):
        st.markdown('<div class="cmc-chat-composer-title">Message Crafty</div>', unsafe_allow_html=True)
        with st.form("as_form", clear_on_submit=True):
            msg = st.text_input(
                "Message Crafty",
                placeholder="Ask about internships, skill gaps, interview prep, or your tracker...",
                label_visibility="collapsed",
            )
            sent = st.form_submit_button("Send to Crafty  ➜", type="primary", use_container_width=True)

    st.caption(
        "Tip: Crafty remembers the context of this conversation! Try follow-ups like 'Why is the second one a good match?', "
        "'What am I missing for it?', or 'Add it to my tracker'."
    )

    outgoing = quick_msg or (msg.strip() if sent and msg.strip() else None)
    if outgoing:
        with st.spinner("Crafty is thinking and checking your career tools..."):
            turn = respond(outgoing, chat["session"])
        chat["turns"].append({
            "user": outgoing,
            "answer": turn.answer,
            "results": turn.results,
            "problems": turn.problems,
        })

    with history:
        _render_turns(chat["turns"])
"""Conversation memory of the Career Assistant."""
from dataclasses import dataclass, field

from src.profile.schema import CandidateProfile

MAX_HISTORY = 12   # turns kept
PROMPT_TURNS = 6   # turns shown to the router


@dataclass
class Session:
    profile: CandidateProfile
    jobs: dict                                   # job_id -> job dict (the knowledge base)
    selected_job_id: str | None = None           # the job being discussed
    last_job_ids: list[str] = field(default_factory=list)   # last list shown ("the second one")
    page_list: list[tuple] = field(default_factory=list)    # (job_id, score) as on the Opportunity Crafter page
    history: list[dict] = field(default_factory=list)       # {"role": "user"|"assistant", "text": str}
    tool_log: list[dict] = field(default_factory=list)      # one entry per tool decision (routing eval)
    student_id: int | None = None                # needed by the tracker tools (None = tracker not available)
    documents: dict = field(default_factory=dict)   # job_id -> generated texts, oldest first

    def add_turn(self, role: str, text: str) -> None:
        self.history.append({"role": role, "text": text})
        self.history = self.history[-MAX_HISTORY:]

    def job_label(self, job_id: str) -> str:
        j = self.jobs.get(job_id, {})
        return f"{job_id} ({j.get('title', '?')} at {j.get('company', '?')})"

    def memory_text(self) -> str:
        p = self.profile
        lines = [
            f"Student: {p.name}; education: {', '.join(e.degree for e in p.education) or 'not stated'}",
            f"Student skills: {', '.join(p.skills.technical) or 'none listed'}",
            f"Student projects: {', '.join(x.title for x in p.projects) or 'none'}",
            "Selected job: " + (self.job_label(self.selected_job_id) if self.selected_job_id else "none"),
        ]
        if self.last_job_ids:
            lines.append("Last list shown to the student:")
            lines += [f"  {n}. {self.job_label(j)}" for n, j in enumerate(self.last_job_ids, 1)]
        else:
            lines.append("Last list shown to the student: none")
        if self.page_list:
            lines.append("The student's Opportunity Crafter page list (scored by the AI match tool; this is NOT "
                         "the same as lists you make in chat):")
            lines += [f"  {n}. {self.job_label(j)}" + (f", score {s}/100" if s is not None else "")
                      for n, (j, s) in enumerate(self.page_list, 1)]
        if self.documents:
            lines.append("Resumes and cover letters generated in this chat, oldest first (their text is available "
                         "to the answer step): " + "; ".join(self.job_label(j) for j in self.documents))
        else:
            lines.append("Resumes and cover letters generated in this chat: none")
        recent = self.history[-PROMPT_TURNS:]
        if recent:
            lines.append("Recent conversation:")
            lines += [f"  {t['role']}: {t['text'][:300]}" for t in recent]
        return "\n".join(lines)
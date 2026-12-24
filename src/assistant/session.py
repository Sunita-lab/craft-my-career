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
    history: list[dict] = field(default_factory=list)       # {"role": "user"|"assistant", "text": str}
    tool_log: list[dict] = field(default_factory=list)      # one entry per tool decision (routing eval)
    student_id: int | None = None                # needed by the tracker tools (None = tracker not available)
    last_document: dict | None = None            # latest generated resume and cover letter (job_id and texts)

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
        if self.last_document:
            lines.append("Latest generated resume and cover letter: for "
                         f"{self.job_label(self.last_document['job_id'])}. Their text is available to the answer step.")
        else:
            lines.append("Latest generated resume and cover letter: none")
        recent = self.history[-PROMPT_TURNS:]
        if recent:
            lines.append("Recent conversation:")
            lines += [f"  {t['role']}: {t['text'][:300]}" for t in recent]
        return "\n".join(lines)
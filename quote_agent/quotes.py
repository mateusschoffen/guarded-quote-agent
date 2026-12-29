"""The life of a quote: quoted -> shown -> ordered, or closed.

A quote freezes the job (site, work, texts) together with its price. Nothing can be edited afterwards: a different job
is a different quote, with its own card and its own button. At most one quote is open at a time, so a click always
answers exactly one question.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum

from .pricing import Quote


class Status(StrEnum):
    QUOTED = "quoted"  # priced, but the client has not seen the card yet
    SHOWN = "shown"  # the card was delivered: the only state that can be ordered
    ORDERED = "ordered"
    CLOSED = "closed"  # replaced by a newer quote or question, or the client asked for a change


@dataclass(frozen=True)
class QuotedJob:
    id: str
    site_id: int | None
    domain: str | None
    work_type: str
    title: str
    description: str
    quote: Quote
    status: Status = Status.QUOTED
    request_id: int | None = None


@dataclass
class QuoteBook:
    """Every quote of one conversation."""

    jobs: dict[str, QuotedJob] = field(default_factory=dict)
    _issued: int = 0  # never rolled back, so an id is never used twice

    def get(self, quote_id: str) -> QuotedJob | None:
        return self.jobs.get(quote_id)

    @property
    def open(self) -> QuotedJob | None:
        return next((j for j in self.jobs.values() if j.status in (Status.QUOTED, Status.SHOWN)), None)

    def add(self, **job: object) -> QuotedJob:
        self.close_open()
        self._issued += 1
        new = QuotedJob(id=f"Q{self._issued}", **job)  # type: ignore[arg-type]
        self.jobs[new.id] = new
        return new

    def close_open(self) -> QuotedJob | None:
        current = self.open
        if current:
            self._set(current, status=Status.CLOSED)
        return current

    def mark_shown(self) -> None:
        if self.open:
            self._set(self.open, status=Status.SHOWN)

    def mark_ordered(self, job: QuotedJob, request_id: int) -> QuotedJob:
        return self._set(job, status=Status.ORDERED, request_id=request_id)

    def _set(self, job: QuotedJob, **changes: object) -> QuotedJob:
        self.jobs[job.id] = replace(job, **changes)  # type: ignore[arg-type]
        return self.jobs[job.id]

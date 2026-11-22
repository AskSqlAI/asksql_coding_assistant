"""What "leave the workspace" means for the current run.

Pure decisions only: no ORM, no cache, no clock. The view loads the rows and applies the result;
keeping the rules here means they can be tested without a database and reused by any caller
(back button, list navigation, a scheduled reaper) without a second implementation drifting.
"""
from __future__ import annotations

from .sql_coder_contracts import CoderError

EXIT_CANCELLED_ERROR = "Run ended by the user; committed SQL and the waiting point were kept"
EXIT_INTERRUPTED_ERROR = ("Run interrupted: the worker that owned it is gone; committed SQL and "
                          "the waiting point were kept")
RUN_CONTEXT_STALE = "RUN_CONTEXT_STALE"


def plan_exit(run_status, lease_alive):
    """The terminal state to write for this run when the user leaves.

    - running + live worker  → cancelled (the worker is told to stop; it exits on its next write)
    - running + dead lease   → interrupted (same wording the refresh path already uses)
    - anything else          → release the pointer only; a waiting point must survive
    """
    if run_status != "running":
        return {"outcome": "released", "status": None, "error": ""}
    if lease_alive:
        return {"outcome": "cancelled", "status": "cancelled", "error": EXIT_CANCELLED_ERROR}
    return {"outcome": "interrupted", "status": "interrupted", "error": EXIT_INTERRUPTED_ERROR}


def released_by_exit(exc):
    """Whether this failure only means "the run no longer owns the workspace".

    The exit endpoint, or a newer round, clears `active_run_id`; the worker then sees
    RUN_CONTEXT_STALE on its next write. That is an expected way for a run to end, so it is
    reported as cancelled instead of failed (and not logged as a crash).
    """
    return isinstance(exc, CoderError) and getattr(exc, "code", "") == RUN_CONTEXT_STALE

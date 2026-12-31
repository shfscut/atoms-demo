from typing import Literal

from app.builder import Files
from app.models import ErrorInfo, Run, VersionStatus

MAX_REPAIRS = 3
MAX_TEST_REPAIRS = 2  # Fewer, because the app already runs and the test itself may be wrong.


def after_failure(repair_count: int) -> Literal["repair", "fail"]:
    return "repair" if repair_count < MAX_REPAIRS else "fail"


def same_error(a: ErrorInfo, b: ErrorInfo) -> bool:
    return (a.name, a.message) == (b.name, b.message)


def has_changes(before: Files, after: Files) -> bool:
    return before != after


def initial_repair_count(
    status: VersionStatus, producing_run: Run | None, previous_error: ErrorInfo | None, new_error: ErrorInfo
) -> int:
    """How many attempts are already used up when a finished version crashes.

    A version that never ran properly still belongs to the attempts of the run that made it. A version that ran
    starts from zero, unless it crashes with the very error that run was supposed to fix.
    """
    if producing_run is None:
        return 0
    unfinished = status == VersionStatus.unverified
    not_fixed = previous_error is not None and same_error(previous_error, new_error)
    return producing_run.repair_count if unfinished or not_fixed else 0

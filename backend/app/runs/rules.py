from typing import Literal

from app.builder import Files
from app.models import ErrorInfo

MAX_REPAIRS = 3


def after_failure(repair_count: int) -> Literal["repair", "fail"]:
    return "repair" if repair_count < MAX_REPAIRS else "fail"


def same_error(a: ErrorInfo, b: ErrorInfo) -> bool:
    return (a.name, a.message) == (b.name, b.message)


def has_changes(before: Files, after: Files) -> bool:
    return before != after

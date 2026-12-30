import pytest

from app.models import ErrorInfo, Run, RunKind, VersionStatus
from app.runs.rules import after_failure, has_changes, initial_repair_count, same_error


@pytest.mark.parametrize(("count", "expected"), [(0, "repair"), (1, "repair"), (2, "repair"), (3, "fail")])
def test_after_failure(count, expected):
    assert after_failure(count) == expected


def test_same_error_ignores_stack():
    a = ErrorInfo(kind="runtime", name="TypeError", message="x", stack="at A")
    assert same_error(a, a.model_copy(update={"stack": "at B"}))
    assert not same_error(a, a.model_copy(update={"message": "y"}))
    assert not same_error(a, a.model_copy(update={"name": "RangeError"}))


def test_has_changes():
    assert not has_changes({"/src/a": "1"}, {"/src/a": "1"})
    assert has_changes({"/src/a": "1"}, {"/src/a": "2"})
    assert has_changes({"/src/a": "1"}, {})


A = ErrorInfo(kind="runtime", name="TypeError", message="a")
B = ErrorInfo(kind="runtime", name="TypeError", message="b")


@pytest.mark.parametrize(
    ("status", "previous", "new", "expected"),
    [
        (VersionStatus.ok, None, A, 0),
        (VersionStatus.ok, A, A, 2),  # The repair did not really work.
        (VersionStatus.ok, A, B, 0),
        (VersionStatus.unverified, None, A, 2),
        (VersionStatus.unverified, B, A, 2),
    ],
)
def test_initial_repair_count(status, previous, new, expected):
    run = Run(kind=RunKind.repair, repair_count=2)
    assert initial_repair_count(status, run, previous, new) == expected


def test_initial_repair_count_of_a_restored_version():
    assert initial_repair_count(VersionStatus.ok, None, None, A) == 0

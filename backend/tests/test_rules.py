import pytest

from app.models import ErrorInfo
from app.runs.rules import after_failure, has_changes, same_error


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

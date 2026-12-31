from scripts.evaluate_tina import summarize, verdict

PASS, FAIL = {"ok": True, "detail": ""}, {"ok": False, "detail": "没有看到“1”"}


def test_a_test_that_fails_on_the_correct_app_is_a_false_alarm():
    result = verdict(["甲", "乙"], on_correct=[PASS, FAIL])
    assert result == {"count": 2, "false_alarms": ["乙：没有看到“1”"]}


def test_a_bug_is_found_only_by_a_test_that_passes_without_it():
    assert verdict(["甲", "乙"], [PASS, PASS], [PASS, FAIL])["found_by"] == ["乙：没有看到“1”"]
    assert verdict(["甲"], [FAIL], [FAIL]) == {"count": 1, "false_alarms": ["甲：没有看到“1”"], "found_by": []}


def test_summary_counts_unusable_answers_as_missed():
    results = [
        {"key": "a", "correct": {"count": 5, "false_alarms": ["x"]}, "broken": {"count": 5, "false_alarms": [], "found_by": ["y"]}},
        {"key": "b", "correct": {"count": 6, "false_alarms": []}, "broken": {"unusable": True}},
    ]
    assert summarize(results) == {"bugs": 2, "found": 1, "tests": 16, "false_alarms": 1, "unusable": 1}

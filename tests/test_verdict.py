"""verdict.py 的 case 结论聚合测试（T2.5，§4.1）。"""

from __future__ import annotations

import pytest

from pbench.verdict import CaseVerdict, verdict_from_samples, verdicts_from_samples

# 样本结论列表（§4.1）：pass / fail / error 三种
PASS_SAMPLES = ["pass", "pass", "pass", "pass", "pass"]
FAIL_SAMPLES = ["fail", "fail", "fail", "fail", "fail"]


def test_pass_at_min_pass_boundary() -> None:
    samples = ["pass", "fail", "pass", "fail", "pass"]  # c=3

    assert verdict_from_samples(samples, min_pass=4).is_pass is False
    assert verdict_from_samples(samples, min_pass=3).is_pass is True


def test_must_pass_requires_all() -> None:
    samples = ["pass"] * 4 + ["fail"]  # c=4

    assert verdict_from_samples(samples, min_pass=4, must_pass_min_pass=5).is_pass is False
    assert verdict_from_samples(["pass"] * 5, min_pass=4, must_pass_min_pass=5).is_pass is True


@pytest.mark.parametrize("c", [0, 1, 2, 3, 4, 5])
def test_min_pass_boundary_sweep(c: int) -> None:
    """n=5, min_pass=4：c=0..3 → FAIL，c=4,5 → PASS。"""
    samples = ["pass"] * c + ["fail"] * (5 - c)

    expected = c >= 4
    assert verdict_from_samples(samples, min_pass=4).is_pass is expected


def test_error_does_not_count_as_pass() -> None:
    # 3 pass + 2 error：error 不计入 c，c=3 < 4 → FAIL
    samples = ["pass", "pass", "pass", "error", "error"]

    assert verdict_from_samples(samples, min_pass=4).is_pass is False


def test_all_error_is_fail() -> None:
    samples = ["error"] * 5

    assert verdict_from_samples(samples, min_pass=1).is_pass is False


def test_has_error_flag() -> None:
    verdict = verdict_from_samples(["pass", "error"], min_pass=1, has_error=True)

    assert verdict.has_error is True
    assert verdict.c == 1
    assert verdict.n == 2

    clean = verdict_from_samples(["pass", "fail"], min_pass=1, has_error=False)
    assert clean.has_error is False


def test_verdict_dataclass_fields() -> None:
    verdict = CaseVerdict(case_id="gr-0001", is_pass=True, c=5, n=5, has_error=False)

    assert verdict.case_id == "gr-0001"


def test_verdicts_from_samples_groups_by_case() -> None:
    samples: dict[str, list[str]] = {
        "gr-0001": ["pass", "pass", "pass", "pass", "pass"],
        "gr-0002": ["fail", "fail", "fail", "fail", "fail"],
    }

    verdicts = verdicts_from_samples(samples, min_pass=4)

    assert verdicts["gr-0001"].is_pass is True
    assert verdicts["gr-0002"].is_pass is False
    assert verdicts["gr-0001"].c == 5
    assert verdicts["gr-0002"].n == 5


def test_verdicts_from_samples_with_errors() -> None:
    samples = {"gr-0001": ["pass", "pass", "pass", "error", "pass"]}

    verdicts = verdicts_from_samples(samples, min_pass=4)

    assert verdicts["gr-0001"].c == 4
    assert verdicts["gr-0001"].n == 5
    assert verdicts["gr-0001"].has_error is True
    assert verdicts["gr-0001"].is_pass is True


def test_empty_samples() -> None:
    verdicts = verdicts_from_samples({}, min_pass=1)

    assert verdicts == {}


def test_pass_samples_constant() -> None:
    verdict = verdict_from_samples(PASS_SAMPLES, min_pass=1)

    assert verdict.is_pass is True
    assert verdict.c == 5


def test_fail_samples_constant() -> None:
    verdict = verdict_from_samples(FAIL_SAMPLES, min_pass=1)

    assert verdict.is_pass is False
    assert verdict.c == 0

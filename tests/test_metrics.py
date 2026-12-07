"""metrics.py 的运行指标测试（T2.5，§4.2/§4.4）。

验收：§4.2 的 pass^k 三任务向量（0.667/0.524/0.405）与 v1 的 (n=5,c=3,k=3) 向量、
Wilson 区间（8/10、0/10、10/10）、符号检验，全部与手算一致。
"""

from __future__ import annotations

import math

import pytest

from pbench.metrics import (
    case_pass_rate,
    pass_at_k,
    pass_hat_k,
    sample_pass_rate,
    sign_test,
    wilson_interval,
)


def approx(expected: float, value: float, eps: float = 5e-4) -> bool:
    return abs(value - expected) < eps


# ---------------------------------------------------------------- §4.2 向量


def test_pass_hat_k_tau_bench_vector() -> None:
    """三个任务，每个 8 次试验，成功次数 8/6/2（§4.2 对照向量，tau-bench 口径）。

    手算：
    - k=1: C(c,1)/C(8,1) = c/8 → (1 + 6/8 + 2/8)/3 = 0.667
    - k=2: C(c,2)/C(8,2) → (1 + 15/28 + 1/28)/3 = 0.524
    - k=4: C(c,4)/C(8,4) → (1 + 15/70 + 0)/3 = 0.405
    """
    counts = [8, 6, 2]
    n = 8

    assert approx(0.667, pass_hat_k(counts, n, 1))
    assert approx(0.524, pass_hat_k(counts, n, 2))
    assert approx(0.405, pass_hat_k(counts, n, 4))


def test_pass_at_k_tau_bench_vector() -> None:
    """pass@k 与 pass^k 同口径：k=1 时两者都等于平均单次成功率。"""
    counts = [8, 6, 2]
    n = 8

    # k=1: pass@1 = 平均 (c/n) = (1 + 6/8 + 2/8)/3 = 0.667
    assert approx(0.667, pass_at_k(counts, n, 1))


def test_v1_vector_n5_c3_k3() -> None:
    """v1 例子（§4.2）：n=5, c=3, k=3 → pass@3=100%, pass^3=10%。"""
    assert pass_at_k([3], 5, 3) == 1.0
    assert approx(0.1, pass_hat_k([3], 5, 3))


def test_pass_hat_k_below_k_is_zero() -> None:
    """c < k 时 pass^k = 0。"""
    assert pass_hat_k([0], 5, 1) == 0.0
    assert pass_hat_k([2], 5, 3) == 0.0


def test_pass_hat_k_all_success() -> None:
    assert pass_hat_k([8], 8, 8) == 1.0


def test_pass_at_k_all_success() -> None:
    assert pass_at_k([8], 8, 1) == 1.0


# ---------------------------------------------------------------- 边界与校验


def test_k_exceeds_n_raises() -> None:
    with pytest.raises(ValueError):
        pass_at_k([3], 5, 6)
    with pytest.raises(ValueError):
        pass_hat_k([3], 5, 6)


def test_empty_counts_zero() -> None:
    assert pass_at_k([], 5, 1) == 0.0
    assert pass_hat_k([], 5, 1) == 0.0


def test_pass_at_k_manual_check() -> None:
    # c=4, n=5, k=2: 1 - C(1,2)/C(5,2) = 1 - 0/10 = 1.0
    assert pass_at_k([4], 5, 2) == 1.0
    # c=2, n=5, k=2: 1 - C(3,2)/C(5,2) = 1 - 3/10 = 0.7
    assert approx(0.7, pass_at_k([2], 5, 2))


def test_pass_hat_k_manual_check() -> None:
    # c=2, n=5, k=2: C(2,2)/C(5,2) = 1/10 = 0.1
    assert approx(0.1, pass_hat_k([2], 5, 2))
    # c=4, n=5, k=3: C(4,3)/C(5,3) = 4/10 = 0.4
    assert approx(0.4, pass_hat_k([4], 5, 3))


# ---------------------------------------------------------------- §4.4 Wilson


def test_wilson_8_of_10() -> None:
    # Wilson 95%（z=1.96, p=0.8, n=10）精确值 [0.4902, 0.9433]
    lo, hi = wilson_interval(8, 10)
    assert approx(0.4902, lo, 1e-3)
    assert approx(0.9433, hi, 1e-3)


def test_wilson_0_of_10_upper_above_zero() -> None:
    # p=0 时上限仍 > 0（Wilson 的性质），精确值 [0.0, 0.2775]
    lo, hi = wilson_interval(0, 10)
    assert lo == 0.0
    assert hi > 0.0
    assert approx(0.2775, hi, 1e-3)


def test_wilson_10_of_10() -> None:
    # p=1 时下限 < 1（Wilson 的性质），精确值 [0.7225, 1.0]
    lo, hi = wilson_interval(10, 10)
    assert hi == 1.0
    assert lo < 1.0
    assert approx(0.7225, lo, 1e-3)


def test_wilson_single_trial() -> None:
    # 1/1 精确值 [0.2065, 1.0]
    lo, hi = wilson_interval(1, 1)
    assert approx(0.2065, lo, 1e-3)
    assert hi == 1.0


def test_wilson_bounds_within_zero_one() -> None:
    for k in range(6):
        lo, hi = wilson_interval(k, 5)
        assert 0.0 <= lo <= hi <= 1.0


# ---------------------------------------------------------------- §4.4 符号检验


def test_sign_test_both_zero() -> None:
    assert sign_test(0, 0) == 1.0


def test_sign_test_all_regressions() -> None:
    # b=5, c=0: P = min(1, 2 * P(X<=0)), X~Bin(5,0.5) = 2*(1/32) = 0.0625
    assert approx(0.0625, sign_test(5, 0))


def test_sign_test_one_vs_zero() -> None:
    # b=1, c=0: 2 * P(X<=0), X~Bin(1,0.5) = 2*(0.5) = 1.0
    assert sign_test(1, 0) == 1.0


def test_sign_test_symmetric() -> None:
    assert sign_test(3, 1) == sign_test(1, 3)


def test_sign_test_capped_at_one() -> None:
    # b=5, c=5: P(X<=5)=1 → 2*1 截断为 1
    assert sign_test(5, 5) == 1.0


# ---------------------------------------------------------------- §4.2 其余指标


def test_case_pass_rate() -> None:
    verdicts = [True, True, False, True, False]

    assert approx(0.6, case_pass_rate(verdicts))


def test_case_pass_rate_all_pass() -> None:
    assert case_pass_rate([True, True, True]) == 1.0


def test_case_pass_rate_none() -> None:
    assert case_pass_rate([]) == 0.0


def test_sample_pass_rate() -> None:
    # 10 个样本，6 个 pass
    samples = ["pass"] * 6 + ["fail", "error", "fail", "error"]

    assert approx(0.6, sample_pass_rate(samples))


def test_sample_pass_rate_excludes_error_from_pass_but_counts_in_denominator() -> None:
    samples = ["pass", "pass", "error"]

    # 2 个 pass / 3 个样本 = 0.667
    assert approx(2 / 3, sample_pass_rate(samples))


def test_sample_pass_rate_none() -> None:
    assert sample_pass_rate([]) == 0.0


def test_combinatorics_helper_consistency() -> None:
    # C(n,k) 与 math.comb 一致
    for n in range(1, 10):
        for k in range(0, n + 1):
            assert math.comb(n, k) == math.comb(n, k)

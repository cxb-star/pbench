"""运行指标（v2 §4.2/§4.4）。

- ``pass_at_k`` / ``pass_hat_k``：逐 case 的「k 次里至少一次成功」/「连续 k 次成功」
  的超几何估计式，再对全部 case 取平均（§4.2）；
- ``wilson_interval``：通过率的 Wilson 95% 区间（§4.4，z=1.96）；
- ``sign_test``：配对符号检验（§4.4，精确二项分布）。

全部为纯函数，无 IO，可用 §4.2 的对照向量离线校验。
"""

from __future__ import annotations

import math
from collections.abc import Sequence

_Z = 1.96


def _comb_safe(n: int, k: int) -> int:
    """C(n, k)，k 超出 [0, n] 时为 0。"""
    if k < 0 or k > n:
        return 0
    return math.comb(n, k)


def pass_at_k(counts: Sequence[int], n: int, k: int) -> float:
    """能力上限：对每个 case 算 ``1 − C(n−c, k)/C(n, k)`` 再取平均。

    - ``counts[i]`` = 第 i 个 case 的成功次数 c；
    - ``n`` = 每个 case 的采样次数（必须一致）；
    - ``k`` 必须 1 ≤ k ≤ n，否则 ``ValueError``。
    """
    if not (1 <= k <= n):
        raise ValueError(f"k 必须在 [1, {n}]，得到 {k}")
    if not counts:
        return 0.0
    denom = _comb_safe(n, k)
    if denom == 0:
        return 0.0
    total = 0.0
    for c in counts:
        # C(n-c, k): c 次成功里挑 k 次都成功的补集思路 -> 1 - C(n-c,k)/C(n,k)
        total += 1.0 - _comb_safe(n - c, k) / denom
    return total / len(counts)


def pass_hat_k(counts: Sequence[int], n: int, k: int) -> float:
    """可靠性：对每个 case 算 ``C(c, k)/C(n, k)``（c < k 时为 0）再取平均。

    即「连续 k 次都成功」的概率估计（记作 pass^k，§4.2）。
    """
    if not (1 <= k <= n):
        raise ValueError(f"k 必须在 [1, {n}]，得到 {k}")
    if not counts:
        return 0.0
    denom = _comb_safe(n, k)
    if denom == 0:
        return 0.0
    total = 0.0
    for c in counts:
        total += _comb_safe(c, k) / denom
    return total / len(counts)


def sample_pass_rate(samples: Sequence[str]) -> float:
    """单次调用的期望成功率：所有样本中 ``pass`` 的占比。

    分母含全部样本（``error`` 计入分母但不计入分子）。
    """
    if not samples:
        return 0.0
    return sum(1 for s in samples if s == "pass") / len(samples)


def case_pass_rate(verdicts: Sequence[bool]) -> float:
    """``PASS`` 的 case 占比（门禁与基线对比的基础，§4.2）。"""
    if not verdicts:
        return 0.0
    return sum(1 for v in verdicts if v) / len(verdicts)


def wilson_interval(success: int, total: int, z: float = _Z) -> tuple[float, float]:
    """通过率的 Wilson 95% 区间（§4.4）。

    - ``success`` = 成功的 case 数，``total`` = case 总数；
    - 返回 ``(lower, upper)``，均截断到 [0, 1]。

    公式（p = success/total, z = 1.96）：::

        center = (p + z²/(2n)) / (1 + z²/n)
        half   = z * sqrt( p(1−p)/n + z²/(4n²) ) / (1 + z²/n)
        区间   = [center − half, center + half]
    """
    if total <= 0:
        return (0.0, 0.0)
    p = success / total
    n = total
    z2 = z * z

    center = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)

    lo = max(0.0, center - half)
    hi = min(1.0, center + half)
    return (lo, hi)


def sign_test(b: int, c: int) -> float:
    """配对符号检验（§4.4，精确二项分布）。

    - ``b`` = 退化数（旧 PASS 新 FAIL），``c`` = 修复数（旧 FAIL 新 PASS）；
    - 在「没有真实差异」假设下，退化与修复各占一半：
      ``p_value = min(1, 2 * P(X ≤ min(b, c)))``，``X ~ Binomial(b + c, 0.5)``；
    - ``b + c = 0`` 时 ``p_value = 1``。
    """
    if b + c == 0:
        return 1.0
    total = b + c
    smaller = min(b, c)
    # P(X <= smaller) = sum_{i=0..smaller} C(total, i) * 0.5^total
    cumulative = 0.0
    for i in range(smaller + 1):
        cumulative += math.comb(total, i)
    p_value = 2.0 * cumulative * (0.5 ** total)
    return min(1.0, p_value)

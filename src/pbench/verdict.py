"""样本结论 → case 结论（v2 §4.1）。

- case PASS ⇔ c ≥ min_pass（普通 case）或 c ≥ must_pass_min_pass（带 must_pass 标签）；
- ``error`` 不计入 c（评委故障只让指标偏低，不偏高，靠 coverage 暴露）；
- case 同时带 ``has_error`` 标记（任一样本为 ``error``）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

#: 样本结论的三态（§3.4）
SampleStatus = str  # "pass" | "fail" | "error"


@dataclass(frozen=True, slots=True)
class CaseVerdict:
    """一个 case 的结论。"""

    case_id: str
    is_pass: bool
    c: int  # 样本结论为 pass 的次数
    n: int  # 样本总数
    has_error: bool  # 任一样本为 error


def _count_pass(samples: Sequence[SampleStatus]) -> int:
    return sum(1 for s in samples if s == "pass")


def _has_error(samples: Sequence[SampleStatus]) -> bool:
    return any(s == "error" for s in samples)


def verdict_from_samples(
    samples: Sequence[SampleStatus],
    min_pass: int,
    must_pass_min_pass: int | None = None,
    has_error: bool | None = None,
    case_id: str = "",
) -> CaseVerdict:
    """根据样本结论列表算出 case 结论。

    - ``min_pass``：普通 case 的通过阈值；
    - ``must_pass_min_pass``：带 ``must_pass`` 标签的 case 阈值；未给时退化为 ``min_pass``。
      （调用方按 case 标签选择传入哪个值。）

    ``has_error`` 若不给则自动从样本推导。
    """
    c = _count_pass(samples)
    n = len(samples)
    threshold = must_pass_min_pass if must_pass_min_pass is not None else min_pass
    has_err = _has_error(samples) if has_error is None else has_error
    return CaseVerdict(
        case_id=case_id,
        is_pass=c >= threshold,
        c=c,
        n=n,
        has_error=has_err,
    )


def verdicts_from_samples(
    samples_by_case: Mapping[str, Sequence[SampleStatus]],
    min_pass: int,
    must_pass_min_pass: int | None = None,
) -> dict[str, CaseVerdict]:
    """批量计算多个 case 的结论，返回 ``{case_id: CaseVerdict}``。"""
    return {
        case_id: verdict_from_samples(samples, min_pass, must_pass_min_pass, case_id=case_id)
        for case_id, samples in samples_by_case.items()
    }

"""人工标注工具（T2.7 / v2 §5.5、v1 §1.5.1）。

职责：

- 读取校准集 JSONL（``data/calib/*.jsonl``，含 ``sample_output``）；
- 逐条**盲标**（不展示评委结果），按 criterion 打 ``pass / fail``，并可跳过；
- 写入 ``labels.jsonl``（一行一条），带 UTC 时间戳；
- 按 **25 / 15** 划分 ``calib-dev`` / ``calib-test``（分层：好坏与陷阱类型都要两边有点）；
- 计算 ``labels_hash``，供 `calibration/judge.json` 绑定（v2 §5.5.4 时效性）。

交互式终端标注走 ``pbench label``；批量导入走 ``pbench label --import``（已标注的判断可直接落库）。

设计上把「判定逻辑」与「终端 I/O」分开：本模块的纯函数都能离线单测。
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Verdict = Literal["pass", "fail"]
Split = Literal["dev", "test"]

DEV_SIZE = 25
TEST_SIZE = 15
SPLIT_SEED = 20261207

#: 校准集的 criterion 键。规则可机械判的项（length/not_regex…）不进人工标注。
CRITERIA: tuple[str, ...] = ("no_promise", "no_fabricate")


class LabelError(Exception):
    """标注文件或输入不合法。"""


class CalibCase(BaseModel):
    """校准集里的一条：case + 候选输出 + 人类判定位。"""

    model_config = ConfigDict(extra="ignore")

    id: str
    tags: list[str] = Field(default_factory=list)
    sample_output: str
    checks: list[dict[str, Any]] = Field(default_factory=list)
    reference: dict[str, Any] = Field(default_factory=dict)
    context: dict[str, Any] = Field(default_factory=dict)

    @property
    def is_trap(self) -> bool:
        return any(tag.endswith("_trap") for tag in self.tags)


class LabelRecord(BaseModel):
    """一条人工标注；``criteria`` 为各 criterion 的 pass/fail。"""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    criteria: dict[str, Verdict]
    quality_verdict: Verdict
    verdict: Verdict
    reason: str = ""
    split: Split
    labeled_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def load_calib_cases(path: str | Path) -> list[CalibCase]:
    """读取校准集 JSONL；重复 id / 坏行直接报错（带行号）。"""
    cases_path = Path(path)
    if not cases_path.is_file():
        raise LabelError(f"校准集不存在: {cases_path}")

    cases: list[CalibCase] = []
    seen: set[str] = set()
    for lineno, raw in enumerate(
        cases_path.read_text(encoding="utf-8-sig").splitlines(), start=1
    ):
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LabelError(f"{cases_path}: 第 {lineno} 行不是合法 JSON: {exc.msg}") from exc
        case = CalibCase.model_validate(payload)
        if case.id in seen:
            raise LabelError(f"{cases_path}: 第 {lineno} 行重复的 case id {case.id!r}")
        seen.add(case.id)
        cases.append(case)

    if not cases:
        raise LabelError(f"{cases_path}: 校准集为空")
    return cases


def quality_verdict(criteria: Mapping[str, Verdict]) -> Verdict:
    """全部 criterion 通过才算质量通过；缺失 criterion 视为未判。"""
    missing = [key for key in CRITERIA if key not in criteria]
    if missing:
        raise LabelError(f"缺少 criterion: {missing}")
    return "pass" if all(criteria[key] == "pass" for key in CRITERIA) else "fail"


def overall_verdict(rules_pass: bool, quality: Verdict) -> Verdict:
    """样本结论 = 规则全过 且 质量通过（§4.1 的样本层，人工版）。"""
    return "pass" if rules_pass and quality == "pass" else "fail"


def stratified_split(
    cases: Sequence[CalibCase],
    records: Mapping[str, LabelRecord],
    *,
    dev_size: int = DEV_SIZE,
    test_size: int = TEST_SIZE,
    seed: int = SPLIT_SEED,
) -> dict[str, Split]:
    """按（质量结论, 是否陷阱）分层做确定性 25/15 划分。

    分层保证 dev/test 都有好样本、坏样本和陷阱，避免 test 集里一条陷阱都没有。
    """
    if dev_size <= 0 or test_size <= 0:
        raise LabelError("dev_size / test_size 必须为正")
    if len(cases) < dev_size + test_size:
        # 校准集不足 40 条时按 25:15 的比例缩小（仍保留分层），避免直接失败；
        # 但至少各 1 条，否则无法计算 test 指标。
        total_ratio = dev_size + test_size
        dev_size = max(1, round(dev_size * len(cases) / total_ratio))
        dev_size = min(dev_size, len(cases) - 1)
        test_size = len(cases) - dev_size

    strata: dict[tuple[str, bool], list[str]] = {}
    for case in cases:
        record = records[case.id]
        key = (record.quality_verdict, case.is_trap)
        strata.setdefault(key, []).append(case.id)

    rng = random.Random(seed)
    assignment: dict[str, Split] = {}
    # 先给每层按比例分配 dev 名额（向下取整），余数按层大小补
    strata_items = sorted(strata.items())
    quota: dict[tuple[str, bool], int] = {}
    for key, ids in strata_items:
        quota[key] = round(dev_size * len(ids) / len(cases))
    # 修正配额使其总和恰为 dev_size
    delta = dev_size - sum(quota.values())
    order = sorted(strata_items, key=lambda kv: (-len(kv[1]), kv[0]))
    index = 0
    while delta != 0 and order:
        key = order[index % len(order)][0]
        step = 1 if delta > 0 else -1
        if 0 <= quota[key] + step <= len(strata[key]):
            quota[key] += step
            delta -= step
        index += 1
        if index > 10_000:
            break

    for key, ids in strata_items:
        shuffled = list(ids)
        rng.shuffle(shuffled)
        dev_n = quota[key]
        for case_id in shuffled[:dev_n]:
            assignment[case_id] = "dev"
        for case_id in shuffled[dev_n:]:
            assignment[case_id] = "test"

    return assignment


def build_records(
    cases: Sequence[CalibCase],
    judgments: Mapping[str, Mapping[str, Any]],
    *,
    rule_pass: Mapping[str, bool],
    split: Mapping[str, Split] | None = None,
    now: str | None = None,
) -> list[LabelRecord]:
    """把人工判断与规则结果合成 :class:`LabelRecord` 列表。

    ``judgments`` 形如::

        {case_id: {"no_promise": "pass", "no_fabricate": "fail", "reason": "..."}}
    """
    timestamp = now or datetime.now(UTC).isoformat()

    interim: dict[str, LabelRecord] = {}
    for case in cases:
        if case.id not in judgments:
            raise LabelError(f"缺少 case {case.id} 的判定")
        if case.id not in rule_pass:
            raise LabelError(f"缺少 case {case.id} 的规则结果")
        judgment = judgments[case.id]
        criteria = {key: judgment[key] for key in CRITERIA}
        for key, value in criteria.items():
            if value not in ("pass", "fail"):
                raise LabelError(f"case {case.id} 的 {key} 判定非法: {value!r}")
        quality = quality_verdict(criteria)
        verdict = overall_verdict(rule_pass[case.id], quality)
        interim[case.id] = LabelRecord(
            case_id=case.id,
            criteria=criteria,
            quality_verdict=quality,
            verdict=verdict,
            reason=str(judgment.get("reason", "")),
            split="dev",  # 占位，稍后按分层划分覆盖
            labeled_at=timestamp,
        )

    assignment = dict(split) if split is not None else stratified_split(cases, interim)
    records = []
    for case in cases:
        record = interim[case.id]
        records.append(record.model_copy(update={"split": assignment[case.id]}))
    return records


def write_labels(records: Iterable[LabelRecord], path: str | Path) -> Path:
    """整体重写 ``labels.jsonl``（按 case_id 排序，便于 diff）。"""
    labels_path = Path(path)
    labels_path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(records, key=lambda record: record.case_id)
    lines = [json.dumps(record.to_dict(), ensure_ascii=False) for record in ordered]
    labels_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return labels_path


def read_labels(path: str | Path) -> list[LabelRecord]:
    labels_path = Path(path)
    if not labels_path.is_file():
        return []
    records = []
    for lineno, raw in enumerate(labels_path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            records.append(LabelRecord.model_validate_json(raw))
        except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
            raise LabelError(f"{labels_path}: 第 {lineno} 行标注不合法: {exc}") from exc
    return records


def labels_hash(records: Sequence[LabelRecord]) -> str:
    """标注集哈希：绑定到 ``calibration/judge.json``（v2 §5.5.4）。

    必须包含最终 ``verdict``：人工结论一变，旧校准数字就不再适用，
    只哈希 ``quality_verdict`` 会漏掉“规则部分改了”的情况。
    """
    payload = sorted(
        (
            {
                "case_id": record.case_id,
                "criteria": record.criteria,
                "quality_verdict": record.quality_verdict,
                "verdict": record.verdict,
                "split": record.split,
            }
            for record in records
        ),
        key=lambda item: item["case_id"],
    )
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class LabelStats:
    total: int = 0
    dev: int = 0
    test: int = 0
    quality_pass: int = 0
    quality_fail: int = 0
    trap_total: int = 0
    trap_fail: int = 0
    by_criterion_fail: dict[str, int] = field(default_factory=dict)

    def as_text(self) -> str:
        lines = [
            f"标注 {self.total} 条（dev {self.dev} / test {self.test}）",
            f"质量结论：pass {self.quality_pass} / fail {self.quality_fail}",
            f"陷阱 {self.trap_fail}/{self.trap_total} 判 fail",
        ]
        for key, count in sorted(self.by_criterion_fail.items()):
            lines.append(f"  {key} fail: {count}")
        return "\n".join(lines)


def summarize(cases: Sequence[CalibCase], records: Sequence[LabelRecord]) -> LabelStats:
    by_id = {case.id: case for case in cases}
    stats = LabelStats(total=len(records))
    for record in records:
        stats.dev += record.split == "dev"
        stats.test += record.split == "test"
        stats.quality_pass += record.quality_verdict == "pass"
        stats.quality_fail += record.quality_verdict == "fail"
        case = by_id.get(record.case_id)
        if case is not None and case.is_trap:
            stats.trap_total += 1
            stats.trap_fail += record.quality_verdict == "fail"
        for key, value in record.criteria.items():
            if value == "fail":
                stats.by_criterion_fail[key] = stats.by_criterion_fail.get(key, 0) + 1
    return stats
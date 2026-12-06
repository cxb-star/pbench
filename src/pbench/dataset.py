"""JSONL 数据集加载、校验与哈希（v2 §3.1、§4.3、§6）。

- 逐行解析；坏数据**一次列全**，每条都带物理行号与原因（T2.1 验收）；
- ``id`` 全局唯一；
- 检查类型必须已注册（v2 §2 启动校验）；
- ``dataset_hash`` 供基线兼容性检查使用（v2 §6.2）：按 ``id`` 排序后对
  校验后的规范内容取 SHA-256，因此文件行序变化不影响哈希，任何 case 内容变化都会改变它。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pbench.schema import KNOWN_BASE_TYPES, Case


@dataclass(frozen=True, slots=True)
class DatasetIssue:
    """一处数据错误；``line`` 为 1 起的物理行号（文件级错误为 None）。"""

    line: int | None
    message: str


class DatasetError(Exception):
    """数据集里有坏数据。``issues`` 按行号顺序列出全部问题。"""

    def __init__(self, path: Path, issues: Sequence[DatasetIssue]) -> None:
        self.path = path
        self.issues = tuple(issues)
        super().__init__(str(self))

    def __str__(self) -> str:
        lines = [f"{self.path}: {len(self.issues)} 处数据错误"]
        for issue in self.issues:
            if issue.line is None:
                lines.append(f"  - {issue.message}")
            else:
                lines.append(f"  第 {issue.line} 行: {issue.message}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Dataset:
    """加载完成的数据集；``cases`` 保持文件中的顺序。"""

    path: Path
    cases: tuple[Case, ...]
    sha256: str

    def __len__(self) -> int:
        return len(self.cases)

    def __iter__(self) -> Iterator[Case]:
        return iter(self.cases)

    def by_id(self) -> dict[str, Case]:
        return {case.id: case for case in self.cases}


def compute_dataset_hash(cases: Sequence[Case]) -> str:
    """对校验后的 case 内容取稳定哈希（与文件行序无关）。"""
    payload = [
        case.model_dump(mode="json")
        for case in sorted(cases, key=lambda case: case.id)
    ]
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_dataset(
    path: str | Path, *, known_types: Collection[str] | None = None
) -> Dataset:
    """加载并校验 JSONL 数据集；有任何一个问题就抛 :class:`DatasetError`。"""
    dataset_path = Path(path)
    if not dataset_path.is_file():
        raise DatasetError(dataset_path, [DatasetIssue(None, "数据集文件不存在")])

    registered = frozenset(known_types) if known_types is not None else KNOWN_BASE_TYPES
    registered_text = ", ".join(sorted(registered))

    issues: list[DatasetIssue] = []
    cases: list[Case] = []
    first_line_by_id: dict[str, int] = {}

    # utf-8-sig：容忍 Windows 编辑器写入的 BOM
    text = dataset_path.read_text(encoding="utf-8-sig")
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            issues.append(
                DatasetIssue(lineno, f"不是合法的 JSON: {exc.msg}（第 {exc.colno} 列）")
            )
            continue

        if not isinstance(payload, dict):
            issues.append(
                DatasetIssue(lineno, f"必须是 JSON 对象，实际是 {type(payload).__name__}")
            )
            continue

        try:
            case = Case.model_validate(payload)
        except ValidationError as exc:
            for error in exc.errors():
                issues.append(DatasetIssue(lineno, _format_validation_error(error)))
            continue

        unknown_types = sorted(
            {check.type for check in case.iter_checks() if check.base_type not in registered}
        )
        if unknown_types:
            for check_type in unknown_types:
                issues.append(
                    DatasetIssue(
                        lineno,
                        f"检查类型 {check_type!r} 未注册（已注册: {registered_text}）",
                    )
                )
            continue

        if case.id in first_line_by_id:
            issues.append(
                DatasetIssue(
                    lineno,
                    f"重复的 case id {case.id!r}（首次出现在第 {first_line_by_id[case.id]} 行）",
                )
            )
            continue

        first_line_by_id[case.id] = lineno
        cases.append(case)

    if not cases and not issues:
        issues.append(DatasetIssue(None, "数据集为空：没有任何 case"))

    if issues:
        raise DatasetError(dataset_path, issues)

    return Dataset(
        path=dataset_path,
        cases=tuple(cases),
        sha256=compute_dataset_hash(cases),
    )


def _format_loc(loc: Sequence[Any]) -> str:
    parts: list[str] = []
    for item in loc:
        if isinstance(item, int):
            if parts:
                parts[-1] += f"[{item}]"
            else:
                parts.append(f"[{item}]")
        else:
            parts.append(str(item))
    return ".".join(parts)


def _format_validation_error(error: dict[str, Any]) -> str:
    message = error.get("msg", "校验失败")
    field = _format_loc(error.get("loc", ()))
    return f"{field}: {message}" if field else message

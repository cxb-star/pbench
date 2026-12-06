"""dataset.py 的加载校验与哈希测试（T2.1）。

依据：项目2-pbench设计-v2.md §3.1、§4.3、§6。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pbench.dataset import Dataset, DatasetError, compute_dataset_hash, load_dataset

CASE_A = {
    "id": "gr-0001",
    "input": {"jd_title": "后端工程师"},
    "tags": ["backend"],
    "checks": [{"type": "contains", "value": "Python"}],
}

CASE_B = {
    "id": "gr-0002",
    "input": {"jd_title": "前端工程师"},
    "tags": ["frontend"],
    "checks": [{"type": "length", "min": 10, "max": 80}],
}


def write_jsonl(path: Path, rows) -> Path:
    """rows 里的 dict 序列化为 JSON；str 原样写入（用于构造坏行）。"""
    lines = [row if isinstance(row, str) else json.dumps(row, ensure_ascii=False) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_load_valid_dataset(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, CASE_B])

    ds = load_dataset(path)

    assert isinstance(ds, Dataset)
    assert len(ds) == 2
    assert ds.path == path
    assert [c.id for c in ds] == ["gr-0001", "gr-0002"]
    assert ds.by_id()["gr-0002"].input["jd_title"] == "前端工程师"
    assert len(ds.sha256) == 64
    int(ds.sha256, 16)  # 合法十六进制


def test_bad_json_reports_line_number(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, "{not json", CASE_B])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    issues = ei.value.issues
    assert len(issues) == 1
    assert issues[0].line == 2
    assert "不是合法的 JSON" in issues[0].message


def test_non_object_line_rejected(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, "[1, 2, 3]"])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    assert ei.value.issues[0].line == 2
    assert "JSON 对象" in ei.value.issues[0].message


def test_invalid_case_reports_line_and_reason(tmp_path: Path) -> None:
    bad = copy.deepcopy(CASE_A)
    bad["id"] = "bad-id"
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, bad])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    issue = ei.value.issues[0]
    assert issue.line == 2
    assert "case id" in issue.message


def test_duplicate_id_reports_both_lines(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, CASE_B, CASE_A])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    issue = ei.value.issues[0]
    assert issue.line == 3
    assert "重复" in issue.message
    assert "第 1 行" in issue.message


def test_collects_all_errors_at_once(tmp_path: Path) -> None:
    bad = copy.deepcopy(CASE_B)
    bad["tags"] = []
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, "{bad", bad])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    assert [i.line for i in ei.value.issues] == [2, 3]


def test_blank_lines_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "data.jsonl"
    path.write_text(
        "\n" + json.dumps(CASE_A) + "\n\n   \n" + json.dumps(CASE_B) + "\n",
        encoding="utf-8",
    )

    assert len(load_dataset(path)) == 2


def test_empty_dataset_rejected(tmp_path: Path) -> None:
    path = tmp_path / "data.jsonl"
    path.write_text("\n\n", encoding="utf-8")

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    assert "为空" in ei.value.issues[0].message
    assert ei.value.issues[0].line is None


def test_missing_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(DatasetError) as ei:
        load_dataset(tmp_path / "nope.jsonl")

    assert "不存在" in str(ei.value)


def test_unregistered_check_type_rejected(tmp_path: Path) -> None:
    case = copy.deepcopy(CASE_A)
    case["checks"] = [{"type": "made_up"}]
    path = write_jsonl(tmp_path / "data.jsonl", [case])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    issue = ei.value.issues[0]
    assert issue.line == 1
    assert "未注册" in issue.message
    assert "made_up" in issue.message


def test_unregistered_type_inside_assert_set_rejected(tmp_path: Path) -> None:
    case = copy.deepcopy(CASE_A)
    case["checks"] = [
        {
            "type": "assert_set",
            "threshold": 0.5,
            "checks": [{"type": "made_up"}],
        }
    ]
    path = write_jsonl(tmp_path / "data.jsonl", [case])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    assert "未注册" in ei.value.issues[0].message


def test_known_types_can_be_extended(tmp_path: Path) -> None:
    case = copy.deepcopy(CASE_A)
    case["checks"] = [{"type": "made_up"}]
    path = write_jsonl(tmp_path / "data.jsonl", [case])

    ds = load_dataset(path, known_types={"made_up"})

    assert len(ds) == 1


def test_error_message_contains_line_and_reason(tmp_path: Path) -> None:
    path = write_jsonl(tmp_path / "data.jsonl", [CASE_A, "{bad"])

    with pytest.raises(DatasetError) as ei:
        load_dataset(path)

    text = str(ei.value)
    assert "第 2 行" in text
    assert "不是合法的 JSON" in text


# ---------------------------------------------------------------- 数据集哈希


def test_hash_is_stable_across_file_order(tmp_path: Path) -> None:
    p1 = write_jsonl(tmp_path / "a.jsonl", [CASE_A, CASE_B])
    p2 = write_jsonl(tmp_path / "b.jsonl", [CASE_B, CASE_A])

    assert load_dataset(p1).sha256 == load_dataset(p2).sha256


def test_hash_changes_when_case_changes(tmp_path: Path) -> None:
    p1 = write_jsonl(tmp_path / "a.jsonl", [CASE_A])
    changed = copy.deepcopy(CASE_A)
    changed["checks"][0]["value"] = "Go"
    p2 = write_jsonl(tmp_path / "b.jsonl", [changed])

    assert load_dataset(p1).sha256 != load_dataset(p2).sha256


def test_compute_dataset_hash_deterministic() -> None:
    from pbench.schema import Case

    cases = [Case.model_validate(CASE_A), Case.model_validate(CASE_B)]

    assert compute_dataset_hash(cases) == compute_dataset_hash(reversed(cases))
    assert compute_dataset_hash(cases) == compute_dataset_hash(cases)

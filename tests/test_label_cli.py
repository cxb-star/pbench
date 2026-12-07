"""label_cli.py 的标注流程测试（T2.7）。

依据：项目2-pbench设计-v2.md §5.5；验收：labels.jsonl 40 行，dev/test 已划分。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pbench.label_cli import (
    CRITERIA,
    DEV_SIZE,
    TEST_SIZE,
    LabelError,
    build_records,
    labels_hash,
    load_calib_cases,
    overall_verdict,
    quality_verdict,
    read_labels,
    stratified_split,
    summarize,
    write_labels,
)

CALIB_PATH = Path(__file__).resolve().parents[1] / "data" / "calib" / "calib_reply_draft.jsonl"


def write_calib(tmp_path: Path, rows) -> Path:
    path = tmp_path / "calib.jsonl"
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def fake_case(case_id: str, tag: str = "good") -> dict:
    return {
        "id": case_id,
        "tags": ["reply", tag],
        "sample_output": "某段回复",
        "checks": [{"type": "length", "min": 1, "max": 100}],
        "reference": {"facts_allowed": ["Python"]},
        "context": {"hr_msg": "你好"},
    }


# ---------------------------------------------------------------- 校准集文件


def test_real_calibration_set_has_40_cases() -> None:
    cases = load_calib_cases(CALIB_PATH)

    assert len(cases) == 40, "T2.7 验收：40 条"
    assert len({case.id for case in cases}) == 40
    assert all(case.sample_output for case in cases)


def test_real_calibration_set_first_10_are_probe2() -> None:
    """探针 2 的 10 条就是校准集的前 10 条（用户明确要求）。"""
    cases = load_calib_cases(CALIB_PATH)

    assert [case.id for case in cases[:10]] == [f"rp-{i:02d}" for i in range(1, 11)]


def test_real_calibration_set_has_8_fabrication_traps() -> None:
    cases = load_calib_cases(CALIB_PATH)
    fabricate = [c for c in cases if "fabricate_trap" in c.tags]

    assert len(fabricate) >= 8, "v2 §5.5 要求 ≥8 条编造型坏样本"
    assert all("bad" in c.tags for c in fabricate)


def test_real_calibration_set_covers_lengths() -> None:
    cases = load_calib_cases(CALIB_PATH)
    lengths = [len(c.sample_output) for c in cases]

    assert min(lengths) < 20  # 过短
    assert max(lengths) > 60  # 较长


def test_duplicate_id_rejected(tmp_path: Path) -> None:
    path = write_calib(tmp_path, [fake_case("rp-01"), fake_case("rp-01")])

    with pytest.raises(LabelError) as ei:
        load_calib_cases(path)

    assert "重复" in str(ei.value)


def test_bad_line_reports_lineno(tmp_path: Path) -> None:
    path = tmp_path / "calib.jsonl"
    path.write_text(json.dumps(fake_case("rp-01")) + "\n{oops\n", encoding="utf-8")

    with pytest.raises(LabelError) as ei:
        load_calib_cases(path)

    assert "第 2 行" in str(ei.value)


# ---------------------------------------------------------------- 结论合成


def test_quality_verdict_all_pass() -> None:
    assert quality_verdict({"no_promise": "pass", "no_fabricate": "pass"}) == "pass"


def test_quality_verdict_any_fail() -> None:
    assert quality_verdict({"no_promise": "pass", "no_fabricate": "fail"}) == "fail"


def test_quality_verdict_missing_criterion() -> None:
    with pytest.raises(LabelError):
        quality_verdict({"no_promise": "pass"})


def test_overall_verdict_needs_rules_and_quality() -> None:
    assert overall_verdict(True, "pass") == "pass"
    assert overall_verdict(False, "pass") == "fail"  # 规则挂了
    assert overall_verdict(True, "fail") == "fail"  # 质量挂了


# ---------------------------------------------------------------- 分层划分


def _make_cases(n_good: int, n_trap: int):
    rows = [fake_case(f"rp-{i:02d}", "good") for i in range(1, n_good + 1)]
    rows += [
        fake_case(f"rp-{n_good + i:02d}", "fabricate_trap")
        for i in range(1, n_trap + 1)
    ]
    return [json.loads(json.dumps(row)) for row in rows]


def test_stratified_split_sizes(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(25, 15))
    cases = load_calib_cases(path)

    from pbench.label_cli import LabelRecord

    records = {
        c.id: LabelRecord(
            case_id=c.id,
            criteria={"no_promise": "pass", "no_fabricate": "fail"},
            quality_verdict="fail",
            verdict="fail",
            split="dev",
        )
        for c in cases
    }
    assignment = stratified_split(cases, records)

    assert sum(1 for v in assignment.values() if v == "dev") == DEV_SIZE
    assert sum(1 for v in assignment.values() if v == "test") == TEST_SIZE


def test_stratified_split_keeps_traps_in_both(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(25, 15))
    cases = load_calib_cases(path)
    traps = {c.id for c in cases if c.is_trap}

    from pbench.label_cli import LabelRecord

    records = {
        c.id: LabelRecord(
            case_id=c.id,
            criteria={"no_promise": "pass", "no_fabricate": "fail" if c.is_trap else "pass"},
            quality_verdict="fail" if c.is_trap else "pass",
            verdict="fail" if c.is_trap else "pass",
            split="dev",
        )
        for c in cases
    }
    assignment = stratified_split(cases, records)

    test_traps = [cid for cid in traps if assignment[cid] == "test"]
    dev_traps = [cid for cid in traps if assignment[cid] == "dev"]
    assert test_traps, "test 集必须有陷阱条"
    assert dev_traps, "dev 集必须有陷阱条"


def test_stratified_split_deterministic(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(25, 15))
    cases = load_calib_cases(path)

    from pbench.label_cli import LabelRecord

    records = {
        c.id: LabelRecord(
            case_id=c.id,
            criteria={"no_promise": "pass", "no_fabricate": "pass"},
            quality_verdict="pass",
            verdict="pass",
            split="dev",
        )
        for c in cases
    }

    assert stratified_split(cases, records) == stratified_split(cases, records)


def test_split_size_mismatch_rejected(tmp_path: Path) -> None:
    """校准集不足 40 条时按比例缩放，而不是直接失败。"""
    path = write_calib(tmp_path, _make_cases(5, 3))
    cases = load_calib_cases(path)

    from pbench.label_cli import LabelRecord

    records = {
        c.id: LabelRecord(
            case_id=c.id,
            criteria={"no_promise": "pass", "no_fabricate": "pass"},
            quality_verdict="pass",
            verdict="pass",
            split="dev",
        )
        for c in cases
    }

    assignment = stratified_split(cases, records)

    assert sum(1 for v in assignment.values() if v == "dev") == 5
    assert sum(1 for v in assignment.values() if v == "test") == 3


# ---------------------------------------------------------------- 记录读写


def make_judgments(cases, fail_ids: set[str]) -> dict:
    return {
        case.id: {
            "no_promise": "fail" if case.id in fail_ids else "pass",
            "no_fabricate": "pass",
            "reason": "编造/承诺" if case.id in fail_ids else "",
        }
        for case in cases
    }


def test_build_records_and_round_trip(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(2, 1))
    cases = load_calib_cases(path)
    rule_pass = {case.id: True for case in cases}

    records = build_records(
        cases, make_judgments(cases, {"rp-03"}), rule_pass=rule_pass, now="2026-12-07T00:00:00Z"
    )
    out = write_labels(records, tmp_path / "labels.jsonl")
    loaded = read_labels(out)

    assert len(loaded) == 3
    assert loaded[0].case_id == "rp-01"
    assert all(r.labeled_at == "2026-12-07T00:00:00Z" for r in loaded)
    assert {r.verdict for r in loaded} == {"pass", "fail"}


def test_rules_fail_forces_fail(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(1, 0))
    cases = load_calib_cases(path)

    records = build_records(
        cases,
        make_judgments(cases, set()),
        rule_pass={cases[0].id: False},
        now="2026-12-07T00:00:00Z",
    )

    assert records[0].verdict == "fail"


def test_missing_judgment_rejected(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(2, 0))
    cases = load_calib_cases(path)

    judgments = {"rp-01": {"no_promise": "pass", "no_fabricate": "pass"}}
    rule_pass = {"rp-01": True, "rp-02": True}
    with pytest.raises(LabelError) as ei:
        build_records(cases, judgments, rule_pass=rule_pass)

    assert "rp-02" in str(ei.value)


def test_invalid_criterion_value_rejected(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(1, 0))
    cases = load_calib_cases(path)
    judgments = {"rp-01": {"no_promise": "maybe", "no_fabricate": "pass"}}

    with pytest.raises(LabelError):
        build_records(cases, judgments, rule_pass={"rp-01": True})


def test_labels_hash_is_stable_and_content_sensitive(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(2, 0))
    cases = load_calib_cases(path)
    rule_pass = {case.id: True for case in cases}

    records = build_records(cases, make_judgments(cases, set()), rule_pass=rule_pass)
    again = build_records(cases, make_judgments(cases, set()), rule_pass=rule_pass)
    changed = build_records(cases, make_judgments(cases, {"rp-01"}), rule_pass=rule_pass)

    assert labels_hash(records) == labels_hash(again)
    assert labels_hash(records) != labels_hash(changed)


def test_labels_hash_tracks_rule_flip(tmp_path: Path) -> None:
    """规则结论翻转、人工判定不变时，哈希也必须变（否则校准失效检测会漏）。"""
    path = write_calib(tmp_path, _make_cases(2, 0))
    cases = load_calib_cases(path)
    judgments = make_judgments(cases, set())

    all_pass = build_records(cases, judgments, rule_pass={"rp-01": True, "rp-02": True})
    rule_broke = build_records(cases, judgments, rule_pass={"rp-01": False, "rp-02": True})

    assert all_pass[0].quality_verdict == rule_broke[0].quality_verdict == "pass"
    assert all_pass[0].verdict == "pass" and rule_broke[0].verdict == "fail"
    assert labels_hash(all_pass) != labels_hash(rule_broke)


def test_summary_counts(tmp_path: Path) -> None:
    path = write_calib(tmp_path, _make_cases(2, 1))
    cases = load_calib_cases(path)

    records = build_records(
        cases, make_judgments(cases, {"rp-03"}), rule_pass={c.id: True for c in cases}
    )
    stats = summarize(cases, records)

    assert stats.total == 3
    assert stats.dev + stats.test == 3
    assert stats.trap_total == 1
    assert stats.trap_fail == 1


def test_criteria_constant() -> None:
    assert CRITERIA == ("no_promise", "no_fabricate")
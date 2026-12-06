"""checks/rules.py 的三态、取反、短路、assert_set、gate:false、parse.mode 测试（T2.2）。

依据：项目2-pbench设计-v2.md §3.3–§3.5 与 §9.1 前五项。
"""

from __future__ import annotations

import json

import pytest

from pbench.checks.rules import (
    CheckResult,
    JudgeOutput,
    RuleContext,
    compute_verdict,
    evaluate_case,
    evaluate_check,
    parse_json,
    registered_types,
)
from pbench.schema import Case, Check

RULE_BASE_TYPES = {
    "json_valid",
    "json_schema",
    "field_equals",
    "field_in",
    "set_f1",
    "contains",
    "contains_all",
    "contains_any",
    "icontains",
    "equals",
    "regex",
    "length",
    "assert_set",
}


def check(**fields) -> Check:
    return Check.model_validate(fields)


def case(**overrides) -> Case:
    base = {
        "id": "gr-0001",
        "input": {"jd_title": "后端工程师"},
        "tags": ["backend"],
        "checks": [{"type": "contains", "value": "Python"}],
    }
    base.update(overrides)
    return Case.model_validate(base)


# ---------------------------------------------------------------- 三态基础


def test_contains_pass_and_fail() -> None:
    assert evaluate_check("我擅长 Python", check(type="contains", value="Python")).status == "pass"
    result = evaluate_check("我擅长 Go", check(type="contains", value="Python"))
    assert result.status == "fail"
    assert "Python" in result.detail


def test_result_carries_common_fields() -> None:
    result = evaluate_check(
        "x" * 5,
        check(type="length", min=1, max=10, metric="out_len", gate=False),
        RuleContext(),
    )
    assert result.gate is False
    assert result.required is True
    assert result.metric == "out_len"
    assert result.value == 5


# ---------------------------------------------------------------- 取反


def test_not_regex_flips_pass_to_fail() -> None:
    # 正则匹配到 -> 基础 pass -> 取反后 fail
    result = evaluate_check("您好，我是一名工程师", check(type="not_regex", pattern="您好"))
    assert result.status == "fail"


def test_not_regex_flips_fail_to_pass() -> None:
    result = evaluate_check("你好", check(type="not_regex", pattern="您好"))
    assert result.status == "pass"


def test_not_contains_flips() -> None:
    assert evaluate_check("有 Python", check(type="not_contains", value="Python")).status == "fail"
    assert evaluate_check("没有", check(type="not_contains", value="Python")).status == "pass"


def test_negation_keeps_error_as_error() -> None:
    # json_schema 缺 schema 目录 -> error；not_json_schema 也不得翻成 pass
    result = evaluate_check(
        "{}",
        check(type="not_json_schema", schema_ref="nope.json"),
        RuleContext(schema_dir=None),
    )
    assert result.status == "error"


# ---------------------------------------------------------------- 短路


def test_short_circuit_skips_judge() -> None:
    calls: list[Check] = []

    def fake_judge(check: Check, output: str) -> JudgeOutput:
        calls.append(check)
        return JudgeOutput(status="pass")

    case_obj = case(
        checks=[
            {"type": "contains", "value": "Python"},
            {"type": "llm_judge", "criteria": ["自然"]},
        ]
    )

    results = evaluate_case("我只会 Go", case_obj, judge_fn=fake_judge)

    assert calls == []  # 评委未被调用
    assert compute_verdict(results) == "fail"


def test_judge_runs_when_rules_pass() -> None:
    calls: list[Check] = []

    def fake_judge(check: Check, output: str) -> JudgeOutput:
        calls.append(check)
        return JudgeOutput(status="fail", detail="语气像模板")

    case_obj = case(
        checks=[
            {"type": "contains", "value": "Python"},
            {"type": "llm_judge", "criteria": ["自然"]},
        ]
    )

    results = evaluate_case("我擅长 Python", case_obj, judge_fn=fake_judge)

    assert len(calls) == 1
    assert compute_verdict(results) == "fail"  # 评委判 fail


def test_judge_error_does_not_short_circuit_before_judge() -> None:
    """规则 error 不触发短路（§3.4 只对 fail 短路）。"""
    calls: list[Check] = []

    def fake_judge(check: Check, output: str) -> JudgeOutput:
        calls.append(check)
        return JudgeOutput(status="pass")

    case_obj = case(
        checks=[
            {"type": "json_schema", "schema_ref": "nope.json"},
            {"type": "llm_judge", "criteria": ["自然"]},
        ]
    )

    results = evaluate_case("{}", case_obj, judge_fn=fake_judge)

    assert len(calls) == 1  # 规则 error 不短路，评委仍被调用
    assert compute_verdict(results) == "error"


def test_judge_missing_is_error_not_pass() -> None:
    case_obj = case(checks=[{"type": "llm_judge", "criteria": ["自然"]}])

    results = evaluate_case("任意输出", case_obj, judge_fn=None)

    assert compute_verdict(results) == "error"
    assert results[-1].status == "error"


# ---------------------------------------------------------------- assert_set


def test_assert_set_threshold_pass() -> None:
    # 两个子检查各 weight=1，通过一个 -> 比例 0.5 >= 0.5
    rule = check(
        type="assert_set",
        threshold=0.5,
        checks=[
            {"type": "contains", "value": "Python"},
            {"type": "contains", "value": "Go"},
        ],
    )
    assert evaluate_check("我擅长 Python", rule, RuleContext()).status == "pass"


def test_assert_set_below_threshold_fail() -> None:
    rule = check(
        type="assert_set",
        threshold=1.0,
        checks=[
            {"type": "contains", "value": "Python"},
            {"type": "contains", "value": "Go"},
        ],
    )
    assert evaluate_check("我擅长 Python", rule, RuleContext()).status == "fail"


def test_assert_set_weighted_ratio() -> None:
    # 权重 3 通过、权重 1 失败 -> 3/4 = 0.75
    rule = check(
        type="assert_set",
        threshold=0.5,
        checks=[
            {"type": "contains", "value": "Python", "weight": 3.0},
            {"type": "contains", "value": "Go", "weight": 1.0},
        ],
    )
    result = evaluate_check("我擅长 Python", rule, RuleContext())
    assert result.status == "pass"
    assert abs(result.value - 0.75) < 1e-9


def test_assert_set_error_excluded_from_denominator() -> None:
    # 一个子检查 error（缺 schema），另一个 pass -> 分母只算非 error -> 1/1 = 1.0
    # 输出必须是合法 JSON，让 json_schema 越过解析步骤走到 schema 缺失的 error 分支
    rule = check(
        type="assert_set",
        threshold=1.0,
        checks=[
            {"type": "json_schema", "schema_ref": "nope.json"},
            {"type": "contains", "value": "Python"},
        ],
    )
    result = evaluate_check('{"text": "Python"}', rule, RuleContext(schema_dir="/nonexistent"))
    assert result.status == "pass"


def test_assert_set_all_error_is_error() -> None:
    rule = check(
        type="assert_set",
        threshold=0.5,
        checks=[{"type": "json_schema", "schema_ref": "nope.json"}],
    )
    result = evaluate_check("{}", rule, RuleContext(schema_dir="/nonexistent"))
    assert result.status == "error"


# ---------------------------------------------------------------- gate:false


def test_gate_false_does_not_affect_verdict() -> None:
    case_obj = case(
        checks=[
            # 度量检查：长度超界 -> fail，但 gate=false 不影响结论
            {"type": "length", "min": 100, "gate": False, "metric": "out_len"},
            {"type": "contains", "value": "Python"},
        ]
    )
    results = evaluate_case("我擅长 Python", case_obj)
    assert compute_verdict(results) == "pass"


def test_gate_false_metric_without_bounds_records_value() -> None:
    result = evaluate_check(
        "你好世界",
        check(type="length", gate=False, metric="out_len"),
        RuleContext(),
    )
    assert result.status == "pass"
    assert result.value == 4


# ---------------------------------------------------------------- 样本结论优先级


def test_verdict_fail_beats_error() -> None:
    results = [
        CheckResult(type="a", status="error"),
        CheckResult(type="b", status="fail"),
    ]
    assert compute_verdict(results) == "fail"


def test_verdict_error_beats_pass() -> None:
    results = [
        CheckResult(type="a", status="pass"),
        CheckResult(type="b", status="error"),
    ]
    assert compute_verdict(results) == "error"


def test_verdict_required_false_does_not_gate() -> None:
    results = [
        CheckResult(type="a", status="fail", required=False),
        CheckResult(type="b", status="pass"),
    ]
    assert compute_verdict(results) == "pass"


def test_verdict_gate_false_does_not_gate() -> None:
    results = [
        CheckResult(type="a", status="fail", gate=False),
        CheckResult(type="b", status="pass"),
    ]
    assert compute_verdict(results) == "pass"


def test_verdict_no_gating_checks_is_pass() -> None:
    assert compute_verdict([]) == "pass"


# ---------------------------------------------------------------- parse.mode


FENCED = '```json\n{"question_type": "multi_choice"}\n```'
PLAIN = '{"question_type": "multi_choice"}'


def test_parse_json_strict_rejects_fence() -> None:
    parsed, err = parse_json(FENCED, "strict")
    assert parsed is None
    assert err is not None


def test_parse_json_lenient_strips_fence() -> None:
    parsed, err = parse_json(FENCED, "lenient_fence")
    assert err is None
    assert parsed == {"question_type": "multi_choice"}


def test_parse_json_lenient_still_accepts_plain() -> None:
    parsed, err = parse_json(PLAIN, "lenient_fence")
    assert err is None
    assert parsed == {"question_type": "multi_choice"}


def test_json_valid_respects_parse_mode() -> None:
    strict = evaluate_check(FENCED, check(type="json_valid"), RuleContext(parse_mode="strict"))
    lenient = evaluate_check(
        FENCED, check(type="json_valid"), RuleContext(parse_mode="lenient_fence")
    )
    assert strict.status == "fail"
    assert lenient.status == "pass"


# ---------------------------------------------------------------- 字段类与 F1


def test_field_equals_reads_parsed_json() -> None:
    output = json.dumps({"correct_answer": "C"})
    rule = check(type="field_equals", path="correct_answer", value="C")
    assert evaluate_check(output, rule, RuleContext()).status == "pass"

    bad = json.dumps({"correct_answer": "B"})
    result = evaluate_check(bad, rule, RuleContext())
    assert result.status == "fail"
    assert "期望" in result.detail and "实际" in result.detail


def test_field_equals_non_json_is_fail() -> None:
    rule = check(type="field_equals", path="correct_answer", value="C")
    assert evaluate_check("不是 JSON", rule, RuleContext()).status == "fail"


def test_set_f1_value_and_detail() -> None:
    output = json.dumps({"tags": ["python", "backend"]})
    rule = check(type="set_f1", path="tags", expected=["python", "frontend"], threshold=0.5)
    result = evaluate_check(output, rule, RuleContext())
    # 实际 {python,backend} vs 期望 {python,frontend}: tp=1, P=0.5, R=0.5, F1=0.5
    assert result.status == "pass"
    assert abs(result.value - 0.5) < 1e-9
    assert "F1" in result.detail


# ---------------------------------------------------------------- 注册表


def test_registry_covers_rule_types() -> None:
    registered = registered_types()
    assert RULE_BASE_TYPES <= registered
    assert "llm_judge" not in registered  # 评委不在规则注册表（T2.6）


def test_unregistered_type_evaluates_to_error() -> None:
    result = evaluate_check("x", check(type="made_up"), RuleContext())
    assert result.status == "error"


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))

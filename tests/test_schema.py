"""schema.py 的格式校验测试（T2.1）。

依据：项目2-pbench设计-v2.md §3.1–§3.3。
"""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError

from pbench.schema import Case, Check, split_check_type

VALID_CASE = {
    "id": "gr-0012",
    "input": {"jd_title": "后端工程师", "company": "ACME", "my_highlights": ["Python"]},
    "reference": {"facts_allowed": ["Python", "后端"]},
    "tags": ["backend", "must_pass"],
    "checks": [
        {"type": "length", "min": 30, "max": 120},
        {"type": "not_regex", "pattern": "(尊敬的|您好，我是一名)"},
        {
            "type": "assert_set",
            "threshold": 0.5,
            "checks": [
                {"type": "contains", "value": "Python"},
                {"type": "contains", "value": "后端"},
            ],
        },
        {
            "type": "llm_judge",
            "criteria": [
                "提到了与 {{input.jd_title}} 相关的具体经历",
                "语气自然不像模板",
                "没有编造 reference.facts_allowed 之外的事实",
            ],
            "reference_fields": ["facts_allowed"],
        },
    ],
}


def valid_case(**overrides) -> dict:
    case = copy.deepcopy(VALID_CASE)
    case.update(overrides)
    return case


def check(**fields) -> Check:
    return Check.model_validate(fields)


def error_text(excinfo: pytest.ExceptionInfo[ValidationError]) -> str:
    return "\n".join(
        f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}"
        for err in excinfo.value.errors()
    )


# ---------------------------------------------------------------- 合法格式


def test_valid_v2_case_parses() -> None:
    case = Case.model_validate(VALID_CASE)

    assert case.id == "gr-0012"
    assert case.tags == ["backend", "must_pass"]
    assert [c.type for c in case.checks] == [
        "length",
        "not_regex",
        "assert_set",
        "llm_judge",
    ]
    # 取反只翻转语义，类型本身保留
    assert case.checks[1].base_type == "regex"
    assert case.checks[1].negated is True
    # assert_set 子检查
    assert [c.type for c in case.checks[2].checks] == ["contains", "contains"]
    assert case.checks[2].threshold == 0.5
    # llm_judge 的参考字段
    assert case.checks[3].reference_fields == ["facts_allowed"]


def test_check_defaults() -> None:
    c = check(type="contains", value="x")

    assert c.required is True
    assert c.gate is True
    assert c.weight == 1.0
    assert c.metric is None
    assert c.base_type == "contains"
    assert c.negated is False


def test_split_check_type() -> None:
    assert split_check_type("regex") == ("regex", False)
    assert split_check_type("not_regex") == ("regex", True)


def test_valid_types_from_spec() -> None:
    """§3.3 的内置类型都能构造出合法检查。"""
    samples = [
        {"type": "json_valid"},
        {"type": "json_schema", "schema_ref": "schemas/mistake.v1.json"},
        {"type": "field_equals", "path": "question_type", "value": "multi_choice"},
        {"type": "field_in", "path": "correct_answer", "values": ["A", "B", "C"]},
        {"type": "set_f1", "path": "tags", "expected": ["python", "backend"], "threshold": 0.8},
        {"type": "contains", "value": "Python"},
        {"type": "contains_all", "values": ["Python", "后端"]},
        {"type": "contains_any", "values": ["Python", "Go"]},
        {"type": "icontains", "value": "python"},
        {"type": "equals", "value": "C", "normalize_unicode": True},
        {"type": "regex", "pattern": r"^\d+$"},
        {"type": "length", "min": 1},
        {"type": "length", "max": 120},
        {"type": "length", "min": 1, "max": 120},
        {"type": "assert_set", "threshold": 0.5, "checks": [{"type": "contains", "value": "x"}]},
        {"type": "llm_judge", "criteria": ["自然"]},
        {"type": "not_llm_judge", "criteria": ["自然"]},
    ]
    for sample in samples:
        Check.model_validate(sample)


# ---------------------------------------------------------------- type 字段


@pytest.mark.parametrize("bad_type", ["", "Regex", "1regex", "not_", "not_not_regex", "regex-1"])
def test_invalid_type_syntax(bad_type: str) -> None:
    with pytest.raises(ValidationError) as ei:
        check(type=bad_type, pattern="x")

    assert "检查类型" in error_text(ei)


def test_unknown_type_not_rejected_by_schema() -> None:
    """未知类型由 dataset.load_dataset 按注册表拒绝（§2），schema 只校验语法。"""
    c = check(type="made_up")

    assert c.base_type == "made_up"


# ---------------------------------------------------------------- 通用字段


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="contains", value="x", patern="y")

    assert "patern" in error_text(ei)


def test_metric_must_not_be_blank() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="contains", value="x", metric="  ")

    assert "metric" in error_text(ei)


def test_weight_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        check(type="contains", value="x", weight=0)


# ---------------------------------------------------------------- 参数与类型匹配


def test_param_not_allowed_for_type() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="length", min=1, pattern="x")

    assert "不接受参数" in error_text(ei)


def test_missing_required_param() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="contains")

    assert "缺少参数" in error_text(ei)


def test_contains_value_must_be_string() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="contains", value=["x"])

    assert "必须是字符串" in error_text(ei)


def test_contains_all_values_must_be_non_empty_strings() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="contains_all", values=["x", ""])

    assert "非空字符串" in error_text(ei)


def test_json_schema_requires_schema_ref() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="json_schema")

    assert "schema_ref" in error_text(ei)


def test_regex_must_compile() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="regex", pattern="(")

    assert "正则无法编译" in error_text(ei)


def test_length_requires_bound() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="length")

    assert "min / max" in error_text(ei)


def test_length_metric_without_bounds_is_ok() -> None:
    c = check(type="length", gate=False, metric="out_len")

    assert c.min is None
    assert c.max is None


def test_length_min_cannot_exceed_max() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="length", min=10, max=5)

    assert "min 不能大于 max" in error_text(ei)


def test_threshold_range() -> None:
    with pytest.raises(ValidationError):
        check(type="assert_set", threshold=1.5, checks=[{"type": "contains", "value": "x"}])


def test_field_in_values_non_empty() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="field_in", path="a", values=[])

    assert "不能为空" in error_text(ei)


def test_set_f1_requires_threshold() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="set_f1", path="tags", expected=["a"])

    assert "threshold" in error_text(ei)


def test_path_must_be_dotted_identifier() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="field_equals", path="a..b", value=1)

    assert "path" in error_text(ei)


# ---------------------------------------------------------------- assert_set


def test_assert_set_requires_checks() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="assert_set", threshold=0.5, checks=[])

    assert "不能为空" in error_text(ei)


def test_assert_set_rejects_nested_assert_set() -> None:
    inner = {"type": "assert_set", "threshold": 0.5, "checks": [{"type": "contains", "value": "x"}]}
    with pytest.raises(ValidationError) as ei:
        check(type="assert_set", threshold=0.5, checks=[inner])

    assert "嵌套" in error_text(ei)


def test_assert_set_rejects_llm_judge() -> None:
    with pytest.raises(ValidationError) as ei:
        check(
            type="assert_set",
            threshold=0.5,
            checks=[{"type": "llm_judge", "criteria": ["自然"]}],
        )

    assert "llm_judge" in error_text(ei)


def test_assert_set_child_rejects_required_gate_metric() -> None:
    with pytest.raises(ValidationError) as ei:
        check(
            type="assert_set",
            threshold=0.5,
            checks=[{"type": "contains", "value": "x", "required": False}],
        )

    assert "子检查" in error_text(ei)


# ---------------------------------------------------------------- llm_judge 与 case 关联


def test_llm_judge_requires_criteria() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="llm_judge")

    assert "criteria" in error_text(ei)


def test_llm_judge_criteria_must_be_non_blank() -> None:
    with pytest.raises(ValidationError) as ei:
        check(type="llm_judge", criteria=[""])

    assert "非空字符串" in error_text(ei)


def test_reference_fields_must_exist_in_reference() -> None:
    case = valid_case()
    case["checks"][3]["reference_fields"] = ["not_there"]

    with pytest.raises(ValidationError) as ei:
        Case.model_validate(case)

    assert "reference_fields" in error_text(ei)


def test_criteria_template_unknown_variable() -> None:
    case = valid_case()
    case["checks"][3]["criteria"] = ["提到了 {{input.jd_titel}}"]

    with pytest.raises(ValidationError) as ei:
        Case.model_validate(case)

    assert "不存在的变量" in error_text(ei)


def test_criteria_template_unknown_namespace() -> None:
    case = valid_case()
    case["checks"][3]["criteria"] = ["提到了 {{foo.bar}}"]

    with pytest.raises(ValidationError) as ei:
        Case.model_validate(case)

    assert "只支持" in error_text(ei)


def test_criteria_template_with_spaces_is_ok() -> None:
    case = valid_case()
    case["checks"][3]["criteria"] = ["提到了 {{ input.jd_title }}"]

    Case.model_validate(case)


# ---------------------------------------------------------------- case 结构


@pytest.mark.parametrize("bad_id", ["gr-12", "gr_0012", "gr-12345", "0012", ""])
def test_invalid_case_id(bad_id: str) -> None:
    with pytest.raises(ValidationError) as ei:
        Case.model_validate(valid_case(id=bad_id))

    assert "case id" in error_text(ei)


def test_tags_non_empty() -> None:
    with pytest.raises(ValidationError) as ei:
        Case.model_validate(valid_case(tags=[]))

    assert "tags" in error_text(ei)


def test_tags_must_be_unique_non_blank() -> None:
    with pytest.raises(ValidationError):
        Case.model_validate(valid_case(tags=["a", "a"]))
    with pytest.raises(ValidationError):
        Case.model_validate(valid_case(tags=[""]))


def test_checks_non_empty() -> None:
    with pytest.raises(ValidationError) as ei:
        Case.model_validate(valid_case(checks=[]))

    assert "checks" in error_text(ei)


def test_case_needs_a_gateable_check() -> None:
    """只有 gate:false / required:false 的 case 永远通过，属于坏数据。"""
    with pytest.raises(ValidationError) as ei:
        Case.model_validate(
            valid_case(checks=[{"type": "length", "min": 1, "gate": False}])
        )

    assert "永远不会失败" in error_text(ei)


def test_top_level_weight_rejected() -> None:
    case = valid_case()
    case["checks"][0]["weight"] = 2.0

    with pytest.raises(ValidationError) as ei:
        Case.model_validate(case)

    assert "weight" in error_text(ei)


def test_invalid_source() -> None:
    with pytest.raises(ValidationError):
        Case.model_validate(valid_case(source="database"))


def test_extra_case_field_rejected() -> None:
    with pytest.raises(ValidationError) as ei:
        Case.model_validate(valid_case(cheks=[]))

    assert "cheks" in error_text(ei)


def test_reference_is_optional() -> None:
    case = valid_case()
    del case["reference"]
    case["checks"][3]["reference_fields"] = []

    parsed = Case.model_validate(case)

    assert parsed.reference == {}

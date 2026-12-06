"""规则断言引擎（v2 §3.3–§3.5）。

- 三态结果 ``pass / fail / error``；
- 取反规则：``not_X`` 把 ``pass↔fail`` 互换，``error`` 保持 ``error``（§3.4）；
- 执行顺序与短路：简单规则 → ``assert_set`` → ``llm_judge``；任一 ``required`` 且
  ``gate`` 的规则已 ``fail``，就不再调用评委（§3.4）；
- ``assert_set``：按子检查 ``weight`` 加权通过比例 ≥ ``threshold``，``error`` 不计入
  分子分母，全 ``error`` 时整组 ``error``（§3.4）；
- ``gate: false`` 的检查只记录度量，不影响样本结论（§3.4）；
- ``parse.mode``：``strict`` / ``lenient_fence`` 影响 ``json_valid`` 等 JSON 类检查（§3.5）。

本模块不依赖 llmgw，也不做 IO（除 ``json_schema`` 读取 schema 文件），全部可离线单测。
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeAlias

from pydantic import BaseModel

from pbench.schema import Case, Check, split_check_type

Status: TypeAlias = Literal["pass", "fail", "error"]


class CheckResult(BaseModel):
    """一个检查项的执行结果（对应 v2 §8.1 results.jsonl 的 checks 元素）。"""

    type: str
    status: Status
    detail: str = ""
    gate: bool = True
    required: bool = True
    metric: str | None = None
    value: Any = None
    ms: float = 0.0


@dataclass(frozen=True, slots=True)
class RuleContext:
    """规则执行的上下文。"""

    parse_mode: str = "strict"  # "strict" | "lenient_fence"
    schema_dir: str | None = None  # json_schema 解析 schema_ref 的根目录


@dataclass(frozen=True, slots=True)
class JudgeOutput:
    """评委对一个 ``llm_judge`` 检查的判定（T2.6 由 judge.py 产出）。"""

    status: Status
    detail: str = ""


#: 评委执行器：输入检查与输出文本，返回三态判定。T2.2 用假实现注入以测短路。
JudgeFn: TypeAlias = Callable[[Check, str], JudgeOutput]


def _negate_status(status: Status) -> Status:
    if status == "pass":
        return "fail"
    if status == "fail":
        return "pass"
    return "error"  # error 保持 error（§3.4）


# ---------------------------------------------------------------- 注册表


RuleFn: TypeAlias = Callable[[str, Check, RuleContext], tuple[Status, str, Any]]

_REGISTRY: dict[str, RuleFn] = {}


def register(base_type: str) -> Callable[[RuleFn], RuleFn]:
    def decorator(fn: RuleFn) -> RuleFn:
        _REGISTRY[base_type] = fn
        return fn

    return decorator


def registered_types() -> frozenset[str]:
    """返回已注册的规则类型（不含 ``not_`` 变体与 ``llm_judge``）。"""
    return frozenset(_REGISTRY)


# ---------------------------------------------------------------- JSON 解析


_FENCE_RE = re.compile(r"```[^\n]*\n?(.*?)```", re.DOTALL)


def _strip_fence(text: str) -> str:
    match = _FENCE_RE.search(text)
    return match.group(1).strip() if match else text


def parse_json(output: str, parse_mode: str) -> tuple[Any | None, str | None]:
    """按 ``parse_mode`` 解析输出为 JSON。返回 ``(parsed, error_detail)``。"""
    text = output.strip()
    if parse_mode == "lenient_fence":
        text = _strip_fence(text)
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, f"不是合法 JSON: {exc.msg}"


# ---------------------------------------------------------------- 规则实现


@register("json_valid")
def _rule_json_valid(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    _, err = parse_json(output, ctx.parse_mode)
    if err:
        return "fail", f"输出不是合法 JSON（parse.mode={ctx.parse_mode}）: {err}", None
    return "pass", "", None


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unknown"


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return _json_type(value) == expected


_SCHEMA_KEYS = frozenset({"type", "required", "properties", "items"})
_SCHEMA_TYPES = frozenset({"object", "array", "string", "number", "integer", "boolean", "null"})


def _validate_schema(instance: Any, schema: Any, path: str = "") -> list[str]:
    """极简 JSON Schema 子集校验：type / required / properties / items。"""
    if not isinstance(schema, dict):
        return [f"{path}: schema 必须是对象"]
    unsupported = set(schema) - _SCHEMA_KEYS
    if unsupported:
        return [f"{path}: schema 使用不支持的关键字 {sorted(unsupported)}"]

    errors: list[str] = []

    if "type" in schema:
        expected = schema["type"]
        if expected not in _SCHEMA_TYPES:
            return [f"{path}: 未知 schema 类型 {expected!r}"]
        if not _type_matches(instance, expected):
            return [f"{path}: 类型不匹配，期望 {expected}，实际 {_json_type(instance)}"]

    if schema.get("type") == "object" or "properties" in schema or "required" in schema:
        if not isinstance(instance, dict):
            return [f"{path}: 期望对象，实际 {_json_type(instance)}"]
        for prop in schema.get("required", []):
            if prop not in instance:
                errors.append(f"{path}.{prop}: 缺少必需字段")
        for prop, sub in (schema.get("properties") or {}).items():
            if prop in instance:
                child_path = f"{path}.{prop}" if path else prop
                errors.extend(_validate_schema(instance[prop], sub, child_path))

    if "items" in schema:
        if not isinstance(instance, list):
            errors.append(f"{path}: 期望数组，实际 {_json_type(instance)}")
        else:
            for index, item in enumerate(instance):
                errors.extend(_validate_schema(item, schema["items"], f"{path}[{index}]"))

    return errors


@register("json_schema")
def _rule_json_schema(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    parsed, err = parse_json(output, ctx.parse_mode)
    if err:
        return "fail", f"输出不是合法 JSON: {err}", None
    if ctx.schema_dir is None:
        return "error", "未配置 schema 目录，无法解析 schema_ref", None
    schema_path = Path(ctx.schema_dir) / check.schema_ref
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except OSError:
        return "error", f"schema 文件不存在或无法读取: {schema_path}", None
    except json.JSONDecodeError as exc:
        return "error", f"schema 文件不是合法 JSON: {exc.msg}", None
    errors = _validate_schema(parsed, schema)
    if errors:
        return "fail", "；".join(errors), None
    return "pass", "", None


def _get_field(obj: Any, path: str) -> tuple[Any, bool]:
    current = obj
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None, False
        current = current[part]
    return current, True


def _parse_or_fail(output: str, ctx: RuleContext) -> tuple[Any | None, str | None]:
    parsed, err = parse_json(output, ctx.parse_mode)
    if err:
        return None, f"输出不是合法 JSON: {err}"
    return parsed, None


@register("field_equals")
def _rule_field_equals(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    parsed, err = _parse_or_fail(output, ctx)
    if err:
        return "fail", err, None
    value, found = _get_field(parsed, check.path)
    if not found:
        return "fail", f"字段 {check.path} 不存在", None
    if value != check.value:
        return "fail", f"字段 {check.path}: 期望 {check.value!r}，实际 {value!r}", value
    return "pass", "", value


@register("field_in")
def _rule_field_in(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    parsed, err = _parse_or_fail(output, ctx)
    if err:
        return "fail", err, None
    value, found = _get_field(parsed, check.path)
    if not found:
        return "fail", f"字段 {check.path} 不存在", None
    if value not in check.values:
        return "fail", f"字段 {check.path}: 期望属于 {check.values!r}，实际 {value!r}", value
    return "pass", "", value


@register("set_f1")
def _rule_set_f1(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    parsed, err = _parse_or_fail(output, ctx)
    if err:
        return "fail", err, None
    value, found = _get_field(parsed, check.path)
    if not found:
        return "fail", f"字段 {check.path} 不存在", None
    if not isinstance(value, list):
        return "fail", f"字段 {check.path} 不是列表", None

    def canonical(item: Any) -> str:
        return json.dumps(item, ensure_ascii=False, sort_keys=True)

    actual = {canonical(item) for item in value}
    expected = {canonical(item) for item in check.expected}
    tp = len(actual & expected)
    precision = tp / len(actual) if actual else 0.0
    recall = tp / len(expected) if expected else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    detail = f"P={precision:.3f}, R={recall:.3f}, F1={f1:.3f}"
    if f1 < check.threshold:
        return "fail", f"{detail} < threshold {check.threshold}", f1
    return "pass", detail, f1


@register("contains")
def _rule_contains(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    if check.value in output:
        return "pass", "", None
    return "fail", f"未找到子串 {check.value!r}", None


@register("icontains")
def _rule_icontains(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    if check.value.lower() in output.lower():
        return "pass", "", None
    return "fail", f"未找到子串（忽略大小写）{check.value!r}", None


@register("contains_all")
def _rule_contains_all(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    missing = [value for value in check.values if value not in output]
    if missing:
        return "fail", f"缺少子串: {missing!r}", None
    return "pass", "", None


@register("contains_any")
def _rule_contains_any(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    for value in check.values:
        if value in output:
            return "pass", "", None
    return "fail", f"未找到任何一个子串: {check.values!r}", None


@register("equals")
def _rule_equals(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    actual = output
    expected = check.value
    if check.normalize_unicode:
        actual = unicodedata.normalize("NFC", actual)
        expected = unicodedata.normalize("NFC", expected)
    if actual == expected:
        return "pass", "", None
    return "fail", f"期望 {expected!r}，实际 {actual!r}", None


@register("regex")
def _rule_regex(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    try:
        matched = re.search(check.pattern, output)
    except re.error as exc:  # schema.py 已校验，此处仅防御
        return "error", f"正则无法编译: {exc}", None
    if matched:
        return "pass", "", None
    return "fail", f"未匹配正则 {check.pattern!r}", None


@register("length")
def _rule_length(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    count = len(output)
    if check.min is not None and count < check.min:
        return "fail", f"长度 {count} < min {check.min}", count
    if check.max is not None and count > check.max:
        return "fail", f"长度 {count} > max {check.max}", count
    return "pass", "", count


@register("assert_set")
def _rule_assert_set(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    weighted_pass = 0.0
    weighted_total = 0.0
    for child in check.checks:
        status, _detail, _value = _run_rule(output, child, ctx)
        if status == "error":
            continue  # error 不计入分子也不计入分母（§3.4）
        weight = child.weight
        weighted_total += weight
        if status == "pass":
            weighted_pass += weight

    if weighted_total == 0:
        return "error", "assert_set 子检查全部为 error", None

    ratio = weighted_pass / weighted_total
    if ratio >= check.threshold:
        return "pass", f"加权通过比例 {ratio:.3f} ≥ {check.threshold}", ratio
    return "fail", f"加权通过比例 {ratio:.3f} < {check.threshold}", ratio


# ---------------------------------------------------------------- 执行


def _run_rule(output: str, check: Check, ctx: RuleContext) -> tuple[Status, str, Any]:
    """执行一个检查并应用取反。返回 (status, detail, value)。"""
    base, negated = split_check_type(check.type)
    fn = _REGISTRY.get(base)
    if fn is None:
        return "error", f"检查类型 {base!r} 未注册", None
    status, detail, value = fn(output, check, ctx)
    if negated:
        status = _negate_status(status)
    return status, detail, value


def evaluate_check(output: str, check: Check, ctx: RuleContext | None = None) -> CheckResult:
    """评估单个检查项，返回 :class:`CheckResult`。"""
    ctx = ctx or RuleContext()
    status, detail, value = _run_rule(output, check, ctx)
    return CheckResult(
        type=check.type,
        status=status,
        detail=detail,
        gate=check.gate,
        required=check.required,
        metric=check.metric,
        value=value,
    )


def compute_verdict(results: Iterable[CheckResult]) -> Status:
    """样本结论（§3.4）：fail > error > pass，只看 ``gate`` 且 ``required`` 的检查。"""
    gating = [result for result in results if result.gate and result.required]
    if any(result.status == "fail" for result in gating):
        return "fail"
    if any(result.status == "error" for result in gating):
        return "error"
    return "pass"


def evaluate_case(
    output: str,
    case: Case,
    *,
    parse_mode: str = "strict",
    schema_dir: str | None = None,
    judge_fn: JudgeFn | None = None,
) -> list[CheckResult]:
    """按成本顺序执行一个 case 的所有检查（§3.4）。

    - 简单规则 → ``assert_set`` → ``llm_judge``；
    - 任一 ``required`` 且 ``gate`` 的规则已 ``fail`` 时**短路**，不再调用评委；
    - 未提供 ``judge_fn`` 时，``llm_judge`` 记为 ``error``（评委显式缺失，而非静默通过）。
    """
    ctx = RuleContext(parse_mode=parse_mode, schema_dir=schema_dir)

    simple = [c for c in case.checks if c.base_type not in ("assert_set", "llm_judge")]
    assert_sets = [c for c in case.checks if c.base_type == "assert_set"]
    judges = [c for c in case.checks if c.base_type == "llm_judge"]

    results: list[CheckResult] = []

    for check in simple:
        results.append(evaluate_check(output, check, ctx))
    for check in assert_sets:
        results.append(evaluate_check(output, check, ctx))

    if any(r.gate and r.required and r.status == "fail" for r in results):
        return results  # 短路：评委不被调用

    for check in judges:
        if judge_fn is None:
            results.append(
                CheckResult(
                    type=check.type,
                    status="error",
                    detail="未提供评委（llm_judge 显式缺失）",
                    gate=check.gate,
                    required=check.required,
                )
            )
        else:
            judged = judge_fn(check, output)
            results.append(
                CheckResult(
                    type=check.type,
                    status=judged.status,
                    detail=judged.detail,
                    gate=check.gate,
                    required=check.required,
                )
            )

    return results

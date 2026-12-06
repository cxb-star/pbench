"""Case / Check 数据结构与格式校验（v2 §3.1–§3.3）。

本模块只负责**数据格式**，不做判分：

- ``Case``  = 一条 JSONL 记录；
- ``Check`` = 一个检查项；``assert_set`` 的子检查是嵌套的 ``Check``。

判分语义（三态、取反执行、短路）在 ``checks/rules.py``（T2.2）。本模块保证：

1. ``type`` 语法合法，``not_`` 前缀只允许一层；
2. 每种内置类型只接受自己的参数，必需参数必须给出；
3. ``llm_judge`` 的 ``reference_fields`` / ``criteria`` 变量能解析到当前 case；
4. 至少有一个 ``required`` 且 ``gate`` 的检查，避免“永远通过”的 case。

未知检查类型不在 ``Check`` 层报错，由 ``dataset.load_dataset`` 按注册表拒绝（v2 §2），
这样 T2.2 的规则注册表可以扩展类型。
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Source = Literal["real_user_log", "hand_written", "synthetic"]

_NEGATION_PREFIX = "not_"

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d{4}$")
_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_PATH_RE = re.compile(r"^[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*$")
#: llm_judge 的 criteria 里允许的变量：{{input.xxx}} / {{reference.xxx}}（v2 §5.2.4）
_TEMPLATE_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)\s*\}\}")

#: v2 §3.3 的内置检查类型（不含 not_ 变体）
KNOWN_BASE_TYPES: frozenset[str] = frozenset(
    {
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
        "llm_judge",
    }
)

#: 每种类型接受的参数（通用字段 type/required/gate/weight/metric 不在此列）
_PARAMS_BY_TYPE: dict[str, frozenset[str]] = {
    "json_valid": frozenset(),
    "json_schema": frozenset({"schema_ref"}),
    "field_equals": frozenset({"path", "value"}),
    "field_in": frozenset({"path", "values"}),
    "set_f1": frozenset({"path", "expected", "threshold"}),
    "contains": frozenset({"value"}),
    "contains_all": frozenset({"values"}),
    "contains_any": frozenset({"values"}),
    "icontains": frozenset({"value"}),
    "equals": frozenset({"value", "normalize_unicode"}),
    "regex": frozenset({"pattern"}),
    "length": frozenset({"min", "max"}),
    "assert_set": frozenset({"checks", "threshold"}),
    "llm_judge": frozenset({"criteria", "reference_fields"}),
}

_PARAM_FIELDS: frozenset[str] = frozenset().union(*_PARAMS_BY_TYPE.values())

#: 必须显式给出的参数（用 model_fields_set 判断是否出现，兼容 value=null）
_REQUIRED_PARAMS: dict[str, tuple[str, ...]] = {
    "json_schema": ("schema_ref",),
    "field_equals": ("path", "value"),
    "field_in": ("path", "values"),
    "set_f1": ("path", "expected", "threshold"),
    "contains": ("value",),
    "contains_all": ("values",),
    "contains_any": ("values",),
    "icontains": ("value",),
    "equals": ("value",),
    "regex": ("pattern",),
    "assert_set": ("checks", "threshold"),
    "llm_judge": ("criteria",),
}


def split_check_type(type_name: str) -> tuple[str, bool]:
    """``not_regex`` -> ``("regex", True)``；``regex`` -> ``("regex", False)``。"""
    if type_name.startswith(_NEGATION_PREFIX):
        return type_name[len(_NEGATION_PREFIX) :], True
    return type_name, False


def _resolve_path(root: dict[str, Any], dotted: str) -> bool:
    current: Any = root
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


class Check(BaseModel):
    """一个检查项（v2 §3.2）。"""

    model_config = ConfigDict(extra="forbid")

    type: str
    required: bool = True
    gate: bool = True
    weight: float = Field(default=1.0, gt=0)
    metric: str | None = None

    # —— 各检查类型用到的参数，扁平写法，按 type 校验 ——
    path: str | None = None
    value: Any = None
    values: list[Any] | None = None
    expected: list[Any] | None = None
    threshold: float | None = Field(default=None, ge=0, le=1)
    schema_ref: str | None = None
    pattern: str | None = None
    min: int | None = Field(default=None, ge=0)
    max: int | None = Field(default=None, ge=0)
    normalize_unicode: bool | None = None
    criteria: list[str] | None = None
    reference_fields: list[str] | None = None
    checks: list[Check] | None = None

    @property
    def base_type(self) -> str:
        return split_check_type(self.type)[0]

    @property
    def negated(self) -> bool:
        return split_check_type(self.type)[1]

    @field_validator("type")
    @classmethod
    def _validate_type(cls, value: str) -> str:
        if not _TYPE_RE.fullmatch(value):
            raise ValueError(
                f"检查类型 {value!r} 不合法：只能是小写字母、数字、下划线，且以字母开头"
            )
        base, negated = split_check_type(value)
        if not base:
            raise ValueError("检查类型不能为空（not_ 后面必须跟类型名）")
        if negated and split_check_type(base)[1]:
            raise ValueError(f"检查类型 {value!r} 不支持双重取反")
        return value

    @field_validator("metric")
    @classmethod
    def _validate_metric(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("metric 必须是非空字符串")
        return value

    @model_validator(mode="after")
    def _validate_params(self) -> Check:
        errors: list[str] = []
        base = self.base_type
        provided = self.model_fields_set

        if base in _PARAMS_BY_TYPE:
            allowed = _PARAMS_BY_TYPE[base]
            for name in sorted((provided & _PARAM_FIELDS) - allowed):
                errors.append(f"检查类型 {base!r} 不接受参数 {name!r}")
            for name in _REQUIRED_PARAMS.get(base, ()):
                if name not in provided:
                    errors.append(f"检查类型 {base!r} 缺少参数 {name!r}")

        if self.path is not None and not _PATH_RE.fullmatch(self.path):
            errors.append(f"path {self.path!r} 不合法：只允许点号分隔的字段名")

        if base in {"contains", "icontains"} and self.value is not None:
            if not isinstance(self.value, str):
                errors.append(f"{base} 的 value 必须是字符串")
            elif not self.value:
                errors.append(f"{base} 的 value 不能为空字符串")

        if base in {"contains_all", "contains_any"} and self.values is not None:
            if not self.values:
                errors.append(f"{base} 的 values 不能为空")
            elif any(not isinstance(item, str) or not item for item in self.values):
                errors.append(f"{base} 的 values 必须是非空字符串列表")

        if base == "json_schema" and self.schema_ref is not None and not self.schema_ref.strip():
            errors.append("json_schema 的 schema_ref 不能为空")

        if base == "regex" and self.pattern is not None:
            try:
                re.compile(self.pattern)
            except re.error as exc:
                errors.append(f"正则无法编译: {exc}")

        if base == "length":
            if self.gate and self.min is None and self.max is None:
                errors.append("length 至少需要 min / max 之一（gate=false 的度量检查可省略）")
            if self.min is not None and self.max is not None and self.min > self.max:
                errors.append("length 的 min 不能大于 max")

        if base == "field_in" and self.values is not None and not self.values:
            errors.append("field_in 的 values 不能为空")

        if base == "set_f1" and self.expected is not None and not self.expected:
            errors.append("set_f1 的 expected 不能为空")

        if base == "assert_set" and self.checks is not None:
            if not self.checks:
                errors.append("assert_set 的 checks 不能为空")
            for child in self.checks:
                child_base = child.base_type
                if child_base == "assert_set":
                    errors.append("assert_set 内不允许嵌套 assert_set")
                if child_base == "llm_judge":
                    errors.append(
                        "assert_set 内不允许 llm_judge（§3.4 执行顺序：规则 → assert_set → 评委）"
                    )
                forbidden = child.model_fields_set & {"required", "gate", "metric"}
                if forbidden:
                    errors.append(
                        f"assert_set 子检查不接受参数 {sorted(forbidden)}（由整组阈值决定结论）"
                    )

        if base == "llm_judge":
            if self.criteria is not None:
                if not self.criteria:
                    errors.append("llm_judge 的 criteria 不能为空")
                elif any(not item or not item.strip() for item in self.criteria):
                    errors.append("llm_judge 的 criteria 每一条都必须是非空字符串")
            if self.reference_fields is not None:
                if any(not item or not item.strip() for item in self.reference_fields):
                    errors.append("reference_fields 必须是非空字符串列表")
                if len(set(self.reference_fields)) != len(self.reference_fields):
                    errors.append("reference_fields 有重复项")

        if errors:
            raise ValueError("；".join(errors))
        return self


Check.model_rebuild()


class Case(BaseModel):
    """一条 JSONL 记录（v2 §3.1）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    input: dict[str, Any]
    reference: dict[str, Any] = Field(default_factory=dict)
    tags: list[str]
    difficulty: str | None = None
    source: Source | None = None
    checks: list[Check]

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not _ID_RE.fullmatch(value):
            raise ValueError(f"case id {value!r} 不合法：应为 <前缀>-<四位序号>，如 gr-0012")
        return value

    @field_validator("tags")
    @classmethod
    def _validate_tags(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("tags 不能为空")
        seen: set[str] = set()
        duplicates: set[str] = set()
        for tag in value:
            if not tag.strip():
                raise ValueError("tags 每项必须是非空字符串")
            if tag in seen:
                duplicates.add(tag)
            seen.add(tag)
        if duplicates:
            raise ValueError(f"tags 有重复项: {sorted(duplicates)}")
        return value

    @field_validator("difficulty")
    @classmethod
    def _validate_difficulty(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("difficulty 不能为空字符串")
        return value

    @model_validator(mode="after")
    def _validate_case(self) -> Case:
        errors: list[str] = []

        if not self.checks:
            errors.append("checks 不能为空")
        elif not any(check.required and check.gate for check in self.checks):
            errors.append(
                "case 至少需要一个 required=true 且 gate=true 的检查，否则永远不会失败"
            )

        for check in self.checks:
            if "weight" in check.model_fields_set:
                errors.append(
                    f"检查 {check.type!r} 是顶层检查：weight 只用于 assert_set 子检查"
                )
            if check.base_type == "llm_judge":
                errors.extend(self._validate_judge_links(check))

        if errors:
            raise ValueError("；".join(errors))
        return self

    def _validate_judge_links(self, check: Check) -> list[str]:
        errors: list[str] = []

        for field in check.reference_fields or []:
            if field not in self.reference:
                errors.append(f"reference_fields 引用了不存在的 reference 字段 {field!r}")

        for criterion in check.criteria or []:
            for match in _TEMPLATE_RE.finditer(criterion):
                ref = match.group(1)
                namespace, _, rest = ref.partition(".")
                if namespace not in ("input", "reference") or not rest:
                    errors.append(
                        f"criteria 变量 {{{{ {ref} }}}} 不合法："
                        "只支持 {{input.*}} / {{reference.*}}"
                    )
                    continue
                root = self.input if namespace == "input" else self.reference
                if not _resolve_path(root, rest):
                    errors.append(f"criteria 引用了不存在的变量 {{{{ {ref} }}}}")

        return errors

    def iter_checks(self):
        """遍历顶层检查与 assert_set 子检查（用于类型注册校验）。"""

        def walk(checks: list[Check]):
            for check in checks:
                yield check
                if check.checks:
                    yield from walk(check.checks)

        yield from walk(self.checks)

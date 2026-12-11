"""``pbench.yaml`` 任务配置加载与启动校验（v2 §2）。

- ``load_config``：读取 YAML 并校验结构（pydantic）；
- ``validate_config``：只依赖 ``pbench.yaml`` 本身的启动校验（§2 前三条 + 评委自评）；
- ``validate_dataset``：依赖数据集的启动校验（§2 后两条：类型注册、llm_judge 需配 judge）。

任何校验失败以 :class:`ConfigError` 抛出，对应退出码 1（v2 §6.4）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pbench.checks.rules import registered_types
from pbench.dataset import Dataset
from pbench.schema import Check

_HEADLINE_RE = re.compile(r"(pass_at|pass_hat)_([1-9]\d*)$")


class ConfigError(Exception):
    """配置非法。``messages`` 列出全部问题，对应退出码 1（v2 §6.4）。"""

    def __init__(self, path: Path, messages) -> None:
        self.path = path
        self.messages = list(messages)
        super().__init__(str(self))

    def __str__(self) -> str:
        lines = [f"{self.path}: 配置错误"]
        for message in self.messages:
            lines.append(f"  - {message}")
        return "\n".join(lines)


class SolverConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["prompt", "python"]
    prompt: str | None = None
    llmgw_task: str | None = None
    temperature: float = 0.0
    #: 可选：显式声明 solver 使用的 llmgw group，用于评委自评防护（§2/§5.1）。
    #: 无 llmgw 配置时无法从 llmgw_task 反查 group，故用声明式字段补足。
    group: str | None = None
    entry: str | None = None

    @model_validator(mode="after")
    def _check(self) -> SolverConfig:
        errors: list[str] = []
        if self.type == "prompt" and not self.prompt:
            errors.append("solver.type=prompt 必须给 prompt 路径")
        if self.type == "python" and not self.entry:
            errors.append("solver.type=python 必须给 entry（module:func）")
        if self.temperature < 0:
            errors.append("solver.temperature 不能为负")
        if errors:
            raise ValueError("；".join(errors))
        return self


class EpochsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int = Field(default=1, ge=1)
    min_pass: int = Field(default=1, ge=1)
    must_pass_min_pass: int = Field(default=1, ge=1)


class ParseConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["strict", "lenient_fence"] = "strict"


class JudgeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    panel: list[str] = Field(default_factory=list)
    panel_reducer: Literal["all_pass", "majority"] = "all_pass"
    require_calibrated: bool = True


class GateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    must_pass_regressions: int = Field(default=0, ge=0)
    max_pass_rate_drop: float = Field(default=0.02, ge=0.0, le=1.0)
    max_net_regressions: int = Field(default=3, ge=0)
    min_coverage: float = Field(default=0.95, ge=0.0, le=1.0)
    max_cost_usd: float = Field(default=2.0, ge=0.0)


class DefaultsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checks: list[Check] = Field(default_factory=list)


class TaskConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1)
    dataset: str = Field(min_length=1)
    solver: SolverConfig
    epochs: EpochsConfig = Field(default_factory=EpochsConfig)
    headline: str
    parse: ParseConfig = Field(default_factory=ParseConfig)
    defaults: DefaultsConfig = Field(default_factory=DefaultsConfig)
    judge: JudgeConfig | None = None
    gate: GateConfig = Field(default_factory=GateConfig)
    baseline: str | None = None
    #: 内部字段：CLI 注入「相对路径基准目录」（prompt / judge 提示词 / 数据集解析用），
    #: 用户无需在 pbench.yaml 里写；缺省为配置所在目录。
    base_dir: str = "."

    @field_validator("headline")
    @classmethod
    def _check_headline(cls, value: str) -> str:
        if value in ("case_pass_rate", "sample_pass_rate"):
            return value
        if _HEADLINE_RE.fullmatch(value):
            return value
        raise ValueError(
            "headline 必须是 case_pass_rate | sample_pass_rate | pass_at_<k> | pass_hat_<k>"
        )


def parse_headline(headline: str) -> tuple[str, int | None]:
    """返回 ``(metric, k)``；``case_pass_rate``/``sample_pass_rate`` 的 k 为 None。"""
    if headline in ("case_pass_rate", "sample_pass_rate"):
        return headline, None
    match = _HEADLINE_RE.fullmatch(headline)
    if match:
        return match.group(1), int(match.group(2))
    raise ValueError(f"无效的 headline: {headline!r}")


def _format_validation_error(error: dict) -> str:
    field = ".".join(str(part) for part in error.get("loc", ()))
    message = error.get("msg", "校验失败")
    if message.startswith("Value error, "):
        message = message[len("Value error, ") :]
    return f"{field}: {message}" if field else message


def load_config(path: str | Path) -> TaskConfig:
    """读取并校验 ``pbench.yaml`` 结构；结构错误抛 :class:`ConfigError`。"""
    config_path = Path(path)
    if not config_path.is_file():
        raise ConfigError(config_path, ["配置文件不存在"])

    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(config_path, [f"YAML 解析失败: {exc}"]) from exc

    if not isinstance(raw, dict):
        raise ConfigError(config_path, ["配置必须是 YAML 映射（对象）"])

    try:
        return TaskConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(config_path, [_format_validation_error(e) for e in exc.errors()]) from exc


def _valid_check_types() -> frozenset[str]:
    """运行时能真正评估的类型 = 规则注册表 + llm_judge。"""
    return registered_types() | {"llm_judge"}


def validate_config(config: TaskConfig) -> list[str]:
    """只依赖 ``pbench.yaml`` 本身的启动校验（§2 前三条 + 评委自评）。"""
    errors: list[str] = []

    epochs = config.epochs
    if epochs.min_pass > epochs.n:
        errors.append(f"epochs.min_pass ({epochs.min_pass}) > epochs.n ({epochs.n})")
    if epochs.must_pass_min_pass > epochs.n:
        errors.append(
            f"epochs.must_pass_min_pass ({epochs.must_pass_min_pass}) > epochs.n ({epochs.n})"
        )

    _metric, k = parse_headline(config.headline)
    if k is not None and k > epochs.n:
        errors.append(f"headline {config.headline!r} 的 k={k} > epochs.n={epochs.n}")

    if config.judge is not None and config.solver.group is not None:
        if config.judge.group == config.solver.group:
            errors.append(
                f"judge.group ({config.judge.group!r}) 不能等于 solver.group（评委不能自评）"
            )

    return errors


def validate_dataset(config: TaskConfig, dataset: Dataset) -> list[str]:
    """依赖数据集的启动校验（§2 后两条）。"""
    errors: list[str] = []
    valid_types = _valid_check_types()

    for case in dataset:
        for check in case.iter_checks():
            if check.base_type not in valid_types:
                errors.append(f"case {case.id}: 检查类型 {check.type!r} 未注册")

    for check in config.defaults.checks:
        if check.base_type not in valid_types:
            errors.append(f"defaults: 检查类型 {check.type!r} 未注册")

    uses_judge = any(
        check.base_type == "llm_judge" for case in dataset for check in case.iter_checks()
    )
    uses_judge = uses_judge or any(
        check.base_type == "llm_judge" for check in config.defaults.checks
    )

    if uses_judge and config.judge is None:
        errors.append("数据集使用了 llm_judge，但未配置 judge 段（评委必须显式配置，无默认值）")

    return errors


def validate(config: TaskConfig, dataset: Dataset | None = None) -> list[str]:
    """组合全部启动校验，返回问题列表（空 = 通过）。"""
    errors = list(validate_config(config))
    if dataset is not None:
        errors.extend(validate_dataset(config, dataset))
    return errors

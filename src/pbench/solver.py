"""Solver：被测对象怎么产出输出（v2 §2、§8.1）。

两种 ``solver.type``：

- ``prompt``：把 prompt 模板里的 ``{{input.xxx}}`` 渲染成消息，经项目1 网关
  （``llmgw.Gateway``）生成；``llmgw_task`` 决定路由，缓存规则见 :mod:`pbench.runner`（§7.1）。
- ``python``：加载 ``entry``（``module:func`` 或本地路径）并调用，签名
  ``run(input: dict, ctx: RunnerContext) -> str | dict``；结果 dict 序列化为
  紧凑 JSON 字符串，作为输出的文本形式。

本模块只做「一次输出」的产出；并发、缓存、预算与续跑在 :mod:`pbench.runner`。
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pbench.schema import Case

try:  # llmgw 是运行时依赖；缺失时仍允许 import 本模块（python solver 不需要它）
    from llmgw.models import Message
except ModuleNotFoundError:  # pragma: no cover
    Message = None  # type: ignore[assignment]


class SolverError(Exception):
    """solver 执行失败（网关全挂、python 入口异常等）。样本记 ``error``。"""


#: prompt 模板里的变量：``{{input.xxx}}`` / ``{{reference.xxx}}``（§5.2.4 同款）
_VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)\s*\}\}")


def _resolve_var(root: Mapping[str, Any], dotted: str) -> Any:
    current: Any = root
    for part in dotted.split("."):
        if not isinstance(current, Mapping) or part not in current:
            raise KeyError(dotted)
        current = current[part]
    return current


def _json_text(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def render_template(text: str, case: Case) -> str:
    """渲染 ``{{input.xxx}}`` / ``{{reference.xxx}}``；变量缺失或路径不存在 → 原样保留。"""

    def _sub(match: re.Match[str]) -> str:
        ref = match.group(1)
        namespace, _, rest = ref.partition(".")
        if namespace not in ("input", "reference") or not rest:
            return match.group(0)
        root = case.input if namespace == "input" else case.reference
        try:
            return _json_text(_resolve_var(root, rest))
        except KeyError:
            return match.group(0)

    return _VAR_RE.sub(_sub, text)


def _load_python_entry(entry: str, base_dir: str | Path) -> Any:
    """加载 ``module:func``（sys.path / cwd 可导入）或本地路径里的函数。"""
    if ":" not in entry:
        raise ValueError(
            f"python entry 需为 module:func 或本地路径（如 solve.py:run），实际 {entry!r}"
        )
    module_part, _, func_name = entry.partition(":")

    # 1) 作为 Python 模块导入（sys.path / cwd 可导入）
    try:
        module = importlib.import_module(module_part)
        func = getattr(module, func_name, None)
        if func is None:
            raise SolverError(f"python entry {entry!r} 里找不到函数 {func_name!r}")
        return func
    except ImportError:
        pass

    # 2) 作为本地路径加载
    candidate = Path(base_dir) / (module_part.replace(".", "/") + ".py")
    if not candidate.is_file():
        raise SolverError(
            f"python entry {entry!r} 无法导入为模块，也找不到本地文件 {candidate}"
        )
    spec = importlib.util.spec_from_file_location(f"_pbench_solver_{func_name}", candidate)
    if spec is None or spec.loader is None:
        raise SolverError(f"python entry 无法加载: {candidate}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:  # noqa: BLE001 - 入口代码异常统一归 SolverError
        raise SolverError(f"python 入口 {candidate} 执行出错: {exc}") from exc
    func = getattr(module, func_name, None)
    if func is None:
        raise SolverError(f"python entry {entry!r} 里找不到函数 {func_name!r}")
    return func


class PythonSolver:
    """``type: python``：调用用户代码，不经过网关（无生成成本记录）。"""

    type = "python"

    def __init__(self, entry: str, base_dir: str | Path) -> None:
        self.entry = entry
        self.base_dir = base_dir
        self._func = _load_python_entry(entry, base_dir)

    def run(self, case: Case, ctx: Any) -> str:
        try:
            result = self._func(case.input, ctx)
        except SolverError:
            raise
        except Exception as exc:  # noqa: BLE001 - 用户代码异常统一归 SolverError
            raise SolverError(f"python solver 执行出错: {exc!r}") from exc
        return result if isinstance(result, str) else _json_text(result)


class PromptSolver:
    """``type: prompt``：模板渲染 + 经网关生成。``gateway`` 为 None 表示纯 python 任务。"""

    type = "prompt"

    def __init__(
        self, prompt_text: str, llmgw_task: str | None, temperature: float, gateway: Any
    ) -> None:
        self.prompt_text = prompt_text
        self.llmgw_task = llmgw_task
        self.temperature = temperature
        self.gateway = gateway

    def messages(self, case: Case) -> list:
        user = render_template(self.prompt_text, case)
        if Message is None:
            return [{"role": "user", "content": user}]
        return [Message(role="user", content=user)]

    def run(self, case: Case, ctx: Any) -> str:
        if self.gateway is None:
            raise SolverError("solver.type=prompt 需要网关（python 任务应使用 type: python）")
        if Message is None:  # pragma: no cover
            raise SolverError("网关消息构造需要安装 llmgw（type: prompt 的被测对象走网关生成）")
        task = self.llmgw_task or "default"
        req = _build_request(task, self.messages(case), self.temperature)
        try:
            resp = self.gateway.chat(req)
        except Exception as exc:
            raise SolverError(f"网关生成失败: {exc}") from exc
        text = unicodedata.normalize("NFC", resp.text)
        return text if isinstance(text, str) else _json_text(text)


def _build_request(task: str, messages: list, temperature: float) -> Any:
    """构造网关请求；llmgw 不可用时退化为 duck-typing 消息（纯离线单测）。"""
    if Message is None:  # pragma: no cover
        raise SolverError("网关请求构造需要安装 llmgw（type: prompt 的被测对象走网关生成）")
    try:
        from llmgw.models import ChatRequest

        return ChatRequest(task=task, messages=messages, temperature=temperature)
    except ModuleNotFoundError:  # pragma: no cover
        return types.SimpleNamespace(task=task, messages=messages, temperature=temperature)


def build_solver(config, base_dir: str | Path, gateway: Any) -> PromptSolver | PythonSolver:
    """按 ``config.solver`` 构造 solver；prompt 文件缺失抛 :class:`SolverError`。"""
    solver_cfg = config.solver
    if solver_cfg.type == "prompt":
        prompt_path = Path(base_dir) / (solver_cfg.prompt or "")
        if not prompt_path.is_file():
            raise SolverError(f"solver.prompt 文件不存在: {prompt_path}")
        return PromptSolver(
            prompt_text=prompt_path.read_text(encoding="utf-8"),
            llmgw_task=solver_cfg.llmgw_task,
            temperature=solver_cfg.temperature,
            gateway=gateway,
        )
    if solver_cfg.entry:
        return PythonSolver(entry=solver_cfg.entry, base_dir=base_dir)
    raise SolverError("solver.type=python 必须给 entry（module:func）")

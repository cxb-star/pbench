"""solver.py 的模板渲染与 python 入口测试（T2.4）。

依据：项目2-pbench设计-v2.md §2（solver 两种类型）、§5.2.4（criteria 变量同款渲染）。
网关调用在 :mod:`tests.test_runner` 用假网关覆盖。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pbench.schema import Case
from pbench.solver import (
    PromptSolver,
    PythonSolver,
    SolverError,
    build_solver,
    render_template,
)


def case(**overrides) -> Case:
    base = {
        "id": "gr-0001",
        "input": {"jd_title": "后端工程师", "skills": ["Python", "SQL"]},
        "reference": {"correct": "Python"},
        "tags": ["backend"],
        "checks": [{"type": "contains", "value": "Python"}],
    }
    base.update(overrides)
    return Case.model_validate(base)


# ---------------------------------------------------------------- 模板渲染


def test_render_input_variables() -> None:
    c = case()
    out = render_template("岗位是 {{input.jd_title}}，技能 {{input.skills}}", c)
    assert "后端工程师" in out
    assert '"Python"' in out  # 列表序列化为紧凑 JSON


def test_render_reference_variables() -> None:
    c = case()
    out = render_template("标准答案 {{reference.correct}}", c)
    assert "标准答案 Python" in out


def test_unknown_var_kept_verbatim() -> None:
    c = case()
    out = render_template("缺失 {{input.nope}} 与坏命名空间 {{x.y}}", c)
    assert "{{input.nope}}" in out
    assert "{{x.y}}" in out


def test_render_plain_string_passthrough() -> None:
    c = case()
    assert render_template("没有变量", c) == "没有变量"


# ---------------------------------------------------------------- python solver


@pytest.fixture()
def solve_module(tmp_path: Path) -> Path:
    src = tmp_path / "solve.py"
    src.write_text(
        "def run(inp, ctx):\n"
        '    return {"answer": inp["jd_title"], "n": len(inp["skills"])}\n',
        encoding="utf-8",
    )
    return src


def test_python_solver_dict_output_serialized(solve_module: Path) -> None:
    solver = PythonSolver(entry="solve:run", base_dir=solve_module.parent)
    c = case()
    out = solver.run(c, None)
    assert out.startswith("{")
    import json as _json

    parsed = _json.loads(out)
    assert parsed == {"answer": "后端工程师", "n": 2}


def test_python_solver_missing_entry() -> None:
    with pytest.raises(SolverError):
        PythonSolver(entry="no_such_module_xyz:run", base_dir=Path.cwd())


def test_python_solver_missing_func(tmp_path: Path) -> None:
    (tmp_path / "emptymod.py").write_text("def other():\n    return 1\n", encoding="utf-8")
    with pytest.raises(SolverError):
        PythonSolver(entry="emptymod:run", base_dir=tmp_path)


# ---------------------------------------------------------------- build_solver


class _FakeConfig:
    class _Solver:
        type = "prompt"
        prompt = "p.md"
        llmgw_task = "greeting_gen"
        temperature = 0.7
        group = None
        entry = None

    class _E:
        n = 1
        min_pass = 1
        must_pass_min_pass = 1

    class _P:
        mode = "strict"

    class _G:
        max_cost_usd = 0.0

    def __init__(self) -> None:
        self.task = "greeting_gen"
        self.solver = self._Solver()
        self.epochs = self._E()
        self.parse = self._P()
        self.judge = None
        self.gate = self._G()


def test_build_prompt_solver_missing_prompt(tmp_path: Path) -> None:
    cfg = _FakeConfig()
    cfg.solver.prompt = "nope.md"
    with pytest.raises(SolverError):
        build_solver(cfg, tmp_path, gateway=None)


def test_build_prompt_solver_ok(tmp_path: Path) -> None:
    cfg = _FakeConfig()
    (tmp_path / "p.md").write_text("hi {{input.jd_title}}", encoding="utf-8")
    solver = build_solver(cfg, tmp_path, gateway=None)
    assert isinstance(solver, PromptSolver)
    assert solver.temperature == 0.7


def test_build_python_solver_requires_entry(tmp_path: Path) -> None:
    cfg = _FakeConfig()
    cfg.solver.type = "python"
    with pytest.raises(SolverError):
        build_solver(cfg, tmp_path, gateway=None)


def test_prompt_solver_without_gateway_errors() -> None:
    solver = PromptSolver("hi", "t", 0.0, gateway=None)
    c = case()
    with pytest.raises(SolverError):
        solver.run(c, None)

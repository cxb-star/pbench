"""run_cli.py（阶段 A：``pbench run``）测试。全部用假网关，不联网不花钱。

门 A 验收：
- 用现有数据集 + fake solver 跑完一次，得到 case 通过率与失败清单（产物三件套齐全）；
- ``--dry-run`` 在配置 / 数据错误时给出可定位报错，且不调模型；
- 超预算时保留结果并 ``exit_code = 1``。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pbench.checks.rules import JudgeOutput
from pbench.dataset import DatasetError
from pbench.run_cli import DryRunReport, GatewayUnavailable, RunReport, run
from pbench.runner import ResumeConflict

# ---------------------------------------------------------------- 测试桩


def _write_dataset(path: Path, n_cases: int = 3, with_must_pass: bool = False) -> Path:
    """写一个合法 Case 格式（``gr-000X``）数据集：要求输出含 "Python"。"""
    rows = []
    for i in range(1, n_cases + 1):
        tags = ["backend", "must_pass"] if (with_must_pass and i == 1) else ["backend"]
        rows.append(
            {
                "id": f"gr-{i:04d}",
                "input": {"jd_title": "后端工程师"},
                "tags": tags,
                "checks": [{"type": "contains", "value": "Python"}],
            }
        )
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return path


def _write_config(
    path: Path,
    dataset: str,
    *,
    solver_type: str = "prompt",
    headline: str = "case_pass_rate",
    min_pass: int = 1,
    max_cost_usd: float = 0.0,
    use_judge: bool = False,
) -> Path:
    solver: dict = {"type": solver_type, "temperature": 0.0}
    if solver_type == "prompt":
        solver["prompt"] = "prompt.txt"
        # 写一个真实存在的 prompt 文件（build_solver 要求）
        (path.parent / "prompt.txt").write_text("回答: Python 工程师", encoding="utf-8")
    else:
        solver["entry"] = "solve:run"  # module:func，module 名对应本地 solve.py
        (path.parent / "solve.py").write_text(
            "def run(inp, ctx):\n    return 'Python 工程师'\n", encoding="utf-8"
        )
    cfg = {
        "task": "gr_regression",
        "dataset": dataset,
        "solver": solver,
        "epochs": {"n": 2, "min_pass": min_pass},
        "headline": headline,
        "gate": {"max_cost_usd": max_cost_usd},
    }
    if use_judge:
        cfg["judge"] = {"group": "judge_grp", "prompt": "judge_prompt.txt"}
        (path.parent / "judge_prompt.txt").write_text("评一下", encoding="utf-8")
    path.write_text(_yaml_dump(cfg), encoding="utf-8")
    return path


def _yaml_dump(cfg: dict) -> str:
    import yaml

    return yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False)


class FakeGateway:
    """返回一个含 "Python" 的输出，使规则判 pass；可选注入不含 "Python" 的输出制造 fail。"""

    def __init__(self, text: str = "Python 工程师", cost_usd: float = 0.0) -> None:
        self.text = text
        self.cost_usd = cost_usd
        self.calls = 0

    def chat(self, req) -> SimpleNamespace:
        self.calls += 1
        attempt = SimpleNamespace(ok=True, cost_usd=self.cost_usd, cost_status="ok",
                                  group="gen", deployment_id="gen-a")
        usage = SimpleNamespace(input_tokens=5, output_tokens=5, total_input_tokens=5,
                                cache_read_tokens=0, cache_write_tokens=0)
        return SimpleNamespace(
            text=self.text,
            usage=usage,
            attempts=[attempt],
            final_group="gen",
            final_deployment_id="gen-a",
            latency_ms=10,
            cost_usd=self.cost_usd,
        )


def passing_judge(check, output: str) -> JudgeOutput:
    return JudgeOutput(status="pass", detail="ok")


# ---------------------------------------------------------------- 正常跑完（fake solver，pass）


def test_run_produces_all_artifacts(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl")
    _write_dataset(tmp_path / "data.jsonl")
    gateway = FakeGateway(text="Python 工程师")

    report = run(cfg, gateway=gateway, runs_root=tmp_path / "runs")

    assert isinstance(report, RunReport)
    assert report.run_id
    run_dir = tmp_path / "runs" / report.run_id
    # 三个产物都在
    assert (run_dir / "config.json").is_file()
    assert (run_dir / "results.jsonl").is_file()
    assert (run_dir / "summary.json").is_file()
    assert (run_dir / "failures.json").is_file()
    # 3 case × n=2 = 6 样本，全 pass
    assert report.total_samples == 6
    assert report.case_pass_rate == 1.0
    assert report.error_samples == 0
    assert report.exit_code == 0
    # failures.json 为空
    failures = json.loads((run_dir / "failures.json").read_text(encoding="utf-8"))
    assert failures["failures"] == []


def test_run_failing_output_reports_failures(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl")
    _write_dataset(tmp_path / "data.jsonl")
    gateway = FakeGateway(text="Java 工程师")  # 不含 "Python" → fail

    report = run(cfg, gateway=gateway, runs_root=tmp_path / "runs")

    assert report.case_pass_rate == 0.0
    assert report.total_samples == 6
    failures_path = tmp_path / "runs" / report.run_id / "failures.json"
    failures = json.loads(failures_path.read_text(encoding="utf-8"))
    assert len(failures["failures"]) == 6  # 全部 fail
    # 网关真调了 6 次
    assert gateway.calls == 6


def test_run_python_solver_no_gateway(tmp_path: Path) -> None:
    """type: python 不需要网关。"""
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl", solver_type="python")
    _write_dataset(tmp_path / "data.jsonl")

    report = run(cfg, gateway=None, runs_root=tmp_path / "runs")  # python solver 不碰 gateway

    assert report.case_pass_rate == 1.0
    assert report.total_samples == 6


# ---------------------------------------------------------------- dry-run


def test_dry_run_no_calls_no_artifacts(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl")
    _write_dataset(tmp_path / "data.jsonl")
    gateway = FakeGateway()

    report = run(cfg, dry_run=True, gateway=gateway, runs_root=tmp_path / "runs")

    assert isinstance(report, DryRunReport)
    assert report.ok is True
    assert report.n_cases == 3
    assert report.uses_judge is False
    assert report.judge_configured is False
    # 没调模型、没落盘
    assert gateway.calls == 0
    assert not (tmp_path / "runs").exists()


def test_dry_run_flags_judge_required_but_unconfigured(tmp_path: Path) -> None:
    """数据集配置了 judge 段（但本数据集没用 llm_judge check）→ dry-run 标记 judge 已配。

    dry-run 只校验结构，不报「配了 judge 却没用上」，也不报错。
    """
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl", use_judge=True)
    _write_dataset(tmp_path / "data.jsonl")

    report = run(cfg, dry_run=True, gateway=FakeGateway(), runs_root=tmp_path / "runs")
    assert isinstance(report, DryRunReport)
    assert report.uses_judge is False  # 这条数据集没 llm_judge check
    assert report.judge_configured is True


# ---------------------------------------------------------------- 错误 → 退出码 1


def test_config_error_missing_dataset(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path / "pbench.yaml", "nope.jsonl")  # 数据集不存在

    with pytest.raises(DatasetError):
        run(cfg, gateway=FakeGateway(), runs_root=tmp_path / "runs")


def test_dataset_bad_case_id(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl")
    # 写一条 id 不合法（缺四位序号）
    (tmp_path / "data.jsonl").write_text(
        json.dumps({"id": "bad", "input": {}, "tags": ["t"],
                    "checks": [{"type": "contains", "value": "x"}]}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(DatasetError):
        run(cfg, gateway=FakeGateway(), runs_root=tmp_path / "runs")


def test_prompt_solver_without_gateway_raises(tmp_path: Path) -> None:
    """prompt solver 且 llmgw 不可用（未装 / 无 llmgw.yaml）→ GatewayUnavailable。"""
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl", solver_type="prompt")
    _write_dataset(tmp_path / "data.jsonl")

    # gateway=None 且 type=prompt → 走 build_gateway；测试 venv 装了 llmgw 但没有 llmgw.yaml
    with pytest.raises(GatewayUnavailable):
        run(cfg, gateway=None, runs_root=tmp_path / "runs")


def test_resume_conflict_on_config_change(tmp_path: Path) -> None:
    """--resume 时配置哈希与上次不一致 → 拒绝续跑（§7.3）。"""
    _write_dataset(tmp_path / "data.jsonl")
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl", min_pass=1)
    gateway = FakeGateway(text="Python 工程师")

    # 第一次跑（min_pass=1），记录其 config_hash
    r1 = run(cfg, gateway=gateway, runs_root=tmp_path / "runs")
    results1 = tmp_path / "runs" / r1.run_id / "results.jsonl"
    resume_rows = [
        json.loads(line) for line in results1.read_text(encoding="utf-8").splitlines() if line
    ]
    for row in resume_rows:
        row["config_hash"] = r1.config_hash  # 上次运行的哈希

    # 改了配置（min_pass 1→2 → config_hash 不同），用旧 results 续跑 → 拒绝
    cfg2 = _write_config(tmp_path / "pbench.yaml", "data.jsonl", min_pass=2)
    with pytest.raises(ResumeConflict):
        run(cfg2, resume_from=_resume_file(tmp_path, resume_rows), gateway=gateway,
            runs_root=tmp_path / "runs")


def _resume_file(tmp_path: Path, rows: list[dict]) -> Path:
    p = tmp_path / "resume.jsonl"
    p.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    return p


# ---------------------------------------------------------------- 预算熔断


def test_budget_fuse_keeps_results_exit_1(tmp_path: Path) -> None:
    """超预算：停新调用、保留已完成、exit_code=1、结果保留。"""
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl", max_cost_usd=2.0)
    _write_dataset(tmp_path / "data.jsonl")  # 3 case × n=2 = 6 样本
    # 每样本 1.0 USD，预算 2.0 → batch_size=1 让熔断在样本间触发，约 2~3 个后停
    gateway = FakeGateway(text="Python 工程师", cost_usd=1.0)

    report = run(cfg, gateway=gateway, runs_root=tmp_path / "runs", batch_size=1)

    assert isinstance(report, RunReport)
    assert report.budget_hit is True
    assert report.exit_code == 1
    assert report.total_samples < 6  # 没跑满
    assert len(report.missing) > 0
    # 结果仍保留（results.jsonl 有内容）
    run_dir = tmp_path / "runs" / report.run_id
    result_text = (run_dir / "results.jsonl").read_text(encoding="utf-8")
    result_rows = [line for line in result_text.splitlines() if line]
    assert len(result_rows) == report.total_samples > 0


def test_cli_max_cost_usd_overrides(tmp_path: Path) -> None:
    """--max-cost-usd 可临时收紧预算（比 yaml 里的更小 → 更早熔断）。"""
    cfg = _write_config(tmp_path / "pbench.yaml", "data.jsonl", max_cost_usd=0.0)  # yaml 不限制
    _write_dataset(tmp_path / "data.jsonl")
    gateway = FakeGateway(text="Python 工程师", cost_usd=1.0)

    # CLI 收紧到 1.0 → 跑 1 个样本就熔断
    report = run(cfg, gateway=gateway, max_cost_usd=1.0, runs_root=tmp_path / "runs",
                 batch_size=1)
    assert report.budget_hit is True
    assert report.total_samples == 1

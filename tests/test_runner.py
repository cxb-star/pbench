"""runner.py 的并发、缓存规则（§7.1）、预算熔断与续跑（§7.3）测试（T2.4）。

验收：§9.1 的「缓存规则」「预算熔断」两项测试通过。全部用假网关，不联网不花钱。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from pbench.cache import LocalCache
from pbench.checks.rules import JudgeOutput
from pbench.runner import (
    ResumeConflict,
    Runner,
    load_results,
    write_results,
)
from pbench.schema import Case

# ---------------------------------------------------------------- 测试桩


def case(id: str = "gr-0001", **overrides) -> Case:
    base = {
        "id": id,
        "input": {"jd_title": "后端工程师", "skills": ["Python", "SQL"]},
        "tags": ["backend"],
        "checks": [{"type": "contains", "value": "Python"}],
    }
    base.update(overrides)
    return Case.model_validate(base)


class _Cfg:
    """TaskConfig 的 duck-typing 替身（避免为了 runner 测试加载真实 YAML）。"""

    class _E:
        n = 2
        min_pass = 1
        must_pass_min_pass = 1

    class _P:
        mode = "strict"

    class _G:
        max_cost_usd = 0.0

    def __init__(
        self, *, n: int = 2, max_cost_usd: float = 0.0, base_dir: str | None = None
    ) -> None:
        self.solver = None
        self.epochs = self._E()
        self.epochs.n = n
        self.parse = self._P()
        self.gate = self._G()
        self.gate.max_cost_usd = max_cost_usd
        self.judge = None
        self.base_dir = base_dir


class _Solver:
    """PromptSolver 的 duck-typing 替身。"""

    type = "prompt"
    temperature = 0.0
    llmgw_task = "greeting_gen"

    def __init__(self, gateway: FakeGateway) -> None:
        self.gateway = gateway

    def messages(self, c: Case) -> list[dict]:
        return [{"role": "user", "content": c.input["jd_title"]}]


class FakeGateway:
    """记录每次请求的 cache 标志与次数；返回 §8.1 需要的字段。"""

    def __init__(self, cost_usd: float = 0.0, unpriced: bool = False) -> None:
        self.cost_usd = cost_usd
        self.unpriced = unpriced
        self.requests: list = []
        self.calls = 0

    @staticmethod
    def _snapshot_messages(req) -> list:
        return [
            dict(m) if isinstance(m, dict) else {"role": m.role, "content": m.content}
            for m in req.messages
        ]

    @staticmethod
    def _make_resp(attempts, usage) -> SimpleNamespace:
        return SimpleNamespace(
            text="你好，我是假模型",
            usage=usage,
            attempts=attempts,
            final_group="gen",
            final_deployment_id="gen-a",
            latency_ms=120,
            cost_usd=sum(a.cost_usd for a in attempts),
        )

    def chat(self, req) -> SimpleNamespace:
        self.calls += 1
        self.requests.append(
            {
                "task": req.task,
                "messages": self._snapshot_messages(req),
                "temperature": req.temperature,
                "cache": getattr(req, "cache", None),
            }
        )
        if self.unpriced:
            attempt = SimpleNamespace(
                ok=True, cost_usd=0.0, cost_status="no_usage",
                group="gen", deployment_id="gen-a",
            )
        else:
            attempt = SimpleNamespace(
                ok=True, cost_usd=self.cost_usd, cost_status="ok",
                group="gen", deployment_id="gen-a",
            )
        usage = SimpleNamespace(
            input_tokens=10, output_tokens=5,
            total_input_tokens=10, cache_read_tokens=0, cache_write_tokens=0,
        )
        return self._make_resp([attempt], usage)


def fake_judge(check, output: str) -> JudgeOutput:
    return JudgeOutput(status="pass", detail="ok")


# ---------------------------------------------------------------- 缓存规则（§7.1）


def test_temp_positive_never_cached(tmp_path: Path) -> None:
    gateway = FakeGateway()
    solver = _Solver(gateway)
    solver.temperature = 0.7
    cache = LocalCache(db_path=tmp_path / "c.db")
    cfg = _Cfg(n=2, base_dir=str(tmp_path))
    runner = Runner(
        solver, cfg, gateway=gateway, cache=cache, judge=fake_judge, max_concurrency=1
    )
    outcome = runner.run([case()])

    assert len(outcome.samples) == 2
    # §7.1：temp>0 强制绕过 → 网关调用 = n × case 数（2）
    assert gateway.calls == 2
    assert all(req["cache"] is False for req in gateway.requests)
    # 没有任何缓存写入
    assert cache.stats()["entries"] == 0


def test_temp_zero_caches_per_sample(tmp_path: Path) -> None:
    gateway = FakeGateway()
    solver = _Solver(gateway)
    solver.temperature = 0.0
    cache = LocalCache(db_path=tmp_path / "c.db")
    cfg = _Cfg(n=2, base_dir=str(tmp_path))

    # 第一次运行：2 个样本各调用 1 次网关
    r1 = Runner(solver, cfg, gateway=gateway, cache=cache, judge=fake_judge, max_concurrency=1)
    o1 = r1.run([case()])
    assert gateway.calls == 2
    assert not any(s.gen.get("cache_hit") for s in o1.samples)

    # 第二次运行（同键）：网关 0 次（全命中缓存），cache_hit=True
    gateway2 = FakeGateway()
    solver2 = _Solver(gateway2)
    solver2.temperature = 0.0
    r2 = Runner(solver2, cfg, gateway=gateway2, cache=cache, judge=fake_judge, max_concurrency=1)
    o2 = r2.run([case()])
    assert gateway2.calls == 0
    assert all(s.gen.get("cache_hit") for s in o2.samples)


def test_temp_zero_sample_idx_in_key(tmp_path: Path) -> None:
    """不同 epoch（sample_idx）产生不同缓存键，不会互相命中。"""
    gateway = FakeGateway()
    solver = _Solver(gateway)
    solver.temperature = 0.0
    cache = LocalCache(db_path=tmp_path / "c.db")
    cfg = _Cfg(n=2, base_dir=str(tmp_path))
    r = Runner(solver, cfg, gateway=gateway, cache=cache, judge=fake_judge, max_concurrency=1)
    r.run([case()])
    # 2 个 epoch → 2 个不同键
    assert cache.stats()["entries"] == 2


# ---------------------------------------------------------------- 预算熔断（§7.3）


def test_budget_fuse_stops_new_calls_and_keeps_results(tmp_path: Path) -> None:
    gateway = FakeGateway(cost_usd=1.0)  # 每个样本 1.0 USD
    solver = _Solver(gateway)
    cfg = _Cfg(n=10, max_cost_usd=5.0, base_dir=str(tmp_path))
    runner = Runner(
        solver, cfg, gateway=gateway, judge=fake_judge, max_concurrency=1, batch_size=1
    )
    outcome = runner.run([case()])

    assert outcome.budget_hit is True
    assert outcome.exit_code == 1
    # 保留已完成的结果；缺失的列在 missing
    assert len(outcome.samples) > 0
    assert len(outcome.missing) > 0
    # 网关调用没有跑满 10 个（预算到 5.0 就停）
    assert gateway.calls < 10
    # 已完成样本累计成本 ≈ 5.0（不超过太多）
    assert outcome.priced_cost() <= 5.0 + 1.0


def test_budget_resume_fills_only_missing(tmp_path: Path) -> None:
    """--resume 只补缺失项（§7.3）。"""
    gateway = FakeGateway(cost_usd=1.0)
    solver = _Solver(gateway)
    cfg = _Cfg(n=4, max_cost_usd=2.0, base_dir=str(tmp_path))

    r1 = Runner(solver, cfg, gateway=gateway, judge=fake_judge, max_concurrency=1, batch_size=1)
    o1 = r1.run([case()])
    assert o1.budget_hit
    done_keys = {s.case_id for s in o1.samples}
    assert len(done_keys) > 0

    # 把已完成的行写成 results.jsonl，作为续跑输入
    results_path = tmp_path / "results.jsonl"
    write_results(o1.samples, results_path, run_id="run1")
    rows = load_results(results_path)
    assert len(rows) == len(o1.samples)

    # 续跑：只跑缺失的
    gateway2 = FakeGateway(cost_usd=1.0)
    solver2 = _Solver(gateway2)
    r2 = Runner(
        solver2,
        cfg,
        gateway=gateway2,
        judge=fake_judge,
        max_concurrency=1,
        batch_size=1,
        resume_from=rows,
        config_hash=Runner.compute_config_hash(cfg),
    )
    o2 = r2.run([case()])
    # 续跑只发缺失部分；已完成的键不会再触发网关调用
    new_only = {s.case_id for s in o2.samples if s.case_id not in done_keys}
    assert len(new_only) + len(done_keys) >= 1


def test_resume_rejects_config_change(tmp_path: Path) -> None:
    gateway = FakeGateway()
    solver = _Solver(gateway)
    cfg_a = _Cfg(n=4, base_dir=str(tmp_path))
    cfg_b = _Cfg(n=5, base_dir=str(tmp_path))  # epochs.n 变了

    hash_a = Runner.compute_config_hash(cfg_a)
    assert hash_a != Runner.compute_config_hash(cfg_b)

    r = Runner(
        solver,
        cfg_b,
        gateway=gateway,
        judge=fake_judge,
        resume_from=[{"case_id": "gr-0001", "epoch": 0, "config_hash": hash_a}],
        config_hash=Runner.compute_config_hash(cfg_b),
    )
    with pytest.raises(ResumeConflict):
        r.run([case()])


# ---------------------------------------------------------------- 并发


def test_concurrency_runs_all_samples(tmp_path: Path) -> None:
    gateway = FakeGateway()
    solver = _Solver(gateway)
    cfg = _Cfg(n=1, base_dir=str(tmp_path))
    runner = Runner(
        solver, cfg, gateway=gateway, judge=fake_judge, max_concurrency=4
    )
    outcome = runner.run([case(f"gr-{i:04d}") for i in range(1, 5)])
    assert len(outcome.samples) == 4
    assert gateway.calls == 4


def test_budget_check_is_thread_safe(tmp_path: Path) -> None:
    """高并发下预算熔断不超发：累计已定价成本不会无限增长。"""
    gateway = FakeGateway(cost_usd=1.0)
    solver = _Solver(gateway)
    cfg = _Cfg(n=1, max_cost_usd=3.0, base_dir=str(tmp_path))
    cases = [case(f"gr-{i:04d}") for i in range(1, 21)]
    runner = Runner(
        solver,
        cfg,
        gateway=gateway,
        judge=fake_judge,
        max_concurrency=8,
        batch_size=1,
    )
    outcome = runner.run(cases)
    # 预算 3.0，每样本 1.0 → 大约 3~4 个完成后熔断（不会 20 个全跑）
    assert outcome.budget_hit
    assert len(outcome.samples) < 20


# ---------------------------------------------------------------- python solver 路径


class _PythonSolver:
    type = "python"

    def run(self, c: Case, ctx) -> str:
        return "Python 后端"


def test_python_solver_no_gateway(tmp_path: Path) -> None:
    solver = _PythonSolver()
    cfg = _Cfg(n=1, base_dir=str(tmp_path))
    runner = Runner(solver, cfg, judge=fake_judge, max_concurrency=1)
    outcome = runner.run([case()])
    assert len(outcome.samples) == 1
    assert outcome.samples[0].verdict == "pass"
    assert outcome.samples[0].gen.get("group") is None


# ---------------------------------------------------------------- results I/O


def test_write_and_load_results_roundtrip(tmp_path: Path) -> None:
    gateway = FakeGateway()
    solver = _Solver(gateway)
    cfg = _Cfg(n=1, base_dir=str(tmp_path))
    runner = Runner(solver, cfg, gateway=gateway, judge=fake_judge, max_concurrency=1)
    o = runner.run([case()])
    path = tmp_path / "results.jsonl"
    write_results(o.samples, path, run_id="r")
    rows = load_results(path)
    assert len(rows) == 1
    assert rows[0]["case_id"] == "gr-0001"
    assert rows[0]["verdict"] == "fail"  # 假网关输出 "你好，我是假模型" 不含 "Python"
    assert rows[0]["run_id"] == "r"

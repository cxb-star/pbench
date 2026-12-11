"""``pbench run`` 的编排：读配置 → 校验 → 加载数据集 → 采样 n 次 → 调 solver → 聚合 → 落盘。

``runner`` 已实现并发 / 生成缓存（§7.1）/ 预算熔断 / 续跑（§7.3），本模块只做
「把它们串成一条命令」，不重写那些逻辑：

- gateway 可注入（测试用假网关，不联网不花钱）；缺省经 llmgw 真实接线。
- 产物写 ``runs/<id>/``：配置快照 + ``results.jsonl`` + 汇总指标。
- ``--dry-run`` 只校验配置与数据集，不调模型、不花钱、不落盘。

退出码（v2 §6.4）：

- ``0`` 正常完成（含预算熔断保留部分结果）；
- ``1`` 工具问题（配置错 / 数据错 / 评委不可用 / 续跑冲突 / 网关缺失）。

「质量不达标 → 100」由阶段 C 的门禁层判定，本阶段不实现。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pbench.cache import LocalCache
from pbench.checks.rules import JudgeFn
from pbench.config import (
    ConfigError,
    TaskConfig,
    load_config,
    parse_headline,
    validate,
)
from pbench.dataset import Dataset, load_dataset
from pbench.metrics import case_pass_rate, pass_at_k, pass_hat_k, sample_pass_rate, wilson_interval
from pbench.runner import (
    Runner,
    load_results,
    write_results,
)
from pbench.solver import build_solver
from pbench.verdict import CaseVerdict, verdict_from_samples


class GatewayUnavailable(Exception):
    """``type: prompt`` 需 llmgw 网关但不可用（未装 llmgw / 缺 llmgw.yaml）。工具问题，退出码 1。"""


@dataclass(frozen=True, slots=True)
class RunReport:
    """一次 ``run`` 的汇总，落 ``runs/<id>/summary.json``。"""

    run_id: str
    task: str
    dataset: str
    dataset_sha256: str
    headline: str
    headline_value: float
    sample_pass_rate: float
    case_pass_rate: float
    case_pass_rate_wilson: tuple[float, float]
    pass_at_k: float
    pass_hat_k: float
    coverage: float
    error_samples: int
    total_samples: int
    n_cases: int
    n_samples: int
    n: int
    budget_hit: bool
    config_hash: str
    exit_code: int
    missing: list[tuple[str, int]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "task": self.task,
            "dataset": self.dataset,
            "dataset_sha256": self.dataset_sha256,
            "headline": self.headline,
            "headline_value": self.headline_value,
            "sample_pass_rate": self.sample_pass_rate,
            "case_pass_rate": self.case_pass_rate,
            "case_pass_rate_wilson": list(self.case_pass_rate_wilson),
            "pass_at_k": self.pass_at_k,
            "pass_hat_k": self.pass_hat_k,
            "coverage": self.coverage,
            "error_samples": self.error_samples,
            "total_samples": self.total_samples,
            "n_cases": self.n_cases,
            "n_samples": self.n_samples,
            "n": self.n,
            "budget_hit": self.budget_hit,
            "config_hash": self.config_hash,
            "exit_code": self.exit_code,
            "missing": [list(m) for m in self.missing],
        }


@dataclass(frozen=True, slots=True)
class DryRunReport:
    """``--dry-run`` 的产物：只报告配置与数据集校验通过，不调模型、不花钱。"""

    task: str
    dataset: str
    dataset_sha256: str
    n_cases: int
    n: int
    headline: str
    uses_judge: bool
    judge_configured: bool
    config_errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.config_errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": True,
            "task": self.task,
            "dataset": self.dataset,
            "dataset_sha256": self.dataset_sha256,
            "n_cases": self.n_cases,
            "n": self.n,
            "headline": self.headline,
            "uses_judge": self.uses_judge,
            "judge_configured": self.judge_configured,
            "config_errors": list(self.config_errors),
        }


def _uses_judge(config: TaskConfig, dataset: Dataset) -> bool:
    if config.defaults.checks and any(c.base_type == "llm_judge" for c in config.defaults.checks):
        return True
    return any(c.base_type == "llm_judge" for case in dataset for c in case.iter_checks())


def build_gateway(config: TaskConfig, llmgw_config_path: str | Path | None = None):
    """经 llmgw 真实接线构造 gateway（``type: prompt`` 用）。

    顺序：``llmgw_config_path`` 显式 → ``llmgw_config`` 环境/约定路径 → llmgw 默认解析。
    llmgw 未安装或找不到配置时抛 :class:`GatewayUnavailable`（工具问题，退出码 1）。
    """
    try:
        from llmgw import Gateway
        from llmgw import load_config as load_llmgw_config
        from llmgw.providers.factory import build_providers
        from llmgw.store import Store
    except ModuleNotFoundError as exc:  # pragma: no cover - 测试环境装了 llmgw
        raise GatewayUnavailable(f"llmgw 未安装，无法构造 prompt solver 的网关: {exc}") from exc

    resolved = Path(llmgw_config_path) if llmgw_config_path else _resolve_llmgw_config()
    if resolved is None:
        raise GatewayUnavailable(
            "找不到 llmgw 配置（llmgw.yaml）：请用 --llmgw-config 指定，"
            "或设 LLMGW_CONFIG 环境变量 / 在当前目录放 llmgw.yaml"
        )
    try:
        llmgw_cfg = load_llmgw_config(resolved, check_env=False)
        providers = build_providers(llmgw_cfg)
        return Gateway(llmgw_cfg, providers=providers, store=Store())
    except Exception as exc:  # noqa: BLE001 - 任何 llmgw 配置/密钥问题都归工具问题
        raise GatewayUnavailable(f"llmgw 网关构造失败（{resolved} 无效或密钥缺失）: {exc}") from exc


def _resolve_llmgw_config() -> Path | None:
    """llmgw 配置文件路径约定：``LLMGW_CONFIG`` 环境变量优先，其次当前目录 ``llmgw.yaml``。"""
    import os

    env = os.environ.get("LLMGW_CONFIG")
    if env:
        return Path(env)
    candidate = Path.cwd() / "llmgw.yaml"
    return candidate if candidate.exists() else None


def _new_run_id() -> str:
    """``YYYYMMDD-HHMMSS``：同一秒内用 ``-0``/``-1`` 后缀去重（由调用方传入已占用名）。"""
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


def _unique_run_dir(runs_root: Path, base: str) -> str:
    """若 ``runs/<base>`` 已存在，追加 ``-1``/``-2``… 直到唯一。"""
    candidate = base
    suffix = 0
    while (runs_root / candidate).exists():
        suffix += 1
        candidate = f"{base}-{suffix}"
    return candidate


def summarize(
    samples,
    *,
    config: TaskConfig,
    dataset: Dataset,
    run_id: str,
    n_cases_total: int,
) -> RunReport:
    """把逐样本结果聚合成 :class:`RunReport`（§4.2/§4.4）。

    - case 结论按 ``epochs.min_pass`` / ``must_pass_min_pass``（带 ``must_pass`` 标签用后者）；
    - headline 指标由 ``parse_headline`` 决定；Wilson 区间只给 case_pass_rate；
    - 覆盖率 = 1 − error 样本占比。
    """
    epochs = config.epochs
    by_case: dict[str, list[str]] = {case.id: [] for case in dataset}
    for s in samples:
        by_case.setdefault(s.case_id, []).append(s.verdict)

    verdicts: dict[str, CaseVerdict] = {}
    for case in dataset:
        sample_statuses = by_case.get(case.id, [])
        threshold = (
            epochs.must_pass_min_pass if "must_pass" in case.tags else epochs.min_pass
        )
        verdicts[case.id] = verdict_from_samples(
            sample_statuses,
            threshold,
            must_pass_min_pass=threshold,
            case_id=case.id,
        )

    case_verdicts = [verdicts[c.id] for c in dataset]
    pass_flags = [v.is_pass for v in case_verdicts]
    n_pass_cases = sum(pass_flags)
    total_samples = len(samples)
    error_samples = sum(1 for s in samples if s.verdict == "error")
    sample_pass_rate_ = sample_pass_rate([s.verdict for s in samples])
    case_pass_rate_ = case_pass_rate(pass_flags)

    # pass@k / pass^k：对全部 case 的成功次数取平均（§4.2）
    counts = [v.c for v in case_verdicts]
    metric_name, k = parse_headline(config.headline)
    pass_at_k_ = pass_at_k(counts, epochs.n, k) if k else 0.0
    pass_hat_k_ = pass_hat_k(counts, epochs.n, k) if k else 0.0

    # headline 取值：case_pass_rate / sample_pass_rate 直接给；pass_at_k / pass_hat_k 给对应值
    if metric_name == "case_pass_rate":
        headline_value = case_pass_rate_
    elif metric_name == "sample_pass_rate":
        headline_value = sample_pass_rate_
    elif metric_name == "pass_at_k":
        headline_value = pass_at_k_
    else:  # pass_hat_k
        headline_value = pass_hat_k_

    coverage = 1.0 - (error_samples / total_samples) if total_samples else 0.0

    return RunReport(
        run_id=run_id,
        task=config.task,
        dataset=str(dataset.path),
        dataset_sha256=dataset.sha256,
        headline=config.headline,
        headline_value=headline_value,
        sample_pass_rate=sample_pass_rate_,
        case_pass_rate=case_pass_rate_,
        case_pass_rate_wilson=wilson_interval(n_pass_cases, n_cases_total),
        pass_at_k=pass_at_k_,
        pass_hat_k=pass_hat_k_,
        coverage=coverage,
        error_samples=error_samples,
        total_samples=total_samples,
        n_cases=n_cases_total,
        n_samples=total_samples,
        n=epochs.n,
        budget_hit=False,
        config_hash="",
        exit_code=0,
    )


def _write_summary(report: RunReport, run_dir: Path) -> None:
    (run_dir / "summary.json").write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _write_config_snapshot(config: TaskConfig, run_dir: Path) -> None:
    """配置快照：TaskConfig 的可序列化副本（§5.6 运行目录含配置快照）。"""
    snapshot = {
        "task": config.task,
        "dataset": config.dataset,
        "solver": config.solver.model_dump(),
        "epochs": config.epochs.model_dump(),
        "headline": config.headline,
        "parse": config.parse.model_dump(),
        "defaults": {"checks": [c.model_dump() for c in config.defaults.checks]},
        "judge": config.judge.model_dump() if config.judge else None,
        "gate": config.gate.model_dump(),
        "baseline": config.baseline,
    }
    (run_dir / "config.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _write_failures(run_report: RunReport, samples, run_dir: Path) -> None:
    """失败清单（§5.6）：非 pass 样本逐条列出。"""
    failures = [
        {
            "case_id": s.case_id,
            "epoch": s.epoch,
            "verdict": s.verdict,
            "parse_ok": s.parse_ok,
            "output": s.output,
        }
        for s in samples
        if s.verdict != "pass"
    ]
    payload = {"run_id": run_report.run_id, "failures": failures}
    (run_dir / "failures.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def run(
    config_path: str | Path,
    *,
    dry_run: bool = False,
    resume_from: str | Path | None = None,
    max_cost_usd: float | None = None,
    runs_root: str | Path | None = None,
    llmgw_config: str | Path | None = None,
    gateway: Any = None,
    judge: JudgeFn | None = None,
    cache: LocalCache | None = None,
    max_concurrency: int = 4,
    batch_size: int = 8,
    base_dir: str | Path | None = None,
) -> RunReport | DryRunReport | None:
    """执行 ``pbench run``。

    - ``dry_run=True``：只校验配置 + 数据集，返回 :class:`DryRunReport`（不调模型）。
    - 缺省：构造 solver / runner，跑全部样本，写 ``runs/<id>/``，返回 :class:`RunReport`。

    任何工具问题（配置错 / 数据错 / 网关缺失 / 续跑冲突）以对应异常抛出，CLI 层映射退出码 1。

    ``gateway`` / ``judge`` / ``cache`` 可注入（测试用假实现，不联网不花钱）；缺省经 llmgw 真实接线。
    """  # noqa: E501 - docstring，ruff 对 CJK 列宽计算偏保守，不影响逻辑
    # 配置里的相对路径（dataset / solver.prompt / judge.prompt）相对配置所在目录解析；
    # base_dir 若显式给定则覆盖（测试 / 高级用法），否则用配置所在目录
    config_dir = Path(config_path).resolve().parent
    if base_dir is not None:
        config_dir = Path(base_dir)

    # 1) 读配置 + 注入 base_dir（runner / solver 用它解析 prompt 与 judge 路径）
    config = load_config(config_path)
    config.base_dir = str(config_dir)

    dataset_path = config_dir / config.dataset

    # 2) 加载数据集（校验 case 格式 + 类型注册 + llm_judge 需配 judge）
    dataset = load_dataset(dataset_path)

    if dry_run:
        dry = DryRunReport(
            task=config.task,
            dataset=str(dataset.path),
            dataset_sha256=dataset.sha256,
            n_cases=len(dataset),
            n=config.epochs.n,
            headline=config.headline,
            uses_judge=_uses_judge(config, dataset),
            judge_configured=config.judge is not None,
        )
        return dry

    errors = validate(config, dataset)
    if errors:
        raise ConfigError(Path(config_path), errors)

    # 3) 预算上限：CLI 可临时覆盖 config.gate.max_cost_usd（熔断在 runner 内按此判定）
    if max_cost_usd is not None:
        config.gate.max_cost_usd = max_cost_usd

    # 4) 构造 gateway（python solver 不需要）
    if gateway is None and config.solver.type == "prompt":
        gateway = build_gateway(config, llmgw_config)
    solver = build_solver(config, config_dir, gateway)

    # 5) runner（续跑 + 配置哈希）
    config_hash = Runner.compute_config_hash(config)
    resume_rows = load_results(resume_from) if resume_from else []
    runner = Runner(
        solver,
        config,
        gateway=gateway,
        judge=judge,
        cache=cache,
        max_concurrency=max_concurrency,
        batch_size=batch_size,
        resume_from=resume_rows,
        config_hash=config_hash,
        run_id="",
    )

    # 6) 跑
    outcome = runner.run(list(dataset.cases))

    # 7) 落盘 runs/<id>/（默认在配置目录下，与 dataset 同根）
    runs_root = Path(runs_root) if runs_root else config_dir / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)
    run_id = _unique_run_dir(runs_root, _new_run_id())
    run_dir = runs_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    _write_config_snapshot(config, run_dir)
    write_results(outcome.samples, run_dir / "results.jsonl", run_id=run_id)

    report = summarize(
        outcome.samples,
        config=config,
        dataset=dataset,
        run_id=run_id,
        n_cases_total=len(dataset),
    )
    report = _finalize_report(report, outcome, config_hash)
    _write_summary(report, run_dir)
    _write_failures(report, outcome.samples, run_dir)
    return report


def _finalize_report(report: RunReport, outcome, config_hash: str) -> RunReport:
    """把 runner 产出的熔断 / 缺失 / 退出码与配置哈希补进汇总。"""
    return RunReport(
        run_id=report.run_id,
        task=report.task,
        dataset=report.dataset,
        dataset_sha256=report.dataset_sha256,
        headline=report.headline,
        headline_value=report.headline_value,
        sample_pass_rate=report.sample_pass_rate,
        case_pass_rate=report.case_pass_rate,
        case_pass_rate_wilson=report.case_pass_rate_wilson,
        pass_at_k=report.pass_at_k,
        pass_hat_k=report.pass_hat_k,
        coverage=report.coverage,
        error_samples=report.error_samples,
        total_samples=report.total_samples,
        n_cases=report.n_cases,
        n_samples=report.n_samples,
        n=report.n,
        budget_hit=outcome.budget_hit,
        config_hash=config_hash,
        exit_code=outcome.exit_code,
        missing=outcome.missing,
    )

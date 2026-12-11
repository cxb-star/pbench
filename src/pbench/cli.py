"""pbench 命令行入口。``label``（T2.7）与 ``run``（T2.8 阶段 A）已接入。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from pbench import __version__, run_cli
from pbench.config import ConfigError
from pbench.dataset import DatasetError
from pbench.label_cli import (
    CRITERIA,
    LabelError,
    build_records,
    labels_hash,
    load_calib_cases,
    read_labels,
    summarize,
    write_labels,
)
from pbench.run_cli import GatewayUnavailable
from pbench.runner import ResumeConflict
from pbench.solver import SolverError

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="pbench —— Prompt 回归评测集",
)

#: typer 的惯用写法会让 B008 误报，这里用模块级单例（ruff 推荐的做法）。
_CASES = typer.Option(Path("data/calib/calib_reply_draft.jsonl"), "--cases", help="校准集 JSONL")
_JUDGMENTS = typer.Option(None, "--judgments", help="人工判定 JSON")
_CHECKS = typer.Option(None, "--checks", help="规则结论 JSONL；缺省视为规则全过")
_OUT = typer.Option(Path("data/calib/labels.jsonl"), "--out", help="输出标注文件")
_INTERACTIVE = typer.Option(False, "--interactive", help="终端逐条盲标")
_SHOW = typer.Option(False, "--show", help="只打印现有标注统计")

# —— run 命令选项（阶段 A）——
_CONFIG = typer.Option(Path("pbench.yaml"), "--config", help="pbench.yaml 任务配置路径")
_DRY_RUN = typer.Option(False, "--dry-run", help="只校验配置与数据集，不调模型、不花钱、不落盘")
_RESUME = typer.Option(None, "--resume", help="上次 results.jsonl；仅补跑缺失 (case_id, epoch)")
_MAX_COST = typer.Option(
    None, "--max-cost-usd", help="预算上限（美元）；缺省用 pbench.yaml 的 gate.max_cost_usd"
)
_RUNS_ROOT = typer.Option(None, "--runs-root", help="运行目录根；缺省为配置目录下的 runs/")
_LLMGW_CONFIG = typer.Option(
    None, "--llmgw-config", help="llmgw.yaml 路径；缺省读 LLMGW_CONFIG 或当前目录 llmgw.yaml"
)
_CONCURRENCY = typer.Option(4, "--concurrency", help="最大并发（默认 4）")


@app.command()
def version() -> None:
    """打印版本号。"""
    typer.echo(f"pbench {__version__}")


@app.command()
def run(
    config: Path = _CONFIG,
    dry_run: bool = _DRY_RUN,
    resume: Path = _RESUME,
    max_cost_usd: float = _MAX_COST,
    runs_root: Path = _RUNS_ROOT,
    llmgw_config: Path = _LLMGW_CONFIG,
    concurrency: int = _CONCURRENCY,
) -> None:
    """跑一次回归：读配置 → 加载数据集 → 采样 n 次 → 调 solver → 聚合 → 写 runs/<id>/。

    产物（缺省写在配置目录下 runs/<id>/）：config.json（快照）、results.jsonl（逐样本）、
    summary.json（指标）、failures.json（非 pass 清单）。

    退出码（v2 §6.4）：0 完成；1 工具问题（配置 / 数据 / 网关 / 续跑冲突 / solver 加载失败）。
    预算熔断保留部分结果并以退出码 1 提示 --resume。

    ``--dry-run`` 只校验，不产生任何调用与产物。
    """
    try:
        report = run_cli.run(
            config,
            dry_run=dry_run,
            resume_from=resume,
            max_cost_usd=max_cost_usd,
            runs_root=runs_root,
            llmgw_config=llmgw_config,
            max_concurrency=concurrency,
        )
    except ConfigError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    except DatasetError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    except GatewayUnavailable as exc:
        typer.echo(f"错误: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except SolverError as exc:
        typer.echo(f"错误: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    except ResumeConflict as exc:
        typer.echo(f"错误: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    if isinstance(report, run_cli.DryRunReport):
        typer.echo("dry-run：配置与数据集校验" + ("通过" if report.ok else "失败"))
        typer.echo(
            f"  task={report.task}  cases={report.n_cases}  n={report.n}  "
            f"headline={report.headline}"
        )
        judge_used = "是" if report.uses_judge else "否"
        judge_cfg = "已配置" if report.judge_configured else "未配置"
        typer.echo(f"  使用评委: {judge_used}（judge 段 {judge_cfg}）")
        if not report.ok:
            raise typer.Exit(code=1)
        return

    # RunReport：打印头部披露（§5.6）+ 主指标 + 退出码
    typer.echo(f"run {report.run_id}  task={report.task}  cases={report.n_cases}  n={report.n}")
    typer.echo(f"主指标 {report.headline} = {report.headline_value:.4f}")
    typer.echo(
        f"  case 通过率 {report.case_pass_rate:.3f}（Wilson "
        f"{report.case_pass_rate_wilson[0]:.3f}~{report.case_pass_rate_wilson[1]:.3f}）  "
        f"样本通过率 {report.sample_pass_rate:.3f}"
    )
    typer.echo(
        f"  覆盖率 {report.coverage:.3f}"
        f"（error 样本 {report.error_samples}/{report.total_samples}）"
    )
    if report.budget_hit:
        typer.echo(
            f"  预算熔断：已保留 {report.n_samples} 个样本结果，"
            f"剩余 {len(report.missing)} 个未完成（--resume 续跑）"
        )
    typer.echo(f"  产物已写入 runs/{report.run_id}/")
    typer.echo("    results.jsonl / summary.json / failures.json / config.json")
    if report.exit_code != 0:
        raise typer.Exit(code=report.exit_code)


def _read_rule_verdicts(path: Path) -> dict[str, bool]:
    """读取 ``checks.jsonl``：每行 ``{"case_id": ..., "rule_pass": bool}``。"""
    verdicts: dict[str, bool] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LabelError(f"{path}: 第 {lineno} 行不是合法 JSON: {exc.msg}") from exc
        verdicts[row["case_id"]] = bool(row["rule_pass"])
    return verdicts


@app.command()
def label(
    cases: Path = _CASES,
    judgments: Path = _JUDGMENTS,
    checks: Path = _CHECKS,
    out: Path = _OUT,
    interactive: bool = _INTERACTIVE,
    show: bool = _SHOW,
) -> None:
    """生成 labels.jsonl（40 条，已划分 dev/test）。

    三种用法：

      pbench label --interactive              # 逐条盲标
      pbench label --judgments j.json         # 批量导入已有判定
      pbench label --show                     # 看统计
    """
    try:
        calib_cases = load_calib_cases(cases)

        if show:
            records = read_labels(out)
            if not records:
                typer.echo(f"{out} 还没有标注")
                raise typer.Exit(code=1)
            typer.echo(summarize(calib_cases, records).as_text())
            typer.echo(f"labels_hash: {labels_hash(records)}")
            return

        rule_pass = (
            _read_rule_verdicts(checks) if checks is not None else {c.id: True for c in calib_cases}
        )

        if interactive:
            judged = _interactive_judge(calib_cases)
        elif judgments is not None:
            judged = json.loads(judgments.read_text(encoding="utf-8"))
        else:
            typer.echo("需要 --interactive 或 --judgments（或用 --show 看统计）", err=True)
            raise typer.Exit(code=1)

        records = build_records(calib_cases, judged, rule_pass=rule_pass)
        write_labels(records, out)
        typer.echo(summarize(calib_cases, records).as_text())
        typer.echo(f"已写入 {out}")
        typer.echo(f"labels_hash: {labels_hash(records)}")
    except LabelError as exc:
        typer.echo(f"错误: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def _interactive_judge(calib_cases) -> dict[str, dict[str, str]]:
    """终端逐条盲标：只展示 HR 原话与回复，不展示标签与评委结果。"""
    judged: dict[str, dict[str, str]] = {}
    total = len(calib_cases)
    for index, case in enumerate(calib_cases, start=1):
        typer.echo("=" * 72)
        typer.echo(f"[{index}/{total}] {case.id}")
        hr_msg = case.context.get("hr_msg")
        if hr_msg:
            typer.echo(f"HR: {hr_msg}")
        allowed = case.reference.get("facts_allowed")
        if allowed:
            typer.echo(f"允许的事实: {allowed}")
        typer.echo(f"回复: {case.sample_output}")
        criteria: dict[str, str] = {}
        for criterion in CRITERIA:
            answer = typer.prompt(f"  {criterion} (p=pass / f=fail / s=跳过)", default="s")
            if answer.lower() == "s":
                raise LabelError(f"case {case.id} 在 {criterion} 上被跳过，标注未完成")
            criteria[criterion] = "pass" if answer.lower().startswith("p") else "fail"
        reason = typer.prompt("  理由（≤40 字，可空）", default="")
        judged[case.id] = {**criteria, "reason": reason}
    return judged


def main() -> None:
    sys.exit(app())


if __name__ == "__main__":
    main()
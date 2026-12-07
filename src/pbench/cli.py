"""pbench 命令行入口。目前只有 ``label``（T2.7），run/compare 等在后续任务卡接入。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from pbench import __version__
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


@app.command()
def version() -> None:
    """打印版本号。"""
    typer.echo(f"pbench {__version__}")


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
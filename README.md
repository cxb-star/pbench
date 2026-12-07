# pbench — Prompt 回归评测集

改 prompt → 一键全量回归 → 通过率 + 失败 case diff + judge 校准报告。

## 3 分钟上手

```powershell
# 1. 安装（Python ≥ 3.11）
uv venv --python 3.11
.venv\Scripts\python -m pip install -e ".[dev]"

# 2. 跑测试
make test
```

## 依赖

- **项目1 `llmgw`**：所有模型调用经 llmgw 网关（task 名 `pbench_gen` 生成、`pbench_judge` 判分），成本自动进看板。
  安装：`pip install -e ../llmgw`

## 校准集与人工标注（T2.7）

```powershell
# 看标注统计
python -m pbench.cli label --show

# 从已有判定复现 labels.jsonl
python -m pbench.cli label --judgments data/calib/judgments.json --checks data/calib/checks.jsonl

# 终端逐条盲标
python -m pbench.cli label --interactive
```

| 文件 | 内容 |
|---|---|
| `data/calib/calib_reply_draft.jsonl` | 40 条校准 case（前 10 条 = 探针 2） |
| `data/calib/checks.jsonl` | 每条的真实规则结论（规则引擎算出） |
| `data/calib/labels.jsonl` | 40 条人工标注，dev 25 / test 15 |
| `docs/judging_rubric.md` | 判定标准（评委提示词照此写） |
| `docs/answer_key.md` | 对照答案表 |

标注构成：18 PASS / 22 FAIL，其中陷阱 16 条（编造型 9、承诺型 7），全部稳定判 fail。

> 完整 README（`make eval` 工作流、披露规范）见 T2.13。

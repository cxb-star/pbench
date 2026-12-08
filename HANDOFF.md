# 操作码：pbench · 下一步

> **本文件怎么用**：把它作为新会话的第一条消息整段粘贴。你是接续会话，不要重新设计，不要改规格。
> 先按 §2 跑两条验证命令，确认 §3 的现场事实仍然成立；不成立就停下来说明差异，不要继续。

---

## 1. 目标与边界

**本步目标**：让 `pbench run` 成为真实可用的命令——一条命令跑完数据集，输出通过率、失败 case 与逐样本结果，落到 `runs/<id>/`。

**不做什么**（本步明确排除，不要顺手做）：
- 不实现评委执行器（`judge.py`）——那是下一步，本步跑出来的 `llm_judge` 仍记 `error`
- 不做基线、对比、门禁、校准、报告
- 不重写 `label_cli.py`（40 条标注已完成）
- 不改 `schema.py` / `checks/` / `metrics.py` / `verdict.py` 的既有语义

**规格依据**：同目录 `spec.md`（§2 规矩、§5 能力）；阶段划分见 `plan.md` 阶段 A。

---

## 2. 环境（照抄，别猜；这里最容易踩坑）

| 项 | 值 |
|---|---|
| 项目目录 | `C:\Users\bin\Desktop\pbench` |
| **必须用的解释器** | `C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe`（Python 3.11.6） |
| **不要用的解释器** | `C:\Users\bin\Desktop\pbench\.venv\Scripts\python.exe`——**它没装 llmgw** |
| 分支 | `master`，工作区干净 |

**为什么**：pbench 的 `Makefile` 默认就指向 llmgw 的 venv，并把 pbench 以 editable 装了进去。用自带 venv 跑测试会得到 `8 failed, 212 passed`，8 条失败全是 `pbench.solver.SolverError: 网关请求构造需要安装 llmgw`——**那是环境问题，不是代码 bug，不要去"修"它**。

**第一条命令（必跑）**：

```powershell
cd C:\Users\bin\Desktop\pbench; C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pytest -q
```

期望：`220 passed`。

**第二条命令（必跑，确认缺口还在）**：

```powershell
cd C:\Users\bin\Desktop\pbench; C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pbench.cli --help
```

期望：只列出 `version` 与 `label` 两个命令，**没有 `run`**。
如果 `run` 已经出现，说明有人补过——先读 `src/pbench/cli.py`，不要覆盖。

---

## 3. 现场事实（2026-12-08 已核实）

**已实现且有测试**：`schema.py`（数据结构、`not_` 取反、JSONL 校验、数据集哈希）、`checks/`（全部规则 + `assert_set` + 三态短路）、`config.py`（加载 + 启动校验，含"评委不能自评"）、`solver.py`（prompt / python 两种被测对象）、`runner.py`（并发、生成缓存、预算熔断、`--resume`、`results.jsonl`）、`cache.py`、`verdict.py` / `metrics.py`（Wilson、符号检验、`pass@k` / `pass^k`、coverage）、`label_cli.py`。

**四个硬事实**：
1. `cli.py` **只有 `version` 和 `label`**，没有 `run`。
2. `Runner(judge=None)` 时 `llm_judge` 一律记 `error`——评委执行器不存在（`checks/rules.py` 里只有 `JudgeOutput` 数据类和 `JudgeFn` 类型别名，没有实现）。
3. 无 `baseline.py` / `compare.py` / `gate.py` / `calibrate.py` / `report.py`；`baselines/`、`calibration/` 是**空目录**；`runs/` 不存在。
4. 仓库里**没有 `pbench.yaml`**——配置模型有了，实际配置文件还没有。

**数据资产**：`data/calib/` 下 40 条校准集 + 真实规则结论 + 人工标注（dev 25 / test 15，seed 可复现；18 PASS / 22 FAIL，陷阱 16 条，其中编造型 9 条）。

**测试输出存档**：`artifacts/handoff/pytest.txt`（220 passed 那一份）。

---

## 4. 本步要做的事（按顺序）

### 4.1 在 `cli.py` 增加 `pbench run`

参数至少覆盖：`--config`（默认 `pbench.yaml`）、`--dry-run`、`--resume`、`--max-cost-usd`。

行为：
- 读配置 → 加载数据集 → 按 `epochs.n` 采样 → 调 solver（经 llmgw）→ 聚合 → 写 `runs/<id>/`。
- `runs/<id>/` 至少含：配置快照、逐样本结果（`results.jsonl`）、汇总指标。
- `--dry-run`：只校验配置与数据集，**不调模型、不花钱**，打印将运行的 case 数与预估样本数。
- 预算熔断与 `--resume` 的逻辑**已在 `runner.py` 里**，本步只是从 CLI 暴露参数，**不要重写**。

### 4.2 新建 `pbench.yaml`

按 `config.py` 的 `TaskConfig` 写一个可运行的例子：`task`、`dataset`、`solver`、`epochs`、`headline`、`parse.mode`、`defaults.checks`。`judge` 本步可以不配（但若数据集含 `llm_judge`，`validate_config` 会拒绝——这正是预期行为，说明规矩在生效）。

### 4.3 补测试

- `run` 冒烟：用 fake solver 与 2~3 条 case 跑完，断言 `runs/<id>/` 三个产物都存在。
- `--dry-run`：断言没有产生任何模型调用。
- 配置错误：断言退出码为 1，且报错能定位到具体字段。

---

## 5. 完成标准（逐条跑，别口头声明）

```powershell
cd C:\Users\bin\Desktop\pbench
C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pytest -q
C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pbench.cli run --config pbench.yaml --dry-run
```

1. `pytest` 全绿，且总数 **大于 220**。
2. `pbench run --dry-run` 打印 case 数与样本数，退出 0，且**没有产生任何模型调用**。
3. 真实跑一次（用 fake solver）：`runs/<id>/` 下配置快照、逐样本结果、汇总三者齐全。
4. 配置错误时退出码为 1。

---

## 6. 卡住时怎么办

| 现象 | 处理 |
|---|---|
| 又出现 `ModuleNotFoundError: No module named 'llmgw'` | 用错了解释器。回到 §2，只认 llmgw 的 venv |
| `SolverError: 网关请求构造需要安装 llmgw` | 同上，不是代码 bug |
| 想连真实模型 | 需用户明确同意；默认全程用 fake solver，不花钱、不出网 |
| 想顺手做评委 | 停。本步验收明确不含 `llm_judge`，它继续记 `error` 是正确行为 |

---

## 7. 结束时必须更新

1. 覆盖 `artifacts/handoff/pytest.txt`。
2. 更新本文件 §3 与 §5，把 `run` 移出待办，并明确记下"评委仍缺失"。
3. 在 `NOTES.md` 追加一段：本轮做了什么、发现了什么与预期不符的地方。
4. 确认没有密钥或 `.db` 进入被跟踪文件。
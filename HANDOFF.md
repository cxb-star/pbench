# HANDOFF · pbench

> 生成时间：2026-12-11 ｜ 生成方式：**只读核对**（未改动代码、未重跑评测、未重置任何修改）
> 旧版 HANDOFF（2026-12-08 的"操作码"文档）已原样保留在 [`docs/previous-handoff-操作码.md`](docs/previous-handoff-操作码.md)，未被覆盖丢失。
> 本文所有"已通过"都附有可复跑命令；凡我无法亲自核实的，一律标 **待确认**，不做推断性补全。

---

## 1. 核对方法与范围

本轮只做了这些事：

1. 读 `git log` / `git status` / `git ls-files`，确认工作区状态与版本。
2. 用 **llmgw 的 venv** 跑了一次 `pytest` 与 `ruff`（只读，不改文件）。
3. 用 `pbench.cli --help` 确认 CLI 实际暴露的命令。
4. 用 `pbench label --show` 与脚本核对 40 条标注的统计与 `labels_hash`。
5. 重新用规则引擎算了 40 条 case 的规则结论，与落盘的 `checks.jsonl` 逐条比对。
6. 列出目录，确认哪些模块/目录仍为空或不存在。

**没有做**：没有运行 `pbench run`（该命令不存在）、没有调用任何模型、没有改代码、没有提交。

---

## 2. 当前目标与约定

### 2.1 目标

按 [`spec.md`](spec.md) 定位：**改 prompt 之后，一条命令跑完固定样例，告诉你哪些变好了、哪些变坏了，并证明"判对错的评委"本身可信。**

阶段划分见 [`plan.md`](plan.md)：A 评测入口 → B 评委执行器 → C 基线与门禁 → D 校准与报告。

**当前位置：阶段 A 的入口尚未开始**（`pbench run` 不存在）。阶段 A 之前的地基（数据结构、规则判分、聚合指标、标注）已完成。

### 2.2 不可协商的约定（摘自 spec §2，交接时不要放松）

| # | 约定 |
|---|---|
| 1 | 评委必须显式指定，且与被测模型组**无交集**；无默认评委 |
| 2 | 三态 `pass / fail / error`；**error 绝不折算成 pass**，报告中单列 |
| 3 | 能用规则或标准答案判的，禁止交给评委；规则全过才准调评委；评委只回布尔 |
| 4 | 数据集哈希 / n / `min_pass` 不一致时**工具层拒绝比较** |
| 5 | 数据集冻结：改 case 要记原因；数据集哈希随结果落盘 |
| 6 | 主指标必须声明；未声明主指标的运行结果不得用于门禁 |
| 7 | 退出码：`0` 通过 / `100` 质量问题 / `1` 工具问题 |
| 8 | 预算熔断即停并保留结果；只有配置与数据集哈希都没变才允许续跑 |

### 2.3 已确认的方案选择（实现时已落地，不属于待定项）

| 选择 | 落地位置 | 理由 |
|---|---|---|
| 规则注册表 + 三态 + 取反只翻 pass/fail | `checks/rules.py` | `not_X` 遇 `error` 保持 `error`，防坏评委把"没违规"误判为通过 |
| `error` **不**触发短路（只有 `fail` 短路） | `checks/rules.py` | spec 只规定 fail 短路；error 靠 coverage 暴露 |
| `llm_judge` 未注入评委时记 `error` | `checks/rules.py` | 呼应"评委显式、无默认"，不静默通过 |
| `assert_set` 的 `error` 不计入分子分母；全 error 则整组 error | `checks/rules.py` | 避免分母被坏评分稀释 |
| `solver.group` 为**可选**字段，用于评委自评防护 | `config.py` | 配置文件只写 `llmgw_task`（任务名），无 llmgw 配置时反查不到 group |
| 生成缓存键含 `sample_idx`；`temperature>0` 强制绕过缓存 | `runner.py` / `cache.py` | 否则 n 次采样命中同一答案，等于没采样 |
| `labels_hash` **包含最终 verdict** | `label_cli.py` | 只哈希质量判定会漏掉"规则部分变了"的校准失效 |
| Makefile 默认指向 llmgw 的 venv | `Makefile` | pbench 自带 venv 未装 llmgw |

---

## 3. 工作区位置与版本

| 项 | 值 |
|---|---|
| 工作区 | `C:\Users\bin\Desktop\pbench` |
| 版本控制 | git，分支 `master` |
| HEAD | `04d80f7`（`docs: 规格、计划与下一步操作码`，2026-12-08） |
| 远端 | **无**（`git remote -v` 为空） |
| 标签 | **无** |
| 提交数 | 6 |
| 工作区状态 | **干净**（`git status --porcelain` 0 条；本轮未产生任何未提交修改） |

提交历史（由旧到新）：

```
68017f4  T2.1 schema/dataset: v2 case format + load validation       2026-12-06
8529476  T2.2 checks/rules: three-state, negation, short-circuit…    2026-12-06
f2e9412  T2.3 config: pbench.yaml load + startup validation          2026-12-06
efe2bef  T2.4 solver + runner: prompt/python solvers, concurrency…   2026-12-07
171ccb1  T2.5 verdict/metrics + T2.7 label_cli and 40 human labels   2026-12-07
04d80f7  docs: 规格、计划与下一步操作码                                2026-12-08
```

### 3.1 未提交修改 / 新文件

- **代码未提交修改：无。** 本轮开始前工作区干净，且本轮未改动任何 `.py` / `.jsonl` / `pyproject.toml` / `Makefile`。
- **本轮新建（未提交，仅本地，交接时可删）**：
  - `docs/previous-handoff-操作码.md` —— 旧 HANDOFF 的保留副本（`HANDOFF.md` 被重写，避免旧内容丢失）。
  - `artifacts/handoff/pytest-2026-12-11.txt` —— 本轮核对的原始输出。
  - `HANDOFF.md` 本身被重写（`M`）。
  - 以上三者均不影响代码行为，也不改变任何已通过的结论。
- **被忽略、未跟踪**：`.claude/`、`.pytest_cache/`、`.ruff_cache/`、`runs/`（`.gitignore` 中已声明）。

### 3.2 需要带到另一个工作区的东西

本机另有两个 pbench 目录，**与本工作区无关**：

| 路径 | HEAD | 说明 |
|---|---|---|
| `C:\Users\bin\Documents\ChatGPT\boss\pbench` | `7f00e7a` | 旧的原型（`src/pbench/checks.py` 单文件版 + `probe_data/`）；docs 与本工作区同名但不完全一致 |
| `C:\Users\bin\Documents\ChatGPT\boss\qingke\pbench` | — | 只有 `probe_data/` |

**结论：本工作区是唯一有完整实现的地方，不需要从上面两个目录合并任何代码。** 反向如果需要（把本工作区成果带过去），要带的是：

1. `src/pbench/` 全部（11 个模块）
2. `tests/` 全部（9 个测试文件）
3. `data/calib/` 4 个文件（校准集、规则结论、人工标注、判定导入表）
4. `docs/`（判定标准、答案表）
5. `spec.md`、`plan.md`、`Makefile`、`pyproject.toml`、`NOTES.md`
6. **不要带** `.venv/`、`.claude/`、`runs/`、`.pytest_cache/`、`.ruff_cache/`

---

## 4. 进度分层：代码 / 检查 / 行为 / 未完成

四层分开说，不混用"做完了"这种说法。

### 4.1 代码已编写（存在且被 import 成功）

| 模块 | 职责 |
|---|---|
`src/pbench/schema.py` | `Case` / `Check` 数据结构；`not_` 取反；JSONL 单条校验；`assert_set` 嵌套规则
`src/pbench/dataset.py` | JSONL 加载，坏数据一次性列全并带行号；id 唯一；`dataset_hash`（按 id 排序，与行序无关）
`src/pbench/checks/rules.py` | 13 种规则检查 + 注册表 + 三态 + 取反 + 短路 + `assert_set` 加权 + `gate:false` + `parse.mode`
`src/pbench/config.py` | `pbench.yaml` 结构校验（pydantic）+ 启动校验（5 条）
`src/pbench/solver.py` | prompt / python 两种被测对象；`{{input.*}}` / `{{reference.*}}` 模板渲染
`src/pbench/cache.py` | 本地精确缓存（SQLite），键含 `scope` / `sample_idx`
`src/pbench/runner.py` | 并发线程池、生成缓存规则、预算熔断、`--resume`、`results.jsonl` 读写
`src/pbench/verdict.py` | 样本结论 → case 结论（`min_pass` / `must_pass_min_pass`）
`src/pbench/metrics.py` | Wilson 区间、符号检验、`pass@k` / `pass^k`、`sample_pass_rate` / `case_pass_rate`
`src/pbench/label_cli.py` | 校准集加载、结论合成、分层 25/15 划分、`labels_hash`、统计
`src/pbench/cli.py` | typer 入口：**只有 `version` 与 `label`**

### 4.2 检查已通过（本轮亲自复跑）

| 检查 | 命令 | 结果 |
|---|---|---|
| 单元测试 | `pytest`（llmgw venv） | **220 passed**，2.16s / 17.93s（两次运行均全绿） |
| 静态检查 | `ruff check .` | **All checks passed!** |
| 逐文件测试数 | `pytest --collect-only -q` | config 36 / dataset 16 / label_cli 22 / metrics 27 / rules 31 / runner 10 / schema 50 / solver 11 / verdict 17 |
| 标注统计 | `pbench label --show` | 40 条，dev 25 / test 15，质量 pass 24 / fail 16，陷阱 16/16 判 fail |
| 规则结论一致性 | 脚本重算 vs `checks.jsonl` | **无差异**（40 条逐条一致） |

### 4.3 完整行为已验证

| 行为 | 验证方式 | 结论 |
|---|---|---|
| 规则三态 / 取反 / 短路 / `assert_set` 加权 / `parse.mode` | `tests/test_rules.py` 31 项 | 已验证（假评委注入，不花钱） |
| 生成缓存在 `temperature>0` 时不命中、`=0` 时按 `sample_idx` 命中 | `tests/test_runner.py` | 已验证（假网关） |
| 预算熔断停新调用、保留结果、`--resume` 只补缺失、配置变化拒续跑 | `tests/test_runner.py` | 已验证（假网关） |
| 40 条标注可复现且哈希稳定 | `pbench label --judgments … --checks …` 重跑 | 已验证，`labels_hash` 不变 |

### 4.4 仍未完成

| 缺口 | 证据 |
|---|---|
| **`pbench run` 命令不存在** | `pbench.cli --help` 只列 `version`、`label` |
| **评委执行器 `checks/judge.py` 不存在** | `src/pbench/judge.py` 无此文件；`rules.py` 只有 `JudgeOutput` 数据类与 `JudgeFn` 类型别名，无实现 |
| **`pbench.yaml` 不存在** | 仓库根目录无此文件（`config.py` 能解析，但没有实例配置） |
| `baseline.py` / `compare.py` / `gate.py` / `calibrate.py` / `report.py` 均不存在 | 逐个 `ls` 确认 |
| `runs/` / `baselines/` / `calibration/` 为空 | `ls -A` 均为 0 项；`runs/` 已在 `.gitignore` |
| 正式评测集（50~100 条）未整理 | `data/` 下只有 `calib/` |
| `llm_judge` 目前一律记 `error` | `Runner(judge=None)` 的既有行为，属**预期正确**，不是 bug |

### 4.5 待确认（我无法核实）

| 项 | 为什么无法核实 |
|---|---|
| `C:\Users\bin\Documents\ChatGPT\boss\pbench` 里的 docs 与本工作区 docs 的具体差异 | 只比对了文件名，没有逐字 diff；且该目录有大量不相关未提交改动 |
| 真实模型调用链路是否可用（llmgw 路由、成本记账） | 本轮全程未出网、未调用模型；`tests` 全部用 fake provider |
| 评委提示词是否适合本批 40 条数据 | 评委执行器尚不存在，无从验证 |
| 校准指标（准确率 / κ / fail 召回 / 自助法区间） | 属阶段 D，依赖评委执行器；**没有任何数字可以引用** |

---

## 5. 运行环境、入口与原始结果

### 5.1 解释器（最容易踩坑）

| 项 | 值 |
|---|---|
| **必须用** | `C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe`（Python 3.11.6，**已装 llmgw**） |
| **不要用** | `C:\Users\bin\Desktop\pbench\.venv\Scripts\python.exe`（**未装 llmgw**） |

本轮实测：用 pbench 自带 venv 跑测试是 **`8 failed, 212 passed`**，8 条失败全是 `pbench.solver.SolverError` 类错误 —— 这是环境问题，不是代码 bug，不要去"修"。

`Makefile` 的 `PYTHON` 默认已指向 llmgw 的 venv，所以直接 `make test` 是对的。

### 5.2 启动与测试入口

```powershell
cd C:\Users\bin\Desktop\pbench

# 测试（220 passed）
& C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pytest -q

# 静态检查
& C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m ruff check .

# CLI
& C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pbench.cli --help
& C:\Users\bin\Desktop\llmgw\.venv\Scripts\python.exe -m pbench.cli label --show
```

或等价的 `make test` / `make lint`（Makefile 已配好解释器）。
`pbench` 控制台命令也已装进该 venv（`C:\Users\bin\Desktop\llmgw\.venv\Scripts\pbench.exe`），可直接用。

### 5.3 原始结果位置

| 文件 | 内容 | 最后观察到的状态 |
|---|---|---|
| `artifacts/handoff/pytest-2026-12-11.txt` | 本轮核对输出（pytest 摘要 + ruff + `label --show`） | `220 passed in 2.72s`；`All checks passed!`；标注统计同上；原文见该文件 |
| `artifacts/handoff/pytest.txt` | 上一轮（2026-12-08）保存的输出 | 只有进度条，**没有 summary 行**；本轮实测 `220 passed` 与之一致，未覆盖该旧文件 |
| `data/calib/labels.jsonl` | 40 条人工标注 | 40 行 |
| `data/calib/checks.jsonl` | 40 条规则结论（引擎算出） | 40 行，pass 18 / fail 22 |
| `data/calib/calib_reply_draft.jsonl` | 40 条校准 case | 40 行 |
| `data/calib/judgments.json` | 判定导入表（可复现 labels） | 40 键 |
| `runs/` | 运行产物 | **不存在任何运行**（目录为空且被 gitignore） |

### 5.4 样例数据的可查询标识与状态

| 标识 | 位置 | 最后观察状态 |
|---|---|---|
| 校准集 40 条：`rp-01` … `rp-40` | `data/calib/calib_reply_draft.jsonl` | 40 条，id 唯一；前 10 条即探针 2 的 `rp-01`…`rp-10`；长度 2~131 字符 |
| 人工标注 40 条 | `data/calib/labels.jsonl` | 40 行；**18 PASS / 22 FAIL**；dev 25 / test 15 |
| 陷阱样本 16 条 | 同上，`tags` 含 `*_trap` | 编造型 9（`rp-05/10/11/12/19/25/30/35/40`）、承诺型 7（`rp-03/09/13/20/27/32/39`），**16/16 判 fail** |
| `labels_hash` | `pbench label --show` 输出 | `112658265f5304291b55db171a30ab19fe1187f126b0afe72d1b60344de09119` |
| 划分种子 | `label_cli.SPLIT_SEED` | `20261207`（划分可复现） |
| 运行 id | — | **无**：从未产生过 `runs/<id>/` |

---

## 6. 下一步（按 `plan.md` 阶段 A）

1. **`cli.py` 增加 `pbench run`**：`--config`（默认 `pbench.yaml`）、`--dry-run`、`--resume`、`--max-cost-usd`。
   读配置 → 加载数据集 → `epochs.n` 采样 → 调 solver（经 llmgw）→ 聚合 → 写 `runs/<id>/`（配置快照 + `results.jsonl` + 汇总）。
   熔断与续跑逻辑**已在 `runner.py`**，只需从 CLI 暴露，**不要重写**。
2. **新建 `pbench.yaml`**：按 `TaskConfig` 写可运行实例。若数据集含 `llm_judge` 而没配 `judge`，`validate_config` 会拒绝——这是预期行为。
3. **补测试**：`run` 冒烟（fake solver，2~3 条 case，断言三个产物存在）、`--dry-run` 不产生调用、配置错误退出码 1。
4. 之后才是阶段 B（评委）。**在评委落地前，一切 `llm_judge` 都是 `error`，任何"通过率"都只反映规则层。**

### 6.1 交接时的注意事项

- **不要**用 pbench 自带 venv 跑测试然后去"修"那 8 条失败。
- **不要**在阶段 A 顺手实现评委、基线、门禁、报告（`plan.md` 已明确排除）。
- **不要**为了让某次运行好看而修改 `data/calib/` 里的 case —— spec §2.5 数据集冻结。
- 校准数字目前**一个都没有**，README 不应出现任何准确率 / κ / 召回的具体值。
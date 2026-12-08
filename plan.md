# pbench · 实施计划（PLAN）

版本：v1.0 ｜ 对应规格：`specs/pbench/spec.md` ｜ 工期：4 个工作日
本文件只讲阶段、产出物与验收门，不含实现代码。

---

## 0. 起点（2026-12-08 核对结果，工作目录 `C:\Users\bin\Desktop\pbench`）

| 已有 | 状态 |
|---|---|
| `schema.py` | case / check 数据结构、`not_` 取反、JSONL 加载校验、数据集哈希 |
| `checks/` | 全部规则检查、`assert_set`、三态与短路 |
| `config.py` | `pbench.yaml` 加载与启动校验（含"评委不能自评"） |
| `solver.py` / `runner.py` / `cache.py` | 两种被测对象、并发、生成缓存、预算熔断、`--resume` |
| `verdict.py` / `metrics.py` | 样本→case→运行指标、Wilson、符号检验、`pass@k` / `pass^k`、coverage |
| `label_cli.py` / `cli.py` | 盲标工具；CLI **只有 `version` 与 `label`** |
| 数据 | 40 条校准集 + 规则结论 + 人工标注（dev 25 / test 15） |
| 测试 | **220 passed**（须用 llmgw 的 venv，见下） |

**解释器约定**：pbench 自带 `.venv` 未装 llmgw，用它跑测试会是 8 failed / 212 passed，失败原因统一为 `SolverError: 需要安装 llmgw`。真实结果是 Makefile 默认解释器 `C:/Users/bin/Desktop/llmgw/.venv/Scripts/python` 下的 **220 passed**。

**未创建**：`baseline`、`compare`、`gate`、`judge`（执行器）、`calibrate`、`report`；`runs/` 不存在，`baselines/` 与 `calibration/` 为空。

**关键缺口**：`Runner(judge=None)` 时 `llm_judge` 一律记 `error`——评委执行器不存在，现在只能跑规则检查。其次是没有 `pbench run`，"一条命令跑完"尚未成立。

---

## 1. 阶段划分

### 阶段 A：评测入口（Day 1，约 1 天）

`solver` / `runner` / `verdict` / `metrics` 已就绪，缺的是把它们串起来的命令。

- 在 `cli.py` 增加 `pbench run`：读配置 → 加载数据集 → 采样 n 次 → 调 solver → 聚合 → 写 `runs/<id>/`。
- `pbench run --dry-run`：只校验配置与数据集，不调模型、不花钱。
- 运行目录 `runs/<id>/`：配置快照、逐样本结果、汇总指标。
- 预算熔断与 `--resume` 已在 `runner.py` 内实现，此阶段只需从 CLI 暴露参数。

**门 A**：用现有数据集与 fake solver 跑完一次，得到 case 通过率与失败清单；`--dry-run` 在配置错误时给出可定位报错；超预算时退出码为 1 且结果保留。

### 阶段 B：评委执行器（Day 2，约 1 天）

- 新增 `judge.py`：按 `JudgeConfig` 的组经 llmgw 调用，提示词来自配置；返回逐条布尔值。
- 替换 `Runner(judge=None)` 的空位；`llm_judge` 才有真实判定。
- 评委调用结果缓存（`scope="judge"`，结构与生成缓存同源）；同一"输出 + 判定标准"不重复付费。
- 运行时校验：评委组 ≠ solver 组（配置层已有，运行层需再确认一次）；未配评委而数据集含 `llm_judge` 时拒绝运行。
- 评委不可解析或调用失败 → 记 error，不记 pass。

**门 B**：构造三类用例——规则全过但评委判 fail、评委调用失败、评委返回格式错误——分别得到 fail / error / error；断言 error 不计入通过；断言评委缓存生效。

### 阶段 C：基线与门禁（Day 3，约 1 天）

- `baseline`：`pbench baseline save`，落 `baselines/`，含数据集哈希、配置、逐 case 结果、指标。
- `compare`：只对两边都跑过的同一批 case 做配对符号检验；数据集哈希 / n / min_pass 不一致时**拒绝比较**。
- `gate`：G1~G5 按 `GateConfig` 的阈值判定，退出码 0 / 100 / 1 严格区分。
- `pbench run` 接入 `--baseline` 与门禁。

**门 C**：构造"must_pass 退化"→ 退出码 100；构造"评委不可用"→ 退出码 1；构造"通过"→ 0；构造"数据集改了一行"→ 比较被拒绝。

### 阶段 D：校准与报告（Day 4，约 1 天）

- `label_cli` 已有，本阶段不再重写；补其与校准流程的衔接。
- `calibrate`：算准确率、κ、fail 召回（单列编造型子集）、自助法置信区间；5 项偏差检测。
- 时效绑定：记录评委模型与提示词指纹，任一变化即标"未校准"。
- `report`：头部披露项、退化与修复清单、错误样本、并排 diff、度量面板。

**门 D**：用现有 40 条校准集产出完整校准报告；把评委提示词改一个字后，报告立即显示"未校准"；编造型子集召回被单独列出。

---

## 2. 依赖与顺序

```
A 入口 ──> B 评委 ──> C 基线门禁 ──> D 校准报告
```

- B 必须在 C 之前：门禁的"无新增 error"规则依赖评委 error 的正确语义；评委未接入时，门禁会把全部 `llm_judge` 记成 error，指标没有意义。
- D 的校准依赖 A 的逐样本结果格式稳定；若 A 的结果结构改动，校准脚本需同步。

---

## 3. 交付物清单

| 类型 | 内容 |
|---|---|
| 代码 | `pbench run` 命令、`judge`、`baseline`、`compare`、`gate`、`calibrate`、`report` |
| 配置 | `pbench.yaml`（含 `headline`、`judge`、`gate`、`parse.mode`）——**目前仓库里还没有这个文件** |
| 数据 | 校准集已有 40 条；正式评测集 50~100 条尚未整理 |
| 产物 | `runs/<id>/`、`baselines/` |
| 文档 | README、报告样例、门禁规则说明 |

---

## 4. 明确不做（与规格 §3.2 一致）

多评委投票合并、JUnit 输出、Web 界面。评审时若出现这些内容的实现，按超出范围处理。

---

## 5. 风险与对策

| 风险 | 对策 | 触发信号 |
|---|---|---|
| 评委"自己判自己" | 启动校验模型组不相交 | 配置里 solver 与 judge 指向同一组 |
| error 被当成 pass | 三态语义单测 + 报告单列 error | 通过率异常偏高且覆盖率低 |
| 改 case 迁就 prompt | 数据集哈希 + 修改需记录原因 | 基线对比前哈希不一致 |
| 小样本结论过度自信 | 强制给出 Wilson 区间 | 报告只有点估计 |

---

## 6. 人工准备

**已完成**：40 条盲标校准集（`data/calib/labels.jsonl`，dev 25 / test 15，seed 可复现；18 PASS / 22 FAIL，陷阱 16 条，其中编造型 9 条 ≥ 要求的 8 条）。

**仍需完成**：
1. 整理 50~100 条正式评测 case（真实日志占比 ≥ 50%，合成不超过 20%）——目前只有校准集与探针模板。
2. 写 `pbench.yaml`：`task`、`dataset`、`solver`、`headline`、`judge`、`gate`、`parse.mode`。
3. 确认评委模型与被测模型不同，且两者都能经 llmgw 调用。
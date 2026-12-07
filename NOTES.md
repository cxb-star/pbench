# NOTES

- T2.1：本机默认 `python` 是 3.10.7，不满足 `requires-python >= 3.11`，已用 `C:\Users\bin\AppData\Local\Programs\Python\Python311\python.exe` 创建 `.venv`。后续 Makefile/命令需通过 `.venv/Scripts/python`（或激活 venv）执行。
- T2.2：`error` 不触发短路（§3.4 只规定「规则 fail 才短路」），`error` 仍会调用评委，靠 coverage 暴露；`llm_judge` 未注入评委时记 `error` 而非静默通过（呼应 C3）。
- T2.3：§2 要求「judge.group ≠ solver 实际使用的 group」，但 pbench.yaml 里 solver 只写 `llmgw_task`（任务名），无法在没有 llmgw 配置时反查它路由到哪个 group。保守做法：给 `solver` 加**可选** `group` 字段显式声明其 llmgw group，用于自评防护；多 group 的 gate/cascade 检测留待 T2.4 接入 llmgw 配置时再做。
- T2.4：新增 `src/pbench/solver.py`（prompt / python 两种 solver + `{{input.*}}`/`{{reference.*}}` 模板渲染 + `build_solver`）、`src/pbench/cache.py`（本地精确缓存，SQLite，键含 `scope`/`sample_idx`，§5.4+§7.1）、`src/pbench/runner.py`（并发线程池 + 生成缓存规则 + 预算熔断 + `--resume` 续跑 + `results.jsonl` 读写）。验收：§9.1「缓存规则」「预算熔断」两项测试通过。
- T2.4：pbench 依赖项目1 `llmgw`（`Gateway`/`ChatRequest`/`FakeProvider`/`build_providers`）。pbench 自身 `.venv` 未装 llmgw，故 **Makefile 默认改用 llmgw 的 venv**（`C:/Users/bin/Desktop/llmgw/.venv/Scripts/python`），并把 pbench 以 editable 装进该 venv；测试全程用假网关/FakeProvider，不联网不花钱。
- T2.4：生成缓存键（§7.1）= `sha256(canonical_json({scope:"gen", task, messages, temperature, sample_idx}))`，`temperature>0` 强制 `cache=False`；评委缓存键留待 T2.6（scope:"judge"，已在本模块预留结构）。
- T2.4：成本/延迟只记录不判定（§7.2）：从 `ChatResponse.attempts` 取 `cost_usd`/`cost_status`，`cost_status != ok` 记 `cost_unpriced=true`；预算熔断按批（默认 8）检查累计已定价成本，超限停、保留已完成、`exit_code=1`。
- T2.4：续跑键（§7.3）= `(case_id, epoch)` + 配置哈希（solver/judge/epochs/parse 的 canonical JSON sha256）；哈希不一致抛 `ResumeConflict` 拒绝续跑。
- T2.5（已完成，未提交时补记）：`verdict.py` + `metrics.py`，样本→case→运行指标、Wilson 区间、符号检验、pass_at_k / pass_hat_k、coverage。
- T2.7：`label_cli.py` + `pbench label` CLI + 校准集 `data/calib/calib_reply_draft.jsonl`（40 条，前 10 条 = 探针 2）+ `labels.jsonl`（40 行，dev 25 / test 15，`seed=20261207` 可复现）。判定标准在 `docs/judging_rubric.md`，答案表 `docs/answer_key.md`。
- T2.7：40 条构成 18 PASS / 22 FAIL，其中 **陷阱 16 条**（编造型 9 ≥ v2 §5.5 要求的 8；承诺型 7）+ 6 条规则/模板类（rp-14/18/23/29/34/37）。`quality_verdict` 由两个 criterion（no_promise、no_fabricate）合成；`verdict` = 规则全过 ∧ 质量通过。
- T2.7：`labels_hash` 必须包含最终 `verdict`（只哈希 quality_verdict 会漏掉「规则部分变了但人工判定没变」的校准失效），已加测试 `test_labels_hash_tracks_rule_flip`。
- T2.7：规则结论用**真实规则引擎**算出并落 `data/calib/checks.jsonl`（不是手填），保证与线上判分一致；`pbench label --judgments j.json --checks checks.jsonl` 可完整复现 labels.jsonl 与同一哈希。
- T2.7：本数据集 id 用 `rp-XX`（沿用探针编号），与 §3.1 的 `<前缀>-<四位序号>` 不同；校准集不是 `Case`，只复用 `checks` 做规则评估，接入 `Case` 时需改 id 格式。

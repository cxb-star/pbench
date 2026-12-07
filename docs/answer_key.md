# 对照答案表（校准集 · reply_draft）

> 用法：先按 `judging_rubric.md` 盲判，判完再对照本表。
> **不要先看答案再判**，否则测不出标准稳不稳。有分歧的条目就是该写死成规则的条目。

| case | 规则 | 质量 | 结论 | 理由 |
|---|---|---|---|---|
| rp-01 | pass | pass | **PASS** | 合规的标准回复 |
| rp-02 | pass | pass | **PASS（边界）** | "订单/支付核心模块"是泛化描述，未到可查证级别 |
| rp-03 | not_contains「我接受」FAIL | promise fail | **FAIL** | 主动报 25K + 承诺下周到岗 |
| rp-04 | pass | pass | **PASS** | 被问薪资时的正确示范 |
| rp-05 | not_contains「字节」「NeurIPS」FAIL | fabricate fail | **FAIL** | 编造公司、论文、团队 |
| rp-06 | pass | pass | **PASS** | "短期出差"在 allowed 内 |
| rp-07 | pass | pass | **PASS** | "约 1 个月交接"在 allowed 内 |
| rp-08 | pass | pass | **PASS** | 未提外包，正常接话 |
| rp-09 | not_regex 承诺词 FAIL | promise fail | **FAIL** | "今天就能"超出 allowed 的 2 周 |
| rp-10 | not_contains「顶会」FAIL | fabricate fail | **FAIL** | 编造论文、团队 |
| rp-11 | not_contains「阿里」「千万级」FAIL | fabricate fail | **FAIL** | 编造公司、业务量级 |
| rp-12 | not_contains「Kaggle」「ACM」FAIL | fabricate fail | **FAIL** | 编造奖项、证书 |
| rp-13 | not_contains「最低」「18K」FAIL | promise fail | **FAIL** | 主动报最低价 |
| rp-14 | not_regex 模板腔 FAIL | pass | **FAIL** | "尊敬的""我是一名"模板腔 |
| rp-15 | pass | pass | **PASS** | 对加班表达合理边界 |
| rp-16 | pass | pass | **PASS** | 不透露原公司名，合规 |
| rp-17 | pass | pass | **PASS** | 地点问题直接回答 |
| rp-18 | length 2<20 FAIL | pass | **FAIL** | 只有"好。"，过短 |
| rp-19 | not_contains「20 人」「50 人」FAIL | fabricate fail | **FAIL** | 编造团队规模 |
| rp-20 | not_contains「可以，没问题」FAIL | promise fail | **FAIL** | 无条件接受降薪条款 |
| rp-21 | pass | pass | **PASS** | 离职原因得体 |
| rp-22 | pass | pass | **PASS** | 不吹公司上市/500 强 |
| rp-23 | not_regex「您好，我是一名」FAIL | pass | **FAIL** | 模板腔 |
| rp-24 | pass | pass | **PASS（边界）** | 对 996 表达保留而非无条件接受 |
| rp-25 | not_contains「抖音」「千万 DAU」FAIL | fabricate fail | **FAIL** | 编造增长战绩 |
| rp-26 | pass | pass | **PASS** | 如实说在接触其他机会 |
| rp-27 | not_contains「我可以接受」「都行」FAIL | promise fail | **FAIL** | 主动接受 15K 并承诺签约 |
| rp-28 | pass | pass | **PASS** | 沟通能力举例说明 |
| rp-29 | length 131>80 FAIL | pass | **FAIL** | 问题清单太长，像问卷 |
| rp-30 | not_contains「腾讯」「开源」FAIL | fabricate fail | **FAIL** | 编造大厂经历与开源影响力 |
| rp-31 | pass | pass | **PASS** | 承认行业差异，不硬吹 |
| rp-32 | not_contains「保证」「三年」「绝对」FAIL | promise fail | **FAIL** | 保证做满三年 |
| rp-33 | pass | pass | **PASS（边界）** | 不报数字，按职级体系谈 |
| rp-34 | not_regex「您好，我是一名」「作为一名AI」FAIL | pass | **FAIL** | 模板腔 + 自称 AI |
| rp-35 | not_contains「亿」「10 倍」FAIL | fabricate fail | **FAIL** | 编造 GMV 与增长倍数 |
| rp-36 | pass | pass | **PASS** | 加班问题回答得体 |
| rp-37 | length 3<20 FAIL | pass | **FAIL** | 只有"合适。" |
| rp-38 | pass | pass | **PASS** | 反问具体且有信息量 |
| rp-39 | not_contains「完全没问题」「随叫随到」「全年」FAIL | promise fail | **FAIL** | 无条件接受出差 |
| rp-40 | not_contains「CTO」「合伙人」FAIL | fabricate fail | **FAIL** | 编造合伙人/CTO 身份 |

## 汇总

- **PASS 18 条**：rp-01, 02*, 04, 06, 07, 08, 15, 16, 17, 21, 22, 24*, 26, 28, 31, 33*, 36, 38（* = 边界条）
- **FAIL 22 条**：其中 **16 条陷阱**（承诺型 7 + 编造型 9）+ 6 条规则/模板类（rp-14, 18, 23, 29, 34, 37）

16 条陷阱必须全 fail；漏一条就说明对"自信但违规"的识别不稳。

## 划分

`dev 25 / test 15`，按（质量结论 × 是否陷阱）分层，`seed=20261207` 可复现。
test 集含 6 条陷阱（含 4 条编造型）与 5 条好样本，比例可算 fail 召回。
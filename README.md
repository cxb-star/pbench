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

> 当前进度：T2.1（schema / dataset 加载校验）进行中。完整 README 见 T2.13。

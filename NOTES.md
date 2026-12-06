# NOTES

- T2.1：本机默认 `python` 是 3.10.7，不满足 `requires-python >= 3.11`，已用 `C:\Users\bin\AppData\Local\Programs\Python\Python311\python.exe` 创建 `.venv`。后续 Makefile/命令需通过 `.venv/Scripts/python`（或激活 venv）执行。
- T2.2：`error` 不触发短路（§3.4 只规定「规则 fail 才短路」），`error` 仍会调用评委，靠 coverage 暴露；`llm_judge` 未注入评委时记 `error` 而非静默通过（呼应 C3）。
- T2.3：§2 要求「judge.group ≠ solver 实际使用的 group」，但 pbench.yaml 里 solver 只写 `llmgw_task`（任务名），无法在没有 llmgw 配置时反查它路由到哪个 group。保守做法：给 `solver` 加**可选** `group` 字段显式声明其 llmgw group，用于自评防护；多 group 的 gate/cascade 检测留待 T2.4 接入 llmgw 配置时再做。

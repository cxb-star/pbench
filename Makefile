# 默认用项目1 llmgw 的 venv（已装 llmgw，pbench 测试需要它）；可用 PYTHON=... 覆盖
PYTHON ?= C:/Users/bin/Desktop/llmgw/.venv/Scripts/python

.PHONY: install test lint

install:
	$(PYTHON) -m pip install -e ".."
	$(PYTHON) -m pip install -e "$(CURDIR)"

test:
	$(PYTHON) -m pytest

lint:
	$(PYTHON) -m ruff check .

"""config.py 的加载与启动校验测试（T2.3）。

依据：项目2-pbench设计-v2.md §2。验收：每条校验都有一个“应该报错”的测试。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml

from pbench.config import (
    ConfigError,
    TaskConfig,
    load_config,
    parse_headline,
    validate,
    validate_config,
    validate_dataset,
)
from pbench.dataset import load_dataset

VALID_CONFIG = {
    "task": "greeting_gen",
    "dataset": "data/greeting_gen.jsonl",
    "solver": {
        "type": "prompt",
        "prompt": "prompts/greeting_gen.v2.md",
        "llmgw_task": "greeting_gen",
        "temperature": 0.7,
    },
    "epochs": {"n": 5, "min_pass": 4, "must_pass_min_pass": 5},
    "headline": "pass_hat_3",
    "parse": {"mode": "strict"},
    "judge": {
        "group": "judge_strong",
        "prompt": "prompts/judge/greeting_quality.v1.md",
        "require_calibrated": True,
    },
    "gate": {},
    "baseline": "baselines/greeting_gen.json",
}


def write_config(tmp_path: Path, data, name: str = "pbench.yaml") -> Path:
    path = tmp_path / name
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return path


def config_data(**overrides) -> dict:
    data = copy.deepcopy(VALID_CONFIG)
    for key, value in overrides.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    return data


def make_dataset(tmp_path: Path, checks, case_id: str = "gr-0001"):
    case = {
        "id": case_id,
        "input": {"jd_title": "后端工程师"},
        "tags": ["backend"],
        "checks": checks,
    }
    path = tmp_path / "data.jsonl"
    path.write_text(json.dumps(case, ensure_ascii=False) + "\n", encoding="utf-8")
    return load_dataset(path)


# ---------------------------------------------------------------- 结构加载


def test_load_valid_config(tmp_path: Path) -> None:
    path = write_config(tmp_path, VALID_CONFIG)

    config = load_config(path)

    assert isinstance(config, TaskConfig)
    assert config.task == "greeting_gen"
    assert config.solver.type == "prompt"
    assert config.solver.prompt == "prompts/greeting_gen.v2.md"
    assert config.epochs.n == 5
    assert config.epochs.min_pass == 4
    assert config.epochs.must_pass_min_pass == 5
    assert config.headline == "pass_hat_3"
    assert config.judge.group == "judge_strong"
    assert config.judge.panel == []
    assert config.judge.panel_reducer == "all_pass"
    assert config.gate.min_coverage == 0.95


def test_load_defaults_filled(tmp_path: Path) -> None:
    data = config_data()
    for key in ("parse", "gate", "defaults", "judge", "baseline"):
        data.pop(key, None)
    path = write_config(tmp_path, data)

    config = load_config(path)

    assert config.parse.mode == "strict"
    assert config.defaults.checks == []
    assert config.judge is None
    assert config.gate.max_net_regressions == 3


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as ei:
        load_config(tmp_path / "nope.yaml")

    assert "不存在" in str(ei.value)


def test_bad_yaml_syntax(tmp_path: Path) -> None:
    path = tmp_path / "pbench.yaml"
    path.write_text("task: [unclosed\n", encoding="utf-8")

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "YAML" in str(ei.value)


def test_non_mapping_yaml(tmp_path: Path) -> None:
    path = tmp_path / "pbench.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "映射" in str(ei.value)


@pytest.mark.parametrize("field", ["task", "dataset", "solver", "headline"])
def test_missing_required_top_field(tmp_path: Path, field: str) -> None:
    data = config_data(**{field: None})
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert field in str(ei.value)


def test_extra_top_field_rejected(tmp_path: Path) -> None:
    data = config_data(task_name="x")
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "task_name" in str(ei.value)


# ---------------------------------------------------------------- solver


def test_solver_prompt_requires_prompt(tmp_path: Path) -> None:
    data = config_data()
    data["solver"] = {"type": "prompt", "llmgw_task": "greeting_gen"}
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "prompt" in str(ei.value)


def test_solver_python_requires_entry(tmp_path: Path) -> None:
    data = config_data()
    data["solver"] = {"type": "python"}
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "entry" in str(ei.value)


def test_solver_invalid_type(tmp_path: Path) -> None:
    data = config_data()
    data["solver"] = {"type": "agent", "prompt": "p.md"}
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "type" in str(ei.value)


# ---------------------------------------------------------------- headline


@pytest.mark.parametrize("bad", ["pass_hat_x", "pass_at_", "foo", "pass_hat_0", "pass_hat_3_extra"])
def test_headline_invalid_format(tmp_path: Path, bad: str) -> None:
    path = write_config(tmp_path, config_data(headline=bad))

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "headline" in str(ei.value)


def test_parse_headline() -> None:
    assert parse_headline("case_pass_rate") == ("case_pass_rate", None)
    assert parse_headline("sample_pass_rate") == ("sample_pass_rate", None)
    assert parse_headline("pass_at_3") == ("pass_at", 3)
    assert parse_headline("pass_hat_5") == ("pass_hat", 5)


# ---------------------------------------------------------------- 枚举字段


def test_parse_mode_invalid(tmp_path: Path) -> None:
    data = config_data()
    data["parse"] = {"mode": "fuzzy"}
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "mode" in str(ei.value)


def test_panel_reducer_invalid(tmp_path: Path) -> None:
    data = config_data()
    data["judge"]["panel_reducer"] = "any"
    path = write_config(tmp_path, data)

    with pytest.raises(ConfigError) as ei:
        load_config(path)

    assert "panel_reducer" in str(ei.value)


# ---------------------------------------------------------------- §2 启动校验


def test_min_pass_gt_n(tmp_path: Path) -> None:
    data = config_data(epochs={"n": 3, "min_pass": 4, "must_pass_min_pass": 3})
    config = load_config(write_config(tmp_path, data))

    errors = validate_config(config)

    assert any("min_pass" in e and "> epochs.n" in e for e in errors)


def test_must_pass_min_pass_gt_n(tmp_path: Path) -> None:
    data = config_data(epochs={"n": 3, "min_pass": 3, "must_pass_min_pass": 5})
    config = load_config(write_config(tmp_path, data))

    errors = validate_config(config)

    assert any("must_pass_min_pass" in e for e in errors)


def test_epochs_valid_ok(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, config_data()))

    assert validate_config(config) == []


def test_headline_k_gt_n(tmp_path: Path) -> None:
    epochs = {"n": 2, "min_pass": 2, "must_pass_min_pass": 2}
    data = config_data(headline="pass_hat_3", epochs=epochs)
    config = load_config(write_config(tmp_path, data))

    errors = validate_config(config)

    assert any("headline" in e and "k=3" in e for e in errors)


def test_headline_k_eq_n_ok(tmp_path: Path) -> None:
    epochs = {"n": 3, "min_pass": 2, "must_pass_min_pass": 3}
    data = config_data(headline="pass_at_3", epochs=epochs)
    config = load_config(write_config(tmp_path, data))

    assert validate_config(config) == []


def test_headline_rate_no_k_check(tmp_path: Path) -> None:
    epochs = {"n": 1, "min_pass": 1, "must_pass_min_pass": 1}
    data = config_data(headline="case_pass_rate", epochs=epochs)
    config = load_config(write_config(tmp_path, data))

    assert validate_config(config) == []


def test_judge_group_equals_solver_group(tmp_path: Path) -> None:
    data = config_data()
    data["solver"]["group"] = "judge_strong"  # 与 judge.group 相同
    config = load_config(write_config(tmp_path, data))

    errors = validate_config(config)

    assert any("不能等于 solver.group" in e for e in errors)


def test_judge_group_differs_solver_group_ok(tmp_path: Path) -> None:
    data = config_data()
    data["solver"]["group"] = "gen_strong"
    config = load_config(write_config(tmp_path, data))

    assert validate_config(config) == []


def test_solver_without_group_skips_check(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, config_data()))

    assert validate_config(config) == []


# ---------------------------------------------------------------- 数据集交叉校验


def test_llm_judge_without_judge(tmp_path: Path) -> None:
    data = config_data(judge=None)
    config = load_config(write_config(tmp_path, data))
    dataset = make_dataset(tmp_path, [{"type": "llm_judge", "criteria": ["自然"]}])

    errors = validate_dataset(config, dataset)

    assert any("llm_judge" in e and "未配置 judge" in e for e in errors)


def test_llm_judge_with_judge_ok(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, config_data()))
    dataset = make_dataset(tmp_path, [{"type": "llm_judge", "criteria": ["自然"]}])

    assert validate_dataset(config, dataset) == []


def test_not_llm_judge_also_counts_as_judge_usage(tmp_path: Path) -> None:
    data = config_data(judge=None)
    config = load_config(write_config(tmp_path, data))
    dataset = make_dataset(tmp_path, [{"type": "not_llm_judge", "criteria": ["自然"]}])

    errors = validate_dataset(config, dataset)

    assert any("未配置 judge" in e for e in errors)


def test_defaults_unregistered_type(tmp_path: Path) -> None:
    data = config_data()
    data["defaults"] = {"checks": [{"type": "made_up"}]}
    config = load_config(write_config(tmp_path, data))
    dataset = make_dataset(tmp_path, [{"type": "contains", "value": "Python"}])

    errors = validate_dataset(config, dataset)

    assert any("made_up" in e and "未注册" in e for e in errors)


def test_no_llm_judge_without_judge_ok(tmp_path: Path) -> None:
    data = config_data(judge=None)
    config = load_config(write_config(tmp_path, data))
    dataset = make_dataset(tmp_path, [{"type": "contains", "value": "Python"}])

    assert validate_dataset(config, dataset) == []


def test_validate_combines_all(tmp_path: Path) -> None:
    # 同时触发 config 校验和 dataset 校验两类错误
    data = config_data(judge=None, epochs={"n": 2, "min_pass": 5, "must_pass_min_pass": 2})
    config = load_config(write_config(tmp_path, data))
    dataset = make_dataset(tmp_path, [{"type": "llm_judge", "criteria": ["自然"]}])

    errors = validate(config, dataset)

    assert any("min_pass" in e for e in errors)  # config 类
    assert any("未配置 judge" in e for e in errors)  # dataset 类

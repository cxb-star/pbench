"""Runner：并发、缓存、预算熔断与续跑（v2 §7.1、§7.3、§8.1）。

``Runner`` 把 solver 的输出喂给 :mod:`pbench.checks.rules` 评估每个
``(case, epoch)``，并按 §7/§8 的规则管理：

- 并发：``max_concurrency`` 限流的线程池（网关调用可阻塞）。
- 生成缓存（§7.1）：``temperature == 0`` 时缓存，键含 ``sample_idx``；``> 0`` 强制绕过。
- 预算熔断（§7.3）：每批（默认 8 样本）发起前检查累计已定价成本；超限即停、
  保留已完成结果、``exit_code = 1`` 并提示 ``--resume``。
- 续跑（§7.3）：键 ``(case_id, epoch)``；配置哈希（solver/judge/epochs/parse）
  与上次不一致时拒绝续跑（:class:`ResumeConflict`）。

成本与延迟只记录不判定（§7.2）：每个样本记生成与评委的 ``cost_usd`` /
``cost_status`` / ``latency_ms``；``cost_status != ok`` 的调用记 ``cost_unpriced``。
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pbench.cache import CacheKey, LocalCache
from pbench.checks.rules import (
    CheckResult,
    JudgeFn,
    compute_verdict,
    evaluate_case,
)
from pbench.schema import Case

#: 批大小：预算检查的粒度（§7.3 默认 8）。
DEFAULT_BATCH = 8


class ResumeConflict(Exception):
    """``--resume`` 时配置哈希与上次运行不一致，拒绝续跑（§7.3）。"""


@dataclass(frozen=True, slots=True)
class SampleResult:
    """一个 ``(case, epoch)`` 的完整结果（§8.1 results.jsonl 一行）。"""

    case_id: str
    epoch: int
    output: str
    verdict: str
    checks: list[CheckResult]
    tags: list[str]
    gen: dict[str, Any] = field(default_factory=dict)
    judge: dict[str, Any] = field(default_factory=dict)
    parse_ok: bool = True
    cost_unpriced: bool = False

    def to_row(self, run_id: str) -> dict[str, Any]:
        row: dict[str, Any] = {
            "run_id": run_id,
            "case_id": self.case_id,
            "epoch": self.epoch,
            "tags": list(self.tags),
            "output": self.output,
            "parse_ok": self.parse_ok,
            "checks": [c.model_dump() for c in self.checks],
            "verdict": self.verdict,
        }
        if self.gen:
            row["gen"] = dict(self.gen)
        if self.judge:
            row["judge"] = dict(self.judge)
        if self.cost_unpriced:
            row["cost_unpriced"] = True
        return row


@dataclass
class RunOutcome:
    """一次 ``run`` 的汇总；``exit_code`` 0=完成、1=预算熔断（100=有失败由 gate 层定）。"""

    samples: list[SampleResult]
    budget_hit: bool = False
    missing: list[tuple[str, int]] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return 1 if self.budget_hit else 0

    def priced_cost(self) -> float:
        total = 0.0
        for sample in self.samples:
            for block in (sample.gen, sample.judge):
                if block and block.get("cost_status") == "ok":
                    total += float(block.get("cost_usd") or 0.0)
        return total


class _CacheGate:
    """线程内「同键去重」：同一 (case, epoch) 并发下只发一次网关请求。"""

    def __init__(self) -> None:
        self._locks: dict[CacheKey, threading.Lock] = {}
        self._master = threading.Lock()

    def lock_for(self, key: CacheKey) -> threading.Lock:
        with self._master:
            return self._locks.setdefault(key, threading.Lock())


class Runner:
    """并发执行 (case × epoch) 样本的 runner。

    - ``gateway``：项目1 网关（``type: prompt`` 必需）；``None`` 时 ``type: python`` 才可用。
    - ``judge``：``JudgeFn``（T2.6 提供；为 ``None`` 时 ``llm_judge`` 记 ``error``）。
    - ``resume_from``：上一次的结果行（dict，``to_row`` 形状），只补跑缺失的
      ``(case_id, epoch)``；配置哈希不一致抛 :class:`ResumeConflict`。
    - ``config_hash``：续跑比对用（§7.3：solver / judge / epochs / parse）。
    """

    def __init__(
        self,
        solver: Any,
        config: Any,
        *,
        gateway: Any = None,
        judge: JudgeFn | None = None,
        cache: LocalCache | None = None,
        max_concurrency: int = 4,
        batch_size: int = DEFAULT_BATCH,
        resume_from: list[dict[str, Any]] | None = None,
        config_hash: str | None = None,
        run_id: str = "run",
        schema_dir: str | None = None,
    ) -> None:
        self.solver = solver
        self.config = config
        self.gateway = gateway
        self.judge = judge
        self.cache = cache
        self.max_concurrency = max(1, int(max_concurrency))
        self.batch_size = max(1, int(batch_size))
        self.resume_from = resume_from or []
        self.config_hash = config_hash
        self.run_id = run_id
        self.schema_dir = schema_dir
        self._dedup = _CacheGate()
        self._results: dict[tuple[str, int], SampleResult] = {}
        self._budget_locked = threading.Lock()

    # ---------------------------------------------------------------- 配置哈希

    @staticmethod
    def compute_config_hash(config: Any) -> str:
        """§7.3 续跑键：solver / judge / epochs / parse 的规范 JSON 哈希。"""
        import hashlib

        def dump(obj: Any) -> Any:
            if hasattr(obj, "model_dump"):
                return obj.model_dump()
            return obj

        payload = {
            "solver": dump(config.solver),
            "judge": dump(config.judge) if config.judge else None,
            "epochs": dump(config.epochs),
            "parse": dump(config.parse),
        }
        blob = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def _check_resume(self) -> None:
        if self.resume_from and self.config_hash:
            recorded = [
                row.get("config_hash") for row in self.resume_from if row.get("config_hash")
            ]
            if recorded and any(h != self.config_hash for h in recorded):
                raise ResumeConflict(
                    "配置哈希与上次运行不一致，拒绝续跑"
                    "（§7.3：续跑键需 (case_id, epoch) + 配置一致）"
                )

    # ---------------------------------------------------------------- 执行

    def _todo(self, cases: list[Case]) -> list[tuple[Case, int]]:
        """(case, epoch) 任务列表；续跑时跳过已有结果的键。"""
        epochs = self.config.epochs.n
        done = {(r["case_id"], int(r.get("epoch", 0))) for r in self.resume_from}
        todo: list[tuple[Case, int]] = []
        for case in cases:
            for epoch in range(epochs):
                if (case.id, epoch) not in done:
                    todo.append((case, epoch))
        self._load_resume(done)
        return todo

    def _load_resume(self, done: set[tuple[str, int]]) -> None:
        for row in self.resume_from:
            key = (row["case_id"], int(row.get("epoch", 0)))
            if key not in done:
                continue
            checks = [CheckResult.model_validate(c) for c in row.get("checks", [])]
            self._results[key] = SampleResult(
                case_id=row["case_id"],
                epoch=int(row.get("epoch", 0)),
                output=row.get("output", ""),
                verdict=row.get("verdict", "pass"),
                checks=checks,
                tags=list(row.get("tags", [])),
                gen=dict(row.get("gen") or {}),
                judge=dict(row.get("judge") or {}),
                parse_ok=row.get("parse_ok", True),
                cost_unpriced=bool(row.get("cost_unpriced", False)),
            )

    def run(self, cases: list[Case]) -> RunOutcome:
        self._check_resume()
        todo = self._todo(cases)

        processed: list[SampleResult] = []
        for i in range(0, len(todo), self.batch_size):
            if self._budget_exhausted():
                return self._collect(todo, processed, budget_hit=True)
            batch = todo[i : i + self.batch_size]
            self._run_batch(batch)
            for case, _ in batch:
                sample = self._results.get((case.id, _))
                if sample is not None:
                    processed.append(sample)
            if self._budget_exhausted():
                return self._collect(todo, processed, budget_hit=True)

        return self._collect(todo, processed, budget_hit=False)

    def _run_batch(self, batch: list[tuple[Case, int]]) -> None:
        def _work(item: tuple[Case, int]) -> None:
            case, epoch = item
            text, gen_meta, unpriced = self._generate(case, epoch)
            results = evaluate_case(
                text,
                case,
                parse_mode=self.config.parse.mode,
                schema_dir=self.schema_dir,
                judge_fn=self.judge,
            )
            verdict = compute_verdict(results)
            with self._budget_locked:
                self._results[(case.id, epoch)] = SampleResult(
                    case_id=case.id,
                    epoch=epoch,
                    output=text,
                    verdict=verdict,
                    checks=results,
                    tags=list(case.tags),
                    gen=gen_meta,
                    judge=self._judge_meta(),
                    parse_ok=self._parse_ok(results),
                    cost_unpriced=unpriced,
                )

        if self.max_concurrency == 1 or len(batch) == 1:
            for item in batch:
                _work(item)
            return
        with ThreadPoolExecutor(max_workers=self.max_concurrency) as pool:
            futures = [pool.submit(_work, item) for item in batch]
            for future in as_completed(futures):
                future.result()

    def _judge_meta(self) -> dict[str, Any]:
        if not self.judge or not self.config.judge:
            return {}
        return {
            "group": self.config.judge.group,
            "prompt_hash": self._prompt_hash(self.config.judge.prompt),
            "cost_usd": 0.0,
            "cost_status": "no_usage",
            "cache_hit": False,
            "panel": [],
        }

    def _prompt_hash(self, prompt_path: str) -> str:
        import hashlib

        resolved = Path(self._base_dir()) / prompt_path
        if resolved.is_file():
            return hashlib.sha256(resolved.read_bytes()).hexdigest()
        return hashlib.sha256(prompt_path.encode("utf-8")).hexdigest()

    def _base_dir(self) -> Path:
        base = getattr(self.config, "base_dir", None)
        return Path(base) if base else Path.cwd()

    def _parse_ok(self, results: list[CheckResult]) -> bool:
        for r in results:
            if r.type == "json_valid" and r.status == "fail":
                return False
        return True

    # ---------------------------------------------------------------- 生成 + 缓存

    def _generate(self, case: Case, epoch: int) -> tuple[str, dict[str, Any], bool]:
        solver_type = getattr(self.solver, "type", "prompt")
        if solver_type == "python":
            text = self.solver.run(case, None)
            return (
                text,
                {"group": None, "deployment": None, "cost_usd": 0.0, "cost_status": "ok"},
                False,
            )

        temperature = self.solver.temperature
        cache_hit = False
        if temperature == 0.0 and self.cache is not None:
            # §7.1：temp==0 才缓存；键含 sample_idx（epoch）
            key = self._gen_cache_key(case, epoch, temperature)
            lock = self._dedup.lock_for(key)
            with lock:
                cached = self.cache.get(key)
                if cached is None:
                    response = self._call_gateway(case, temperature, cache=False)
                    self.cache.put(key, response)
                else:
                    response = dict(cached)
                    response["_cache_hit"] = True
            cache_hit = bool(response.get("_cache_hit", False))
        else:
            # §7.1：temp>0 强制绕过缓存（cache=False）
            response = self._call_gateway(case, temperature, cache=False)

        text = response.get("text", "")
        gen_meta = {
            "group": response.get("group"),
            "deployment": response.get("deployment"),
            "cost_usd": response.get("cost_usd", 0.0),
            "cost_status": response.get("cost_status", "ok"),
            "latency_ms": response.get("latency_ms", 0),
            "cache_hit": cache_hit,
        }
        unpriced = gen_meta["cost_status"] != "ok"
        return text, gen_meta, unpriced

    def _gen_cache_key(self, case: Case, epoch: int, temperature: float) -> CacheKey:
        task = self.solver.llmgw_task or "default"
        messages = self.solver.messages(case)
        payload = {
            "task": task,
            "messages": [
                m.model_dump() if hasattr(m, "model_dump") else dict(m) for m in messages
            ],
            "temperature": temperature,
            "sample_idx": epoch,
        }
        return CacheKey(scope="gen", payload=payload)

    def _call_gateway(self, case: Case, temperature: float, *, cache: bool) -> dict[str, Any]:
        from pbench.solver import _build_request

        task = self.solver.llmgw_task or "default"
        messages = self.solver.messages(case)
        req = _build_request(task, messages, temperature)
        if hasattr(req, "model_copy"):
            req = req.model_copy(update={"cache": cache})
        elif hasattr(req, "cache"):
            req.cache = cache
        resp = self.gateway.chat(req)
        return self._response_payload(resp)

    def _response_payload(self, resp: Any) -> dict[str, Any]:
        """把网关 ``ChatResponse`` 拍平成 §8.1 的 gen 字段。"""
        usage = getattr(resp, "usage", None)
        cost_status = "ok"
        cost_usd = 0.0
        attempts = getattr(resp, "attempts", None)
        if attempts:
            ok = [a for a in attempts if a.ok]
            if ok:
                cost_usd = sum(a.cost_usd for a in ok)
                if any(a.cost_status != "ok" for a in ok):
                    # 成本未定价（§7.2）：no_usage 或 missing_price
                    tokens = (
                        usage.total_input_tokens + usage.output_tokens
                    ) if usage else 0
                    cost_status = "no_usage" if tokens == 0 else "missing_price"
        else:
            cost_usd = getattr(resp, "cost_usd", 0.0) or 0.0
        return {
            "text": getattr(resp, "text", ""),
            "group": getattr(resp, "final_group", ""),
            "deployment": getattr(resp, "final_deployment_id", ""),
            "cost_usd": cost_usd,
            "cost_status": cost_status,
            "latency_ms": getattr(resp, "latency_ms", 0),
        }

    # ---------------------------------------------------------------- 预算

    def _budget_exhausted(self) -> bool:
        limit = self.config.gate.max_cost_usd
        if limit <= 0:
            return False
        return self._results_priced_cost() >= limit

    def _results_priced_cost(self) -> float:
        total = 0.0
        for sample in self._results.values():
            for block in (sample.gen, sample.judge):
                if block and block.get("cost_status") == "ok":
                    total += float(block.get("cost_usd") or 0.0)
        return total

    def _collect(
        self, todo: list[tuple[Case, int]], processed: list[SampleResult], *, budget_hit: bool
    ) -> RunOutcome:
        ordered: list[SampleResult] = []
        missing: list[tuple[str, int]] = []
        for case, epoch in todo:
            sample = self._results.get((case.id, epoch))
            if sample is None:
                missing.append((case.id, epoch))
            else:
                ordered.append(sample)
        return RunOutcome(samples=ordered, budget_hit=budget_hit, missing=missing)


def load_results(path: str | Path) -> list[dict[str, Any]]:
    """读上一次 ``results.jsonl``（§7.3 续跑输入）。"""
    rows: list[dict[str, Any]] = []
    p = Path(path)
    if not p.is_file():
        return rows
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def write_results(samples: list[SampleResult], path: str | Path, run_id: str = "run") -> None:
    with Path(path).open("a", encoding="utf-8") as fh:
        for sample in samples:
            fh.write(json.dumps(sample.to_row(run_id), ensure_ascii=False) + "\n")

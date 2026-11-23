"""回放真实 planner 决策，验证 model._coerce_plan_payload 的修复覆盖。

数据源：content/state/logs/model_calls.jsonl（真实运行留下的模型输出，只读）。
判据：真实出现过的 16 条字符串决策里，15 条应能被解析；结构性损坏的 1 条应抛 ValueError。
不伪造样本，不修改任何文件。
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sql_coder.model import _coerce_plan_payload  # noqa: E402
from sql_coder.agent.json_repair import close_unbalanced_json, strip_fence, trim_extra_closers  # noqa: E402


def classify(raw):
    try:
        json.loads(raw)
        return "strict"
    except (json.JSONDecodeError, ValueError, TypeError):
        pass
    if trim_extra_closers(raw) is not None:
        return "trim_closers"
    repaired = close_unbalanced_json(raw)
    if repaired is not None:
        try:
            json.loads(repaired)
            return "close_unbalanced"
        except (json.JSONDecodeError, ValueError, TypeError):
            pass
    try:
        value, _ = json.JSONDecoder().raw_decode(raw)
        if isinstance(value, dict) and ("action" in value or "output" in value):
            return "first_object"
    except (json.JSONDecodeError, ValueError):
        pass
    return "unrepairable"


def records():
    blocks, buffer = [], ""
    for line in (ROOT / "content/state/logs/model_calls.jsonl").read_text(encoding="utf-8").splitlines(True):
        buffer += line
        if not line.strip():
            if buffer.strip():
                blocks.append(buffer)
            buffer = ""
    if buffer.strip():
        blocks.append(buffer)
    for block in blocks:
        try:
            record = json.loads(block)
        except json.JSONDecodeError:
            continue
        if record.get("call") == "json" and isinstance(record.get("output"), str):
            yield record


def main():
    stats, failures = {}, []
    for record in records():
        raw = strip_fence(record["output"])
        kind = classify(raw)
        stats[kind] = stats.get(kind, 0) + 1
        try:
            value = _coerce_plan_payload(record["output"])
            assert isinstance(value, dict)
        except ValueError as error:
            failures.append({"tag": record.get("tag"), "kind": kind, "error": str(error)[:120]})
    print("decode stats:", stats)
    print("unparsable:", failures)
    total = sum(stats.values())
    expected_fail = stats.get("unrepairable", 0)
    print(f"total={total} parsed={total - len(failures)} unparsable={len(failures)}")
    if len(failures) != expected_fail:
        print("FAIL: 解析失败数与结构损坏数不一致")
        return 1
    if stats.get("unrepairable", 0) and not failures:
        print("FAIL: 结构损坏样本没有被拒绝")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

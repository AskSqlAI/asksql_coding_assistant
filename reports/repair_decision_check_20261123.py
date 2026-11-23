"""真实模型验证：planner 决策解析失败后的一次结构修复。

取 model_calls.jsonl 里那条「任何静态修复都救不回来」的真实决策，调用
ModelClient._repair_decision 让模型只修结构，然后核对：
1) 修复结果是一个含 action 的 dict；
2) 修复结果里的每个字符串都能在原文里逐字找到 —— 说明没有重新生成内容。
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sql_coder.config import RuntimeConfig  # noqa: E402
from sql_coder.model import ModelClient, _coerce_plan_payload  # noqa: E402


def load_blocks():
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


def broken_sample():
    for record in load_blocks():
        try:
            _coerce_plan_payload(record["output"])
        except ValueError as error:
            return record["output"], error
    raise SystemExit("日志里没有解析失败的决策样本")


def strings(value):
    """只取取值，不取键：键属于结构，提示词本来就要求补齐 tool/args/scope_change 这类字段名。"""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def main():
    text, error = broken_sample()
    config = RuntimeConfig.load(str(ROOT / "runtime.private.yaml"))
    logged = []
    client = ModelClient(config, log=logged.append)
    repaired = client._repair_decision(text, error, "planner step=0")
    raw = next((record["output"] for record in logged if str(record.get("tag", "")).endswith(":repair")), None)
    print("修复回复最外层键:", list(raw.keys()) if isinstance(raw, dict) else type(raw).__name__)
    if repaired is None:
        print("FAIL: 修复调用没有返回可用对象")
        return 1
    missing = [item for item in strings(repaired) if item and item not in text]
    wrapped_ok = isinstance(raw, dict) and list(raw.keys()) == ["repaired_result"]
    print("解包后键:", list(repaired.keys()), "外包结构:", "ok" if wrapped_ok else "不符")
    print("action:", json.dumps(repaired.get("action"), ensure_ascii=False)[:160])
    print("原文中找不到的字符串:", len(missing))
    for item in missing[:5]:
        print("  +", item[:120])
    (ROOT / "reports/repair_decision_probe_20261123.json").write_text(
        json.dumps({"keys": list(repaired.keys()),
                    "action": repaired.get("action"), "missing_strings": missing},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if not missing and wrapped_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

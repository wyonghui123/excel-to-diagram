# -*- coding: utf-8 -*-
"""[DTBO §13.20.2 / P5 2026-12-27] `state_field_policies` → `field_policies` 列表形态迁移工具。

背景：`field_policy_model.normalize_field_policies` 已把两种写法归一为同一
`NormalizedFieldPolicy`（`state_field_policies` → `when_states=[state]`），
故迁移是 **schema 文本重写**，不改运行时内核。

映射规则（每个 state×effect 一条内联条目）：
    state_field_policies:
      active:
        id: active            # 旧规则 id（保留为 inline id，slug 不变）
        readonly: [code]
    ⇒
    field_policies:
    - id: active
      fields: [code]
      when: {state: [active]}
      effect: readonly

- 单 effect 且有旧 id：inline id = 旧 id（规则 id slug 保持稳定）
- 多 effect 或无旧 id：inline id = `<旧id或对象_状态>_<effect>`（保证唯一）
- 旧块中的 `previous_ids` 等元数据不迁移（列表形态不接受），由调用方审阅

用法：
    python -m meta.tools.migrate_field_policy_containers --object contract_template --write
    python -m meta.tools.migrate_field_policy_containers --all            # 仅打印计划（dry-run）
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import yaml_compat as yaml  # noqa: E402

SCHEMAS_DIR = ROOT / "meta" / "schemas"
EFFECTS = ("hidden", "readonly", "required")
_TOP_LEVEL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\s*:")


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(text)).strip("_").lower()
    return cleaned or "policy"


def convert_state_field_policies(object_id: str,
                                 sfp: Dict[str, Any]) -> List[Dict[str, Any]]:
    """`state_field_policies` 声明块 → `field_policies` 列表形态条目。"""
    entries: List[Dict[str, Any]] = []
    for state, policy in (sfp or {}).items():
        if not isinstance(policy, dict):
            continue
        legacy_id = str(policy.get("id") or "").strip()
        present = [eff for eff in EFFECTS if policy.get(eff)]
        for effect in present:
            fields = [str(name) for name in (policy.get(effect) or ()) if str(name)]
            if not fields:
                continue
            if len(present) == 1 and legacy_id:
                entry_id = legacy_id
            else:
                base = legacy_id or "%s_%s" % (object_id, state)
                entry_id = "%s_%s" % (_slug(base), effect)
            entries.append({
                "id": entry_id,
                "fields": fields,
                "when": {"state": [str(state)]},
                "effect": effect,
            })
    return entries


def render_field_policies_block(entries: List[Dict[str, Any]]) -> str:
    """渲染顶层 `field_policies:` 列表文本（确定性、与现有 schema 风格一致）。"""
    lines = ["field_policies:"]
    for entry in entries:
        lines.append("- id: %s" % entry["id"])
        lines.append("  fields: [%s]" % ", ".join(entry["fields"]))
        lines.append("  when: {state: [%s]}" % ", ".join(entry["when"]["state"]))
        lines.append("  effect: %s" % entry["effect"])
    return "\n".join(lines) + "\n"


def replace_block_text(text: str, new_block: str) -> Tuple[str, bool]:
    """把顶层 `state_field_policies:` 整块替换为 `new_block`；找不到返回 (text, False)。"""
    lines = text.splitlines(keepends=True)
    start = None
    for idx, line in enumerate(lines):
        if line.startswith("state_field_policies:"):
            start = idx
            break
    if start is None:
        return text, False
    end = len(lines)
    for idx in range(start + 1, len(lines)):
        if _TOP_LEVEL_RE.match(lines[idx]):
            end = idx
            break
    # 保留块尾的空行/注释归属：把紧邻块后的空行还给后续内容
    tail = []
    while end - 1 > start and not lines[end - 1].strip():
        end -= 1
        tail.append(lines[end])
    new_lines = [new_block] + list(reversed(tail))
    return "".join(lines[:start] + new_lines + lines[end:]), True


def migrate_file(path: Path, *, write: bool = False) -> Dict[str, Any]:
    """对单个 schema 文件做迁移；返回摘要（entry 数 / 是否发生改写）。"""
    text = path.read_text(encoding="utf-8")
    raw = yaml.safe_load(text) or {}
    object_id = str(raw.get("id") or path.stem)
    sfp = raw.get("state_field_policies")
    if not isinstance(sfp, dict) or not sfp:
        return {"file": path.name, "object_id": object_id, "changed": False,
                "entries": 0, "reason": "no state_field_policies"}
    if raw.get("field_policies") is not None:
        return {"file": path.name, "object_id": object_id, "changed": False,
                "entries": 0, "reason": "field_policies already exists（需人工合并）"}
    entries = convert_state_field_policies(object_id, sfp)
    new_text, replaced = replace_block_text(text, render_field_policies_block(entries))
    if not replaced:
        return {"file": path.name, "object_id": object_id, "changed": False,
                "entries": 0, "reason": "block not replaced"}
    # 机器校验：重写后必须能解析且旧块消失、新块条目数一致
    reparsed = yaml.safe_load(new_text) or {}
    ok = ("state_field_policies" not in reparsed
          and isinstance(reparsed.get("field_policies"), list)
          and len(reparsed["field_policies"]) == len(entries))
    if not ok:
        return {"file": path.name, "object_id": object_id, "changed": False,
                "entries": 0, "reason": "reparse verification failed"}
    if write:
        path.write_text(new_text, encoding="utf-8")
    return {"file": path.name, "object_id": object_id, "changed": write,
            "entries": len(entries), "reason": "ok"}


def _iter_targets(object_names: List[str]) -> List[Path]:
    targets: List[Path] = []
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("state_field_policies"), dict):
            continue
        oid = str(raw.get("id") or path.stem)
        if object_names and oid not in object_names:
            continue
        targets.append(path)
    return targets


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--object", action="append", default=[],
                        help="schema 对象 id（可重复）；缺省配合 --all 处理全部")
    parser.add_argument("--all", action="store_true", help="处理全部含 state_field_policies 的 schema")
    parser.add_argument("--write", action="store_true", help="真正重写文件（缺省 dry-run）")
    args = parser.parse_args(argv)
    if not args.object and not args.all:
        parser.error("需指定 --object <id> 或 --all")
    targets = _iter_targets([] if args.all else args.object)
    for path in targets:
        summary = migrate_file(path, write=args.write)
        print("%s %s entries=%s %s" % (
            "MIGRATED" if summary["changed"] else "SKIP",
            summary["file"], summary["entries"], summary["reason"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

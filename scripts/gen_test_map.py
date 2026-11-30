#!/usr/bin/env python3
"""gen_test_map.py - 生成「文件 -> import 模块」增量索引

用途: 给 `python d:\\filework\\test.py --changed` 提供精确的测试选择依据。
      仅靠文件名子串匹配时, 改 meta/core/* 常命中 0 个或 19 个噪音测试;
      用 import 关系 (含一跳传递) 可把影响面收敛到真正相关的测试。

产物: .runtime/test_import_index.json
      {"version": 2, "files": {"<相对路径>": [<mtime 秒>, ["<模块>", ...]]}}
      只存原始 import 关系, 「模块->测试」的正/反向表由消费方内存推导,
      避免高扇出模块 (meta.core.models) 把产物撑到 MB 级。

性能: 增量更新 —— 只重解析 mtime 变化的文件, 稳态 <1s; 首次全量约 20s。

用法:
  python scripts/gen_test_map.py            # 生成/增量更新
  python scripts/gen_test_map.py --stats    # 只打印统计, 不写文件
  python scripts/gen_test_map.py --force    # 忽略缓存全量重建
"""

import argparse
import ast
import json
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / ".runtime" / "test_import_index.json"
SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", "test_temp", ".git",
             "dist", "build"}
IMPORT_ROOTS = ("meta", "scripts", "tools")
VERSION = 2


def iter_source_files():
    """产出 (相对路径, 绝对路径, mtime整数)。"""
    for root in IMPORT_ROOTS:
        base = ROOT / root
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            try:
                mtime = int(path.stat().st_mtime)
            except OSError:
                continue
            yield path.relative_to(ROOT).as_posix(), path, mtime


def module_name(path: Path) -> str:
    """仓库内路径 -> 点号模块名 (__init__.py 归到包名)。"""
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_relative(path: Path, level: int, module: str) -> str:
    """把 `from ..a import b` 解析成绝对模块名。"""
    pkg = module_name(path).split(".")
    if path.name != "__init__.py":
        pkg = pkg[:-1]
    drop = max(0, level - 1)
    if drop > len(pkg):
        return ""
    base = pkg[:len(pkg) - drop] if drop else pkg
    return ".".join([p for p in base if p] + ([module] if module else []))


def imports_of(path: Path) -> list:
    """提取文件内引用的仓内模块 (含 `from X import Y` 的 X.Y)。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError, ValueError):
        return []
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = _resolve_relative(path, node.level, base)
            if not base:
                continue
            found.add(base)
            for alias in node.names:
                if alias.name != "*":
                    found.add(f"{base}.{alias.name}")
    return sorted(m for m in found if m.split(".")[0] in IMPORT_ROOTS)


def load_cache(force: bool) -> dict:
    if force or not OUT_PATH.exists():
        return {}
    try:
        data = json.loads(OUT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if data.get("version") != VERSION or not isinstance(data.get("files"), dict):
        return {}
    return data["files"]


def build(force: bool = False):
    """返回 (files 映射, 复解析数, 跳过数, 耗时)。"""
    started = time.time()
    cache = load_cache(force)
    files, reparsed, skipped = {}, 0, 0
    for rel, path, mtime in iter_source_files():
        cached = cache.get(rel)
        if cached and cached[0] == mtime:
            files[rel] = cached
            skipped += 1
            continue
        files[rel] = [mtime, imports_of(path)]
        reparsed += 1
    return files, reparsed, skipped, round(time.time() - started, 1)


def _derive(files: dict):
    """推导 (模块->测试, 模块->生产模块) 用于统计。"""
    direct, importers = {}, {}
    for rel, (_mtime, mods) in files.items():
        if rel.startswith("meta/tests/"):
            if not Path(rel).name.startswith("test_"):
                continue
            for mod in mods:
                direct.setdefault(mod, set()).add(rel)
        else:
            owner = ".".join(Path(rel).with_suffix("").parts)
            if owner.endswith(".__init__"):
                owner = owner[:-9]
            for mod in mods:
                if mod != owner:
                    importers.setdefault(mod, set()).add(owner)
    return direct, importers


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 import 增量索引")
    parser.add_argument("--stats", action="store_true", help="只打印统计, 不写文件")
    parser.add_argument("--force", action="store_true", help="忽略缓存全量重建")
    args = parser.parse_args()

    files, reparsed, skipped, elapsed = build(force=args.force)
    direct, importers = _derive(files)
    tests = {t for v in direct.values() for t in v}
    print(f"[TEST-MAP] {elapsed}s, 文件 {len(files)} (复解析 {reparsed} / 命中缓存 {skipped}), "
          f"可映射模块 {len(direct)}, 覆盖测试 {len(tests)}")

    if args.stats:
        top = sorted(((len(v), k) for k, v in direct.items()), reverse=True)[:8]
        for count, mod in top:
            print(f"  {count:4d}  {mod}")
        print(f"[TEST-MAP] 一跳相关生产模块: {len(importers)}")
        return 0

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": VERSION, "files": files}
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                        encoding="utf-8")
    size_kb = OUT_PATH.stat().st_size / 1024
    print(f"[TEST-MAP] 已写入 {OUT_PATH.relative_to(ROOT)} ({size_kb:.0f}KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
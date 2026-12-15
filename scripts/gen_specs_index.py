#!/usr/bin/env python3
"""gen_specs_index.py - 生成 docs/specs/INDEX.md 索引

背景: docs/specs 下有 400+ 篇 spec 且无索引, Agent 做需求分析只能全库 grep,
      容易漏读。本脚本按目录聚合生成单页索引 (标题 / 状态 / 更新时间)。

口径: **只索引 git 跟踪的 spec**（`git ls-files`）。未跟踪的本地草稿 / 他人
      在途文件不参与，避免 pre-commit 钩子因工作区脏文件反复重写索引而阻断提交。
      git 不可用（非仓库 / 无 git 命令）时退化为扫描磁盘全部 *.md。
      日期优先取 git 最近一次提交日期（YYYY-MM-DD），取不到时退回文件 mtime；
      读取 git 输出使用 -z/UTF-8 字节解码，避免中文路径被引号转义后丢失条目。

用法:
  python scripts/gen_specs_index.py          # 生成或更新索引
  python scripts/gen_specs_index.py --check  # 只校验索引与磁盘是否一致 (CI 用)

退出码:
  0 - 已生成 / 索引一致
  1 - --check 发现索引过期
"""

import argparse
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
SPECS_DIR = PROJECT_ROOT / "docs" / "specs"
INDEX_PATH = SPECS_DIR / "INDEX.md"

TITLE_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
STATUS_RE = re.compile(r"^\s*(?:[-*]\s*)?\**状态\**\s*[:：]\s*(.+?)\s*$", re.MULTILINE)
STATUS_MAX_LEN = 12
HEAD_SCAN_CHARS = 6000


def _clean_status(raw: str) -> str:
    """取状态首个词并截断, 去掉 markdown 强调符号。"""
    value = raw.replace("*", "").replace("`", "").strip()
    value = re.split(r"[、\s,，。;；|/]", value)[0] if value else ""
    return value[:STATUS_MAX_LEN]


def _mtime_date(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


def read_meta(path: Path, date: str = ""):
    """返回 (标题, 状态, 日期字符串, 行数)。读取失败时退化为文件名。"""
    title, status = path.stem, ""
    lines = 0
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
        lines = len(text.splitlines())
        head = text[:HEAD_SCAN_CHARS]
        matched = TITLE_RE.search(head)
        if matched:
            title = re.sub(r"\s+", " ", matched.group(1)).strip()
        matched = STATUS_RE.search(head)
        if matched:
            status = _clean_status(matched.group(1))
    except OSError:
        pass
    # 链接文本里的方括号会破坏 markdown 链接语法
    title = title.replace("[", "(").replace("]", ")")
    return title, status, date or _mtime_date(path), lines


def _decode_git_lines(raw: bytes):
    """按 UTF-8 解码 git 输出（-z 以 NUL 分隔；兼容老版本逐行输出）。"""
    if b"\0" in raw:
        chunks = raw.split(b"\0")
    else:
        chunks = raw.splitlines()
    for chunk in chunks:
        if chunk:
            yield chunk.decode("utf-8", errors="replace").strip()


def _git_tracked_specs():
    """git 跟踪的 docs/specs/**.md（绝对路径集合）；git 不可用返回 None。"""
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--", str(SPECS_DIR.relative_to(PROJECT_ROOT))],
            cwd=str(PROJECT_ROOT), capture_output=True, check=False)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    paths = set()
    for line in _decode_git_lines(result.stdout):
        if not line.endswith(".md"):
            continue
        path = PROJECT_ROOT / line
        if path.name == "INDEX.md":
            continue
        paths.add(path)
    return paths


def _git_spec_dates():
    """单次 git log 扫描 docs/specs 最近提交日期（相对路径 → YYYY-MM-DD）。"""
    dates = {}
    try:
        result = subprocess.run(
            ["git", "log", "--format=%x00COMMIT%cs", "--name-only", "-z",
             "--", str(SPECS_DIR.relative_to(PROJECT_ROOT))],
            cwd=str(PROJECT_ROOT), capture_output=True, check=False)
    except OSError:
        return dates
    if result.returncode != 0:
        return dates
    text = result.stdout.decode("utf-8", errors="replace").replace("\0", "\n")
    current = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("COMMIT"):
            # 格式 %x00COMMIT%cs 后可能紧跟换行与首个文件名
            rest = line[len("COMMIT"):].strip()
            current = rest.split()[0] if rest else ""
            continue
        if current and line.endswith(".md") and line not in dates:
            dates[line] = current
    return dates


def collect_entries():
    """按分组收集条目: {分组名: [(日期, 标题, 状态, 相对路径, 行数)]}"""
    tracked = _git_tracked_specs()
    candidates = sorted(tracked) if tracked is not None \
        else sorted(SPECS_DIR.rglob("*.md"))
    dates = _git_spec_dates() if tracked is not None else {}
    groups = {}
    for path in candidates:
        if path.name == "INDEX.md" or not path.is_file():
            continue
        rel = path.relative_to(SPECS_DIR)
        group = rel.parts[0] if len(rel.parts) > 1 else "（根目录）"
        rel_repo = path.relative_to(PROJECT_ROOT).as_posix()
        title, status, date, lines = read_meta(path, dates.get(rel_repo, ""))
        groups.setdefault(group, []).append((date, title, status, rel.as_posix(), lines))
    for items in groups.values():
        items.sort(key=lambda x: (x[0], x[3]), reverse=True)
    return groups


def build_index() -> str:
    groups = collect_entries()
    total = sum(len(v) for v in groups.values())
    order = ["（根目录）"] + sorted(g for g in groups if g != "（根目录）")
    lines = [
        "# docs/specs 索引",
        "",
        "> **由 `scripts/gen_specs_index.py` 生成，请勿手工编辑。**",
        f"> 共 {total} 篇 / {len(groups)} 个分组；日期取自最近一次提交（不可用时退回文件 mtime），行数取自当前文件，状态取自正文「状态：」行。",
        "> 校验：`python scripts/gen_specs_index.py --check`（不一致时重新生成即可）。",
        "",
    ]
    for group in order:
        items = groups.get(group) or []
        if not items:
            continue
        lines.append(f"## {group} ({len(items)})")
        lines.append("")
        for date, title, status, rel, n_lines in items:
            suffix = f" — {status}" if status else ""
            lines.append(f"- [{title}]({rel}){suffix} · {n_lines} 行 · {date}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 docs/specs/INDEX.md 索引")
    parser.add_argument("--check", action="store_true", help="只校验, 不写文件")
    args = parser.parse_args()

    if not SPECS_DIR.is_dir():
        print(f"[FAIL] 目录不存在: {SPECS_DIR}")
        return 1

    content = build_index()
    old = ""
    if INDEX_PATH.exists():
        old = INDEX_PATH.read_text(encoding="utf-8", errors="ignore")

    if args.check:
        if old == content:
            print(f"[OK] 索引一致: {INDEX_PATH.relative_to(PROJECT_ROOT)}")
            return 0
        old_lines, new_lines = old.splitlines(), content.splitlines()
        for i, (a, b) in enumerate(zip(old_lines, new_lines)):
            if a != b:
                print(f"[FAIL] 索引过期, 首个差异在第 {i + 1} 行:")
                print(f"  - 旧: {a[:120]}")
                print(f"  + 新: {b[:120]}")
                break
        else:
            print(f"[FAIL] 索引行数不一致: 旧 {len(old_lines)} / 新 {len(new_lines)}")
        print("  修复: python scripts/gen_specs_index.py")
        return 1

    if old == content:
        print(f"[OK] 索引已是最新: {INDEX_PATH.relative_to(PROJECT_ROOT)}")
        return 0

    INDEX_PATH.write_text(content, encoding="utf-8", newline="\n")
    total = content.count("\n- [")
    print(f"[OK] 已生成 {INDEX_PATH.relative_to(PROJECT_ROOT)} ({total} 条)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

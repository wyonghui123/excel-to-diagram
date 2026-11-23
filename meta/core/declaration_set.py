# -*- coding: utf-8 -*-
"""[P3-0 2026-11-23] 声明集快照与 active 指针。

只回答两个问题，不引入传输层、不写业务库：

1. **生产在跑哪版声明**：`active.json` 指向某个不可变快照；
2. **当前工作区是否偏离已发布版本**：比对 `fingerprint`（path + sha256）。

存储走文件系统（默认 `.runtime/declaration_sets/`）：
    <version>.json   不可变快照（已存在则拒绝覆盖）
    active.json      {"version": "..."} 指针

发布 = 保存快照 + 切指针；回滚 = 把指针切回旧版本。
审批不在这里做：PR 层评审通过后由发布脚本带 `approved_by` 落快照。
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

#: 声明面根目录（meta/schemas）
SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'

#: 快照目录（仓库根 .runtime，已被 gitignore）
DEFAULT_ROOT = Path(__file__).resolve().parents[2] / '.runtime' / 'declaration_sets'

#: 快照结构版本；结构变更时递增，旧快照仍可读
SET_SCHEMA_VERSION = 1


def _root(root: Optional[Path] = None) -> Path:
    path = Path(root) if root else DEFAULT_ROOT
    path.mkdir(parents=True, exist_ok=True)
    return path


def _declaration_files(schema_dir: Path) -> List[Path]:
    """声明面 = schemas/*.yaml + schemas/action_schemas/*.json（外置 schema）。"""
    files = sorted(schema_dir.glob('*.yaml'), key=lambda p: p.name)
    extra = schema_dir / 'action_schemas'
    if extra.is_dir():
        files.extend(sorted(extra.glob('*.json'), key=lambda p: p.name))
    return files


def compute_files(schema_dir: Optional[Path] = None) -> List[Dict[str, str]]:
    base = Path(schema_dir) if schema_dir else SCHEMA_DIR
    rows: List[Dict[str, str]] = []
    for path in _declaration_files(base):
        rows.append({
            'path': path.relative_to(base).as_posix(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        })
    return rows


def fingerprint(files: List[Dict[str, str]]) -> str:
    """对 (path, sha256) 排序后求整体指纹；顺序稳定，可用于比对。"""
    joined = '\n'.join('{0}:{1}'.format(item['path'], item['sha256'])
                       for item in sorted(files, key=lambda row: row['path']))
    return hashlib.sha256(joined.encode('utf-8')).hexdigest()


def next_version(root: Optional[Path] = None) -> str:
    """`YYYY.MM.DD-N`：同日多版本按 N 递增（与 git tag 对齐）。"""
    day = datetime.now().strftime('%Y.%m.%d')
    seqs = []
    for path in _root(root).glob('{0}-*.json'.format(day)):
        suffix = path.stem.rsplit('-', 1)[-1]
        if suffix.isdigit():
            seqs.append(int(suffix))
    return '{0}-{1}'.format(day, max(seqs or [0]) + 1)


def build(schema_dir: Optional[Path] = None, version: Optional[str] = None,
          approved_by: Optional[str] = None,
          created_at: Optional[str] = None) -> Dict[str, Any]:
    """生成快照（不落盘）；version 缺省需由调用方提供，避免跨目录取号歧义。"""
    files = compute_files(schema_dir)
    if not files:
        raise ValueError('声明目录为空：{0}'.format(schema_dir or SCHEMA_DIR))
    return {
        'version': version or '',
        'schema_version': SET_SCHEMA_VERSION,
        'files': files,
        'fingerprint': fingerprint(files),
        'created_at': created_at or datetime.now().isoformat(timespec='seconds'),
        'approved_by': approved_by,
        'published_at': None,
    }


def save(snapshot: Dict[str, Any], root: Optional[Path] = None) -> Path:
    """落盘快照；同版本已存在则拒绝（快照不可变）。"""
    version = str(snapshot.get('version') or '')
    if not version:
        raise ValueError('快照缺少 version')
    path = _root(root) / '{0}.json'.format(version)
    if path.exists():
        raise FileExistsError('快照 {0} 已存在，不可覆盖'.format(version))
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2),
                    encoding='utf-8')
    return path


def load(version: str, root: Optional[Path] = None) -> Dict[str, Any]:
    path = _root(root) / '{0}.json'.format(version)
    return json.loads(path.read_text(encoding='utf-8'))


def activate(version: str, root: Optional[Path] = None) -> Dict[str, Any]:
    """切 active 指针；首次激活补 published_at。"""
    snapshot = load(version, root)
    if not snapshot.get('published_at'):
        snapshot['published_at'] = datetime.now().isoformat(timespec='seconds')
        (_root(root) / '{0}.json'.format(version)).write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2), encoding='utf-8')
    (_root(root) / 'active.json').write_text(
        json.dumps({'version': version}, ensure_ascii=False), encoding='utf-8')
    return snapshot


def active(root: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    pointer = _root(root) / 'active.json'
    if not pointer.exists():
        return None
    version = str(json.loads(pointer.read_text(encoding='utf-8')).get('version') or '')
    return load(version, root) if version else None


def list_versions(root: Optional[Path] = None) -> List[str]:
    return sorted(path.stem for path in _root(root).glob('*.json')
                  if path.name != 'active.json')


def verify(schema_dir: Optional[Path] = None,
           root: Optional[Path] = None) -> List[str]:
    """比对 active 快照与当前声明；无 active 时返回空（未启用的环境不算错）。"""
    snapshot = active(root)
    if snapshot is None:
        return []
    current = compute_files(schema_dir)
    current_fp = fingerprint(current)
    if current_fp == snapshot.get('fingerprint'):
        return []

    published = {item['path']: item['sha256'] for item in snapshot.get('files') or []}
    working = {item['path']: item['sha256'] for item in current}
    problems = ['声明面已偏离 active 快照 {0}'.format(snapshot.get('version'))]
    for path in sorted(set(published) - set(working)):
        problems.append('  - 已发布但工作区缺失: {0}'.format(path))
    for path in sorted(set(working) - set(published)):
        problems.append('  - 工作区新增未发布: {0}'.format(path))
    for path in sorted(set(working) & set(published)):
        if working[path] != published[path]:
            problems.append('  - 内容已修改: {0}'.format(path))
    return problems


def _main(argv: List[str]) -> int:
    if not argv or argv[0] in ('-h', '--help'):
        print('用法: build [--approved-by X] | activate <version> | '
              'list | verify | show')
        return 0 if argv else 2

    command = argv[0]
    if command == 'build':
        approved_by = None
        if '--approved-by' in argv:
            index = argv.index('--approved-by')
            approved_by = argv[index + 1] if index + 1 < len(argv) else None
        snapshot = build(version=next_version(), approved_by=approved_by)
        path = save(snapshot)
        print('已生成快照 {0}（{1} 个文件）→ {2}'.format(
            snapshot['version'], len(snapshot['files']), path))
        return 0
    if command == 'activate' and len(argv) > 1:
        snapshot = activate(argv[1])
        print('active → {0}'.format(snapshot['version']))
        return 0
    if command == 'list':
        print('\n'.join(list_versions()) or '（无快照）')
        return 0
    if command == 'show':
        snapshot = active()
        print(json.dumps(snapshot, ensure_ascii=False, indent=2)
              if snapshot else '（无 active 快照）')
        return 0
    if command == 'verify':
        problems = verify()
        print('\n'.join(problems) if problems else '声明面与 active 快照一致')
        return 1 if problems else 0
    print('未知命令: {0}'.format(command))
    return 2


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))

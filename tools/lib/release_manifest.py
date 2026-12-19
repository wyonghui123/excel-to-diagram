# -*- coding: utf-8 -*-
"""[2026-12-17 A7] 发布包完整性校验唯一实现（MANIFEST.sha256）。

使用:
  python -m tools.lib.release_manifest verify <dir|zip>

设计约定:
  - MANIFEST.sha256 每行: `<sha256>  <相对路径>`（LF，路径按 posix 排序）；
  - MANIFEST.sha256 自身、release_manifest.json 不参与摘要（后者携带
    artifact.manifest_sha256 指向 MANIFEST.sha256，避免自引用）；
  - 临时文件/__pycache__/*.pyc/*.tmp/*.zip 忽略；
  - PG_ARTIFACTS_VERIFIED.json 若存在则校验 ok=true 且摘要与实际 schema 文件一致。
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Union

MANIFEST_NAME = 'MANIFEST.sha256'
RELEASE_META_NAME = 'release_manifest.json'
PG_MARKER_NAME = 'PG_ARTIFACTS_VERIFIED.json'

_ENTRY_RE = re.compile(r'^([0-9a-f]{64})  (.+)$')
_IGNORE_DIR_NAMES = {'__pycache__', '.pytest_cache'}
_IGNORE_SUFFIXES = ('.pyc', '.pyo', '.tmp', '.swp', '.zip')
_EXCLUDED_NAMES = {MANIFEST_NAME, RELEASE_META_NAME}


@dataclass
class Violation:
    """一条校验违规。"""
    path: str
    message: str
    kind: str = ''

    @property
    def reason(self) -> str:
        return self.message

    def __str__(self) -> str:
        return f'{self.path}: {self.message}' if self.path else self.message


@dataclass
class VerifyResult:
    ok: bool
    violations: List[Violation] = field(default_factory=list)
    manifest_sha256: str = ''
    file_count: int = 0
    version: Optional[str] = None

    @property
    def errors(self) -> List[Violation]:
        return self.violations

    def as_dict(self) -> dict:
        return {
            'ok': self.ok,
            'version': self.version,
            'manifest_sha256': self.manifest_sha256,
            'file_count': self.file_count,
            'violations': [
                {'path': v.path, 'message': v.message, 'kind': v.kind}
                for v in self.violations
            ],
        }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def canonical_json_bytes(payload: Any) -> bytes:
    """规范化 UTF-8 JSON（无时间戳/随机数，sort_keys + 紧凑分隔符）。"""
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode('utf-8')


def canonical_json_sha256(payload: Any) -> str:
    """规范化 JSON payload 的 sha256（扩展包/配置包/计划 hash 复用）。"""
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _iter_package_files(root: Path):
    root = Path(root)
    for p in sorted(root.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in _IGNORE_DIR_NAMES for part in rel.parts):
            continue
        if p.name in _EXCLUDED_NAMES:
            continue
        if p.name.endswith(_IGNORE_SUFFIXES):
            continue
        yield p, rel.as_posix()


def build_manifest(root: Union[str, Path]) -> str:
    """遍历产物根目录，生成 MANIFEST.sha256 文本内容（LF）。"""
    root = Path(root)
    lines = [f'{_sha256_file(p)}  {rel}\n' for p, rel in _iter_package_files(root)]
    return ''.join(lines)


def _manifest_digest_map(root: Path, manifest_path: Path) -> tuple[dict, List[Violation]]:
    violations: List[Violation] = []
    digest_map: dict = {}
    try:
        text = manifest_path.read_text(encoding='utf-8')
    except OSError as e:
        return {}, [Violation(MANIFEST_NAME, f'无法读取: {e}', 'manifest_unreadable')]
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip('\r')
        if not line.strip():
            continue
        m = _ENTRY_RE.match(line)
        if not m:
            violations.append(Violation(MANIFEST_NAME, f'第 {no} 行格式非法: {line!r}', 'manifest_format'))
            continue
        digest, rel = m.group(1), m.group(2)
        norm = Path(rel).as_posix()
        if norm.startswith('/') or '..' in Path(norm).parts or norm in ('.', ''):
            violations.append(Violation(rel, '路径非法（绝对路径或 ..）', 'manifest_path'))
            continue
        if norm in digest_map:
            violations.append(Violation(rel, '清单中重复条目', 'manifest_duplicate'))
            continue
        digest_map[norm] = digest
    return digest_map, violations


def validate_pg_marker(root: Union[str, Path], marker_path: Optional[Path] = None,
                       digest_map: Optional[dict] = None) -> List[Violation]:
    """校验 PG_ARTIFACTS_VERIFIED.json 与产物内 schema 文件/清单摘要一致。"""
    root = Path(root)
    marker_path = Path(marker_path) if marker_path else root / PG_MARKER_NAME
    violations: List[Violation] = []
    if not marker_path.is_file():
        return violations
    try:
        data = json.loads(marker_path.read_text(encoding='utf-8'))
    except Exception as e:
        return [Violation(PG_MARKER_NAME, f'JSON 无法解析: {e}', 'pg_marker_invalid')]
    if not isinstance(data, dict):
        return [Violation(PG_MARKER_NAME, '内容不是对象', 'pg_marker_invalid')]
    if data.get('ok') is not True:
        violations.append(Violation(PG_MARKER_NAME, f"ok != true (errors={data.get('errors')})", 'pg_marker_not_ok'))
    try:
        rel_marker = marker_path.relative_to(root).as_posix()
    except ValueError:
        rel_marker = marker_path.name
    marker_listed = digest_map.get(rel_marker) if digest_map else None
    if digest_map is not None and rel_marker not in digest_map:
        violations.append(Violation(rel_marker, 'PG 标记未纳入 MANIFEST.sha256', 'pg_marker_unlisted'))

    for key, fallback_name in (
        ('schema_pg_sha256', 'generated_schema_pg.sql'),
        ('rls_sha256', 'generated_rls.sql'),
    ):
        expected = data.get(key)
        if not expected:
            continue
        if not isinstance(expected, str) or not re.match(r'^[0-9a-f]{64}$', expected):
            violations.append(Violation(PG_MARKER_NAME, f'{key} 非法: {expected!r}', 'pg_marker_invalid'))
            continue
        candidates = [p for p, rel in _iter_package_files(root) if p.name == fallback_name]
        if not candidates:
            violations.append(Violation(PG_MARKER_NAME,
                                        f'{key} 对应产物 {fallback_name} 缺失', 'pg_marker_artifact_missing'))
            continue
        matched = False
        for cand in candidates:
            rel = cand.relative_to(root).as_posix()
            actual = _sha256_file(cand)
            if actual == expected:
                matched = True
                if digest_map is not None and digest_map.get(rel) not in (None, expected):
                    violations.append(Violation(rel, '清单摘要与 PG 标记不一致', 'pg_marker_mismatch'))
        if not matched:
            violations.append(Violation(PG_MARKER_NAME,
                                        f'{key} 与产物 {fallback_name} 实际摘要不一致', 'pg_marker_mismatch'))
    if marker_listed is not None and digest_map is not None:
        # 清单记录的标记本身摘要必须与实际文件一致（真实文件哈希由 verify_manifest 统一校验）
        pass
    return violations


def verify_manifest(root: Union[str, Path], manifest_path: Optional[Union[str, Path]] = None,
                    *, require_pg_marker: bool = False) -> List[Violation]:
    """校验根目录文件与 MANIFEST.sha256 一致；返回违规列表（空 = 通过）。"""
    root = Path(root)
    manifest_path = Path(manifest_path) if manifest_path else root / MANIFEST_NAME
    violations: List[Violation] = []
    if not manifest_path.is_file():
        return [Violation(MANIFEST_NAME, '清单文件缺失', 'manifest_missing')]
    digest_map, parse_violations = _manifest_digest_map(root, manifest_path)
    violations.extend(parse_violations)

    actual_files = {rel: p for p, rel in _iter_package_files(root)}
    # 1) 清单条目对应文件存在且摘要一致
    for rel, expected in digest_map.items():
        fp = root / rel
        if not fp.is_file():
            violations.append(Violation(rel, '文件缺失', 'missing'))
            continue
        actual = _sha256_file(fp)
        if actual != expected:
            violations.append(Violation(rel, f'摘要不一致 expected={expected[:12]} actual={actual[:12]}', 'mismatch'))
    # 2) 产物中存在清单未列出的文件
    for rel in sorted(actual_files):
        if rel not in digest_map:
            violations.append(Violation(rel, '清单外多余文件', 'extra'))

    # 3) PG 标记校验
    marker = root / PG_MARKER_NAME
    if require_pg_marker and not marker.is_file():
        violations.append(Violation(PG_MARKER_NAME, 'PG 标记缺失', 'pg_marker_missing'))
    if marker.is_file():
        violations.extend(validate_pg_marker(root, marker, digest_map=digest_map))

    # 4) release_manifest.json 元数据（若存在）与 MANIFEST.sha256 摘要一致
    meta = root / RELEASE_META_NAME
    if meta.is_file():
        try:
            meta_data = json.loads(meta.read_text(encoding='utf-8'))
            expected_sha = _sha256_file(manifest_path)
            recorded = ((meta_data.get('artifact') or {}).get('manifest_sha256')
                        if isinstance(meta_data, dict) else None)
            if recorded and recorded != expected_sha:
                violations.append(Violation(RELEASE_META_NAME,
                                            f'manifest_sha256 与 MANIFEST.sha256 不一致', 'meta_mismatch'))
        except Exception as e:
            violations.append(Violation(RELEASE_META_NAME, f'JSON 无法解析: {e}', 'meta_invalid'))
    return sorted(violations, key=lambda v: (v.path, v.kind, v.message))


def _read_release_version(root: Path) -> Optional[str]:
    meta = root / RELEASE_META_NAME
    if not meta.is_file():
        return None
    try:
        data = json.loads(meta.read_text(encoding='utf-8'))
        v = data.get('version')
        return v if isinstance(v, str) else None
    except Exception:
        return None


def verify_zip(zip_path: Union[str, Path], *, require_pg_marker: bool = True) -> VerifyResult:
    """校验发布 zip（支持顶层 `<version>/` 包装或根平铺）。"""
    zip_path = Path(zip_path)
    if not zip_path.is_file():
        return VerifyResult(False, [Violation(str(zip_path), 'zip 文件不存在', 'zip_missing')])
    try:
        zf = zipfile.ZipFile(zip_path, 'r')
    except zipfile.BadZipFile as e:
        return VerifyResult(False, [Violation(str(zip_path), f'非法 zip: {e}', 'zip_invalid')])
    with zf:
        names = [n for n in zf.namelist() if not n.endswith('/')]
        manifest_entries = [n for n in names if Path(n).name == MANIFEST_NAME]
        if not manifest_entries:
            return VerifyResult(False, [Violation(MANIFEST_NAME, 'zip 内缺少 MANIFEST.sha256', 'manifest_missing')])
        if len(manifest_entries) > 1:
            return VerifyResult(False, [Violation(MANIFEST_NAME,
                                                  f'zip 内存在多个 MANIFEST.sha256: {manifest_entries}',
                                                  'manifest_ambiguous')])
        entry = manifest_entries[0]
        prefix = entry[: -len(MANIFEST_NAME)]  # '' or '<version>/'
        with tempfile.TemporaryDirectory(prefix='release_verify_') as td:
            td_path = Path(td)
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = info.filename.replace('\\', '/')
                if name.startswith('/') or '..' in Path(name).parts:
                    return VerifyResult(False, [Violation(name, 'zip 内路径非法', 'zip_slip')])
                if prefix and not name.startswith(prefix):
                    return VerifyResult(False, [Violation(name, f'zip 内文件不在 {prefix} 下', 'zip_layout')])
                rel = name[len(prefix):] if prefix else name
                if not rel:
                    continue
                dest = td_path / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, 'r') as src, dest.open('wb') as dst:
                    dst.write(src.read())
            root_dir = td_path
            manifest_path = root_dir / MANIFEST_NAME
            violations = verify_manifest(root_dir, manifest_path=manifest_path,
                                         require_pg_marker=require_pg_marker)
            result = VerifyResult(
                ok=not violations,
                violations=violations,
                manifest_sha256=_sha256_file(manifest_path) if manifest_path.is_file() else '',
                file_count=len([1 for _ in _iter_package_files(root_dir)]),
                version=_read_release_version(root_dir),
            )
            return result


def verify_path(path: Union[str, Path], *, require_pg_marker: bool = True) -> VerifyResult:
    """统一入口：目录用 verify_manifest，zip 用 verify_zip。"""
    p = Path(path)
    if p.is_dir():
        violations = verify_manifest(p, require_pg_marker=require_pg_marker)
        manifest = p / MANIFEST_NAME
        return VerifyResult(
            ok=not violations,
            violations=violations,
            manifest_sha256=_sha256_file(manifest) if manifest.is_file() else '',
            file_count=len([1 for _ in _iter_package_files(p)]),
            version=_read_release_version(p),
        )
    return verify_zip(p, require_pg_marker=require_pg_marker)


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog='python -m tools.lib.release_manifest')
    sub = ap.add_subparsers(dest='cmd', required=True)
    vp = sub.add_parser('verify', help='校验目录或 zip 的 MANIFEST.sha256')
    vp.add_argument('path')
    vp.add_argument('--json', action='store_true')
    vp.add_argument('--no-require-pg-marker', action='store_true')
    args = ap.parse_args(argv)
    res = verify_path(args.path, require_pg_marker=not args.no_require_pg_marker)
    if args.json:
        print(json.dumps(res.as_dict(), ensure_ascii=False, indent=2))
    else:
        if res.ok:
            print(f'[OK] MANIFEST 校验通过: {args.path} (files={res.file_count}, manifest_sha256={res.manifest_sha256[:12]})')
        else:
            print(f'[FAIL] MANIFEST 校验失败: {args.path} ({len(res.violations)} 项)')
            for v in res.violations:
                print(f'  - [{v.kind}] {v}')
    return 0 if res.ok else 1


if __name__ == '__main__':
    raise SystemExit(main())

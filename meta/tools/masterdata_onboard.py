# -*- coding: utf-8 -*-
"""主数据对象纳管生成器（Agent 友好：一份命令完成多文件契约更新）。

做三件事（默认）：
  1. 为 schema 追加 master_data_profile 声明（不改已有画像，已存在则报错）；
  2. 将对象加入 meta/config/masterdata_scope.yaml 的 required_first_batch（按字母排序）；
  3. 将分类依据写入 meta/config/masterdata_classification.yaml 决策账本（--reason 必填）；
  4. 重新生成并按 --check 校验 meta/generated/masterdata_registry.json。

用法：
  python -m meta.tools.masterdata_onboard <object> [<object> ...] \\
      --kind configuration --domain workforce --owner masterdata.workforce \\
      --reason "分类依据" [--decision-ref ...] [--sharing tenant] \\
      [--root .] [--dry-run] [--no-regenerate]

退出码：0 成功；1 纳管/校验错误；2 参数或运行异常。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import yaml

from meta.tools import masterdata_common as common

ALLOWED_KINDS = ('core', 'business', 'reference', 'configuration')
ALLOWED_SHARING = ('tenant', 'shared')
_SCOPE_REL = 'meta/config/masterdata_scope.yaml'
_SCHEMAS_REL = 'meta/schemas'
_LEDGER_REL = 'meta/config/masterdata_classification.yaml'


class OnboardingError(ValueError):
    """可预期的参数/契约错误。"""


def _find_schema_path(root: Path, object_id: str) -> Path:
    schemas_dir = root / _SCHEMAS_REL
    direct = schemas_dir / ('%s.yaml' % object_id)
    if direct.is_file():
        return direct
    for path in sorted(schemas_dir.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001 - 损坏 YAML 由后续门禁负责
            continue
        if isinstance(data, dict) and str(data.get('id') or path.stem) == object_id:
            return path
    raise OnboardingError('schema 不存在: %s' % object_id)


def _load_scope(root: Path) -> Tuple[Path, Dict]:
    path = root / _SCOPE_REL
    if not path.is_file():
        raise OnboardingError('缺少 %s' % _SCOPE_REL)
    try:
        data = common.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        raise OnboardingError('%s 解析失败: %s' % (_SCOPE_REL, exc))
    if not isinstance(data, dict):
        raise OnboardingError('%s 根节点必须是 mapping' % _SCOPE_REL)
    return path, data


def _append_profile(text: str, kind: str, domain: str, owner: str, sharing: str) -> str:
    block = (
        '\n\nmaster_data_profile:\n'
        '  kind: %s\n'
        '  domain: %s\n'
        '  owner: %s\n'
        '  sharing: %s\n'
    ) % (kind, domain, owner, sharing)
    return text.rstrip('\n') + block


def _add_required_first_batch(lines: List[str], object_ids: Sequence[str]) -> List[str]:
    try:
        start = next(
            i for i, line in enumerate(lines)
            if line.strip() == 'required_first_batch:')
    except StopIteration:
        raise OnboardingError('%s 缺少 required_first_batch' % _SCOPE_REL)
    end = start + 1
    existing: List[str] = []
    while end < len(lines) and lines[end].lstrip().startswith('- '):
        token = lines[end].strip()
        if token.startswith('- '):
            existing.append(token[2:].strip())
        end += 1
    merged = sorted(set(existing) | set(object_ids))
    replacement = ['  - %s' % item for item in merged]
    return lines[:start + 1] + replacement + lines[end:]


def _compose_ledger(
        root: Path,
        objects: Sequence[str],
        *,
        kind: str,
        domain: str,
        owner: str,
        sharing: str,
        reason: str,
        decision_ref: Optional[str],
) -> Tuple[Path, str]:
    path = root / _LEDGER_REL
    if path.is_file():
        try:
            data = common.load_yaml_file(path)
        except Exception as exc:  # noqa: BLE001
            raise OnboardingError('%s 解析失败: %s' % (_LEDGER_REL, exc))
        if not isinstance(data, dict):
            raise OnboardingError('%s 根节点必须是 mapping' % _LEDGER_REL)
    else:
        data = {'version': 1, 'decisions': []}
    entries = data.setdefault('decisions', [])
    if not isinstance(entries, list):
        raise OnboardingError('%s.decisions 必须是列表' % _LEDGER_REL)
    existing = {
        str(item.get('object')) for item in entries
        if isinstance(item, dict) and item.get('object')
    }
    for object_id in objects:
        if object_id in existing:
            continue
        entry = {
            'object': object_id, 'kind': kind, 'domain': domain,
            'owner': owner, 'sharing': sharing, 'reason': reason,
        }
        if decision_ref:
            entry['decision_ref'] = decision_ref
        entries.append(entry)
    header = (
        '# 主数据分类决策账本：记录非默认/批次决策（由 masterdata_onboard --reason 追加）\n'
    )
    text = header + yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False).rstrip('\n') + '\n'
    return path, text


def apply_onboarding(
        root: Path,
        objects: Sequence[str],
        *,
        kind: str,
        domain: str,
        owner: str,
        sharing: str = 'tenant',
        reason: Optional[str] = None,
        decision_ref: Optional[str] = None,
        dry_run: bool = False,
        regenerate: bool = True,
) -> Dict[str, object]:
    """执行纳管；返回 {objects, files, dry_run, generated}。"""
    root = Path(root)
    kind = str(kind or '').strip()
    domain = str(domain or '').strip()
    owner = str(owner or '').strip()
    sharing = str(sharing or '').strip()
    object_ids = [str(x).strip() for x in objects if str(x).strip()]
    if not object_ids:
        raise OnboardingError('至少指定一个 object')
    if kind not in ALLOWED_KINDS:
        raise OnboardingError('kind 必须是 %s，收到 %r' % ('/'.join(ALLOWED_KINDS), kind))
    if sharing not in ALLOWED_SHARING:
        raise OnboardingError(
            'sharing 必须是 %s，收到 %r' % ('/'.join(ALLOWED_SHARING), sharing))
    if not owner:
        raise OnboardingError('owner 不能为空')
    reason = str(reason or '').strip()
    if not reason:
        raise OnboardingError(
            'reason 不能为空：必须记录分类依据（--reason）并写入分类决策账本')

    scope_path, scope_data = _load_scope(root)
    domains = {str(x) for x in (scope_data.get('domains') or [])}
    if domain not in domains:
        raise OnboardingError(
            'domain %r 未在 %s.domains 声明（可用：%s）' % (
                domain, _SCOPE_REL, ', '.join(sorted(domains))))

    planned: Dict[Path, str] = {}
    for object_id in object_ids:
        schema_path = _find_schema_path(root, object_id)
        text = schema_path.read_text(encoding='utf-8')
        try:
            data = yaml.safe_load(text) or {}
        except Exception as exc:  # noqa: BLE001
            raise OnboardingError('%s YAML 解析失败: %s' % (schema_path.name, exc))
        if not isinstance(data, dict):
            raise OnboardingError('%s 根节点必须是 mapping' % schema_path.name)
        if data.get('master_data_profile'):
            raise OnboardingError('对象 %s 已声明 master_data_profile，拒绝覆盖' % object_id)
        planned[schema_path] = _append_profile(text, kind, domain, owner, sharing)

    scope_text = scope_path.read_text(encoding='utf-8')
    new_lines = _add_required_first_batch(scope_text.splitlines(), object_ids)
    planned[scope_path] = '\n'.join(new_lines) + '\n'
    ledger_path, ledger_text = _compose_ledger(
        root, object_ids, kind=kind, domain=domain, owner=owner,
        sharing=sharing, reason=reason, decision_ref=decision_ref)
    planned[ledger_path] = ledger_text

    changed = sorted(str(p.relative_to(root)).replace('\\', '/') for p in planned)
    if dry_run:
        return {'objects': object_ids, 'files': changed, 'dry_run': True,
                'generated': False}
    for path, new_text in planned.items():
        path.write_text(new_text, encoding='utf-8')
    generated = False
    if regenerate:
        _run_registry(root, '--generate')
        _run_registry(root, '--check')
        generated = True
    return {'objects': object_ids, 'files': changed, 'dry_run': False,
            'generated': generated}


def _run_registry(root: Path, mode: str) -> None:
    proc = subprocess.run(
        [sys.executable, '-m', 'meta.tools.masterdata_registry', mode],
        cwd=str(root), capture_output=True, text=True)
    if proc.returncode != 0:
        detail = ((proc.stderr or '') + (proc.stdout or '')).strip()
        raise OnboardingError(
            'masterdata_registry %s 失败：%s' % (mode, detail or 'rc=%s' % proc.returncode))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='主数据对象纳管生成器')
    parser.add_argument('objects', nargs='+', help='要纳管的主数据对象 id')
    parser.add_argument('--kind', required=True, choices=ALLOWED_KINDS)
    parser.add_argument('--domain', required=True)
    parser.add_argument('--owner', required=True)
    parser.add_argument('--sharing', default='tenant', choices=ALLOWED_SHARING)
    parser.add_argument('--reason', required=True,
                        help='分类依据（必填，写入分类决策账本）')
    parser.add_argument('--decision-ref', help='决策记录引用')
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--no-regenerate', action='store_true')
    args = parser.parse_args(argv)
    try:
        result = apply_onboarding(
            Path(args.root), args.objects, kind=args.kind, domain=args.domain,
            owner=args.owner, sharing=args.sharing, reason=args.reason,
            decision_ref=args.decision_ref, dry_run=args.dry_run,
            regenerate=not args.no_regenerate)
    except OnboardingError as exc:
        print('ERROR: %s' % exc, file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_onboard 运行异常: %s' % exc, file=sys.stderr)
        return 2
    mode = 'dry-run' if result['dry_run'] else 'ok'
    print('%s masterdata_onboard: %d object(s) -> %s' % (
        mode, len(result['objects']), ', '.join(result['files'])))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

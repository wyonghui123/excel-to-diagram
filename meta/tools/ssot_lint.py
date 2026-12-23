# -*- coding: utf-8 -*-
"""[OMC-M3 2026-12-22] 元数据审计单一出口（L-M9 / SSOT-G0）。

汇总域 pack 与生成物 --check，输出统一 JSON 审计报告：

- 域 pack：
  - ``org``：``metadata_model_lint``（L-M1~L-M8）
  - ``identity``：``masterdata_relation_lint``（IDR-REL-01~08）
- 元数据门禁：
  - ``ui_view_config``：UI 视图配置 + 组织域生命周期语义（L-M7）
  - ``declaration_gate``：schema 键白名单 + 消费者登记
  - ``org_domain``：组织域策略/枚举/schema 引用
- 生成物漂移：
  - ``sync_schema``：YAML 期望 DDL ↔ generated_schema.sql 快照
  - ``tenant_tables``：租户表注册表
  - ``uid_type_codes``：uid 类型码注册表
  - ``party_merge_registry``：Party 合并引用注册表

兼容旧 CLI 别名：``python -m meta.tools.org_model_lint`` 与
``python -m meta.tools.masterdata_relation_lint`` 保持原入口与输出。

[MD-META P0 2026-12-23] 报告新增：

- ``packs.<id>.rules[]``：规则元数据（id/severity/owner/source/count）；
- ``artifacts``：``meta/config/artifact_registry.yaml`` 与 ``meta/generated/**``
  一一对应校验摘要（missing/orphaned/unwired/errors）；
- ``exemptions``：豁免台账（org_scope_exemptions.yaml 的 ORG_SCOPE +
  metadata_exemptions，以及 schema relation/merge 豁免；均带 owner/expiry，
  缺治理字段或 registry 校验失败 fail-closed）。
- ``checks[].id == 'artifact_drift'``：全量并行调用生成物注册表 check 命令；
  ``--fast`` 下跳过但要求每个跳过项都有等价 pre-commit hook（无盲区）。

用法::

    python -m meta.tools.ssot_lint
    python -m meta.tools.ssot_lint --json
    python -m meta.tools.ssot_lint --out meta/generated/ssot_lint_report.json
    python -m meta.tools.ssot_lint --skip sync_schema,uid_type_codes

退出码：0 通过；1 存在失败。
"""
from __future__ import annotations

import argparse
import datetime
import importlib
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 生成物漂移检查（子进程复用既有 CLI，保证输出口径一致）
ARTIFACT_CHECKS: Sequence[Tuple[str, Tuple[str, ...]]] = (
    ('sync_schema', ('-m', 'meta.tools.sync_schema', '--check',
                     '--against', 'snapshot', '--tracked-only')),
    ('tenant_tables', ('tools/gen_tenant_tables.py', '--check', '--tracked-only')),
    ('uid_type_codes', ('tools/gen_uid_type_codes.py', '--check', '--tracked-only')),
    ('party_merge_registry', ('-m', 'meta.tools.party_merge_registry', '--check')),
    ('legacy_registry', ('-m', 'meta.tools.legacy_registry', '--check')),
)

CHECK_IDS: Tuple[str, ...] = (
    'ui_view_config', 'declaration_gate', 'org_domain',
) + tuple(item[0] for item in ARTIFACT_CHECKS)


@dataclass(frozen=True)
class DomainPack:
    """域 pack 注册项（SSOT-G0）：规则模块 + 规则清单 + 执行入口。

    ``rules`` 必须与 ``module.RULES`` 完全一致；差异（删项/新增未声明引用）
    在报告 ``summary.pack_errors`` 中 fail-closed。
    ``runner`` 为 ssot_lint 模块内函数名（保留旧测试 monkeypatch 语义），
    也可直接提供可调用对象供新域 pack 注册。
    """
    id: str
    module: str
    rules: Tuple[str, ...]
    runner: Any
    inputs: str = 'root'      # root | schema
    description: str = ''


DOMAIN_PACKS: Dict[str, DomainPack] = {
    'org': DomainPack(
        id='org',
        module='meta.tools.metadata_model_lint',
        rules=('L-M1', 'L-M2', 'L-M3', 'L-M4', 'L-M5', 'L-M6', 'L-M7', 'L-M8',
               'L-M9', 'L-M10',
               'ORG-REL-01', 'ORG-REL-02', 'ORG-REL-03', 'ORG-REL-04', 'ORG-REL-05'),
        runner='_run_org_pack',
        inputs='schema',
        description='组织域元数据模型 lint',
    ),
    'identity': DomainPack(
        id='identity',
        module='meta.tools.masterdata_relation_lint',
        rules=('IDR-REL-01', 'IDR-REL-02', 'IDR-REL-03', 'IDR-REL-04',
               'IDR-REL-05', 'IDR-REL-06', 'IDR-REL-07', 'IDR-REL-08'),
        runner='_run_identity_pack',
        inputs='root',
        description='身份/角色主数据关系契约 lint',
    ),
    'item_location': DomainPack(
        id='item_location',
        module='meta.core.item_location_contract',
        rules=('ITEM-BND-01', 'ITEM-BND-02', 'ITEM-BND-03', 'ITEM-BND-04',
               'ITEM-BND-05', 'LOC-REL-01', 'LOC-REL-02', 'LOC-REL-03',
               'LOC-REL-04', 'LOC-REL-05', 'LOC-REL-06'),
        runner='_run_item_location_pack',
        inputs='root',
        description='物品/产品边界与多态位置引用契约 lint',
    ),
    'masterdata_target': DomainPack(
        id='masterdata_target',
        module='meta.core.masterdata_target_contract',
        rules=('MD-TARGET-01', 'MD-TARGET-02', 'MD-TARGET-03',
               'MD-TARGET-04', 'MD-TARGET-05',
               'MD-DEP-01', 'MD-DEP-02', 'MD-DEP-03'),
        runner='_run_masterdata_target_pack',
        inputs='root',
        description='主数据引用目标治理与反向交易依赖契约 lint',
    ),
}

#: 平台必需域 pack（删除注册项即失败）
REQUIRED_PACK_IDS: Tuple[str, ...] = ('org', 'identity', 'item_location',
                                      'masterdata_target')

#: 规则元数据必填键（MD-META-05）
RULE_META_REQUIRED: Tuple[str, ...] = ('severity', 'owner', 'source')

#: 生成物注册表（MD-META-03）
ARTIFACT_REGISTRY_REL = 'meta/config/artifact_registry.yaml'

#: fast 模式跳过项 → 等价 pre-commit hook id（必须与 .pre-commit-config.yaml 对齐）
FAST_DELEGATE_HOOKS = {
    'ui_view_config': 'ui-view-config',
    'declaration_gate': 'declaration-gate',
    'sync_schema': 'schema-drift',
    'tenant_tables': 'tenant-tables-drift',
    'uid_type_codes': 'uid-type-codes-drift',
    'party_merge_registry': 'party-merge-registry',
    'legacy_registry': 'legacy-registry',
    'masterdata_target': 'masterdata-target',
}
ARTIFACT_REQUIRED_KEYS: Tuple[str, ...] = (
    'path', 'inputs', 'generator', 'check', 'owner',
    'runtime_consumed', 'readonly', 'precommit_hook',
)


def _command_exists(command: str, root: Path) -> bool:
    """校验注册表中的 generator/check 命令可解析（python -m 模块或脚本存在）。"""
    tokens = str(command or '').split()
    if not tokens:
        return False
    if len(tokens) >= 3 and tokens[0].lower() in ('python', 'python3', 'py') \
            and tokens[1] == '-m':
        rel = tokens[2].replace('.', '/')
        return (root / (rel + '.py')).is_file() or (
            root / rel / '__init__.py').is_file()
    for token in tokens:
        if token.endswith('.py'):
            return (root / token).is_file()
    return False


def collect_artifact_report(root: Path) -> Dict[str, Any]:
    """校验 artifact_registry.yaml 与 meta/generated/** 一一对应（MD-META-03）。"""
    errors: List[str] = []
    entries: List[Dict[str, Any]] = []
    registered: Dict[str, Dict[str, Any]] = {}
    registry_path = root / ARTIFACT_REGISTRY_REL
    raw: Any = None
    if not registry_path.is_file():
        errors.append('artifact_registry 缺失: %s' % ARTIFACT_REGISTRY_REL)
    else:
        from meta.core import yaml_compat
        try:
            raw = yaml_compat.safe_load(registry_path.read_text(encoding='utf-8'))
        except Exception as exc:  # noqa: BLE001
            errors.append('artifact_registry YAML 解析失败: %s: %s' % (
                type(exc).__name__, exc))
    items = raw.get('artifacts') if isinstance(raw, dict) else None
    if raw is not None and not isinstance(items, list):
        errors.append('artifact_registry 缺少 artifacts 列表')
    for index, item in enumerate(items or ()):
        if not isinstance(item, dict):
            errors.append('artifacts[%d] 必须为映射' % index)
            continue
        path = str(item.get('path') or '').strip()
        parts = path.replace('\\', '/').split('/')
        if not path or '..' in parts or parts[:2] != ['meta', 'generated'] \
                or len(parts) < 3:
            errors.append('artifacts[%d] path 非法: %r' % (index, path))
            continue
        if path in registered:
            errors.append('artifact 重复登记: %s' % path)
            continue
        missing_keys = [key for key in ARTIFACT_REQUIRED_KEYS if key not in item]
        if missing_keys:
            errors.append('artifact %s 缺少字段: %s' % (
                path, ','.join(missing_keys)))
        inputs = item.get('inputs')
        if not isinstance(inputs, list) or not inputs or any(
                not isinstance(source, str) or not source.strip()
                for source in inputs):
            errors.append('artifact %s inputs 必须为非空字符串列表' % path)
        owner = str(item.get('owner') or '').strip()
        if not owner:
            errors.append('artifact %s 缺少 owner' % path)
        hook = item.get('precommit_hook')
        hook_id = str(hook or '').strip()
        if not hook_id:
            errors.append(
                'artifact %s 未接入等价 pre-commit hook（precommit_hook 必填）' % path)
        for flag in ('runtime_consumed', 'readonly'):
            if flag in item and not isinstance(item.get(flag), bool):
                errors.append('artifact %s %s 必须为布尔值' % (path, flag))
        for key in ('generator', 'check'):
            command = item.get(key)
            if not isinstance(command, str) or not command.strip():
                errors.append('artifact %s 缺少 %s 命令' % (path, key))
            elif not _command_exists(command, root):
                errors.append('artifact %s %s 命令不可解析: %s' % (
                    path, key, command))
        if not (root / path).is_file():
            errors.append('artifact 登记文件不存在: %s' % path)
        entry = {
            'path': path,
            'inputs': list(inputs) if isinstance(inputs, list) else [],
            'generator': str(item.get('generator') or ''),
            'check': str(item.get('check') or ''),
            'owner': owner,
            'runtime_consumed': bool(item.get('runtime_consumed')),
            'readonly': bool(item.get('readonly')),
            'precommit_hook': hook_id or None,
        }
        registered[path] = entry
        entries.append(entry)
    generated_dir = root / 'meta' / 'generated'
    disk_files = sorted(
        'meta/generated/' + path.name for path in generated_dir.glob('*')
        if path.is_file() and not path.name.startswith('.')) \
        if generated_dir.is_dir() else []
    missing = [path for path in disk_files if path not in registered]
    orphaned = [path for path in registered if path not in disk_files]
    if missing:
        errors.append('未登记生成物: %s' % ','.join(missing))
    unwired = [entry['path'] for entry in entries
               if not entry.get('precommit_hook')]
    runtime_consumed = [entry['path'] for entry in entries
                        if entry.get('runtime_consumed')]
    return {
        'registry': ARTIFACT_REGISTRY_REL,
        'ok': not errors,
        'entry_count': len(entries),
        'generated_files': len(disk_files),
        'missing': missing,
        'orphaned': orphaned,
        'unwired': unwired,
        'runtime_consumed': runtime_consumed,
        'entries': entries,
        'errors': errors,
    }


def artifact_drift_check(root: Path) -> Dict[str, Any]:
    """全量生成物漂移检查（MD-META-04）：并行调用注册表 check 命令。"""
    import subprocess
    started = time.monotonic()
    report = collect_artifact_report(root)
    entries = list(report.get('entries') or ())

    def run_one(entry: Dict[str, Any]) -> Dict[str, Any]:
        check_started = time.monotonic()
        command = str(entry.get('check') or '')
        tokens = command.split()
        if tokens and tokens[0].lower() in ('python', 'python3', 'py'):
            tokens[0] = sys.executable
        try:
            proc = subprocess.run(
                tokens, cwd=str(root), capture_output=True, text=True,
                timeout=240)
            output = ((proc.stdout or '') + '\n' + (proc.stderr or '')).strip()
            tail = output.splitlines()[-8:]
            return {
                'path': entry.get('path'),
                'check': command,
                'ok': proc.returncode == 0,
                'returncode': proc.returncode,
                'duration_ms': int((time.monotonic() - check_started) * 1000),
                'tail': tail,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                'path': entry.get('path'),
                'check': command,
                'ok': False,
                'returncode': -1,
                'duration_ms': int((time.monotonic() - check_started) * 1000),
                'tail': ['%s: %s' % (type(exc).__name__, exc)],
            }

    results: List[Dict[str, Any]] = []
    if entries:
        with ThreadPoolExecutor(max_workers=min(6, len(entries))) as pool:
            results = list(pool.map(run_one, entries))
    errors = list(report.get('errors') or ())
    for item in results:
        if not item.get('ok'):
            errors.append('artifact_drift %s 失败: %s' % (
                item.get('path'), ' | '.join(item.get('tail') or [])[:500]))
    return {
        'id': 'artifact_drift',
        'ok': not errors,
        'duration_ms': int((time.monotonic() - started) * 1000),
        'errors': errors,
        'artifacts': results,
    }


def _collect_exemption_ledger(root: Path,
                              packs: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """导出豁免台账（MD-META-06：统一载体；缺 owner/expiry 或校验失败即 fail-closed）。"""
    items: List[Dict[str, Any]] = []

    def add(rule: str, obj: str, path: str, reason: Any, carrier: str,
            owner: Any = None, expiry: Any = None) -> None:
        items.append({
            'rule': rule,
            'object': obj,
            'path': path,
            'reason': str(reason or ''),
            'carrier': carrier,
            'owner': owner,
            'expiry': expiry,
        })

    # [MD-META-06] org pack 的 L-M4/L-M5/L-M8 豁免已全部迁移到声明载体，
    # 不再从代码豁免列表入账（避免同一事实双载体）。
    from meta.core import exemption_registry, yaml_compat
    registry_carrier = exemption_registry.REGISTRY_REL
    for item in exemption_registry.org_scope_exemptions(root):
        add('ORG_SCOPE', str(item.get('object') or ''), '',
            item.get('reason'), registry_carrier,
            item.get('owner'), item.get('expiry'))
    for (rule, obj, field), item in sorted(
            exemption_registry.metadata_exemptions(root).items()):
        add(rule, obj, 'fields.%s' % field if field else '',
            item.get('reason'), registry_carrier,
            item.get('owner'), item.get('expiry'))
    schema_dir = root / 'meta' / 'schemas'
    for path in sorted(schema_dir.glob('*.yaml')):
        if path.name.startswith('_') or path.name == 'org_scope_exemptions.yaml':
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except OSError:
            continue
        if 'relation_exempt_reason' not in text and \
                'merge_exempt_reason' not in text:
            continue
        try:
            raw = yaml_compat.safe_load(text) or {}
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(raw, dict):
            continue
        oid = str(raw.get('id') or path.stem)
        carrier = 'meta/schemas/%s' % path.name
        for field in raw.get('fields') or ():
            if isinstance(field, dict) and any(
                    key in field for key in (
                        'relation_exempt_reason', 'relation_exempt_owner',
                        'relation_exempt_expiry')):
                add('REL-C-10', oid, 'fields.%s' % field.get('id', ''),
                    field.get('relation_exempt_reason'), carrier,
                    field.get('relation_exempt_owner'),
                    field.get('relation_exempt_expiry'))
        for relation in raw.get('relations') or ():
            if isinstance(relation, dict) and relation.get('merge_exempt_reason'):
                add('IDR-REL-05', oid, 'relations.%s' % relation.get('id', ''),
                    relation.get('merge_exempt_reason'), carrier)
    by_carrier: Dict[str, int] = {}
    by_rule: Dict[str, int] = {}
    for item in items:
        by_carrier[item['carrier']] = by_carrier.get(item['carrier'], 0) + 1
        by_rule[item['rule']] = by_rule.get(item['rule'], 0) + 1
    errors = exemption_registry.validate_registry(root)
    for item in items:
        label = '%s@%s:%s' % (
            item.get('rule'), item.get('object'), item.get('path') or '-')
        if not str(item.get('owner') or '').strip():
            errors.append('豁免缺少 owner: %s' % label)
        if not str(item.get('expiry') or '').strip():
            errors.append('豁免缺少 expiry: %s' % label)
    return {
        'total': len(items),
        'by_carrier': by_carrier,
        'by_rule': by_rule,
        'missing_owner': sum(1 for item in items if not item.get('owner')),
        'missing_expiry': sum(1 for item in items if not item.get('expiry')),
        'errors': errors,
        'items': items,
    }


def _pack_rule_entries(pack: DomainPack, result: Any) -> List[Dict[str, Any]]:
    """按 pack 声明顺序输出 rules[]（id/severity/owner/source/count）。"""
    try:
        module = importlib.import_module(pack.module)
        meta = getattr(module, 'RULE_META', {}) or {}
    except Exception:  # noqa: BLE001
        meta = {}
    summary = result.get('summary') if isinstance(result, dict) else {}
    by_rule = summary.get('by_rule') if isinstance(summary, dict) else {}
    if not isinstance(by_rule, dict):
        by_rule = {}
    rules: List[Dict[str, Any]] = []
    for rule in pack.rules:
        rule_meta = meta.get(rule) if isinstance(meta, dict) else {}
        if not isinstance(rule_meta, dict):
            rule_meta = {}
        rules.append({
            'id': rule,
            'severity': str(rule_meta.get('severity') or ''),
            'owner': str(rule_meta.get('owner') or ''),
            'source': str(rule_meta.get('source') or ''),
            'count': int(by_rule.get(rule, 0) or 0),
        })
    return rules


def _resolve_pack_runner(pack: DomainPack) -> Optional[Any]:
    if callable(pack.runner):
        return pack.runner
    name = str(pack.runner or '')
    if not name:
        return None
    candidate = globals().get(name)
    return candidate if callable(candidate) else None


def _validate_pack_registry(packs: Dict[str, DomainPack]) -> List[str]:
    errors: List[str] = []
    for required in REQUIRED_PACK_IDS:
        if required not in packs:
            errors.append('pack:%s 未在 DOMAIN_PACKS 注册' % required)
    seen_rule: Dict[str, str] = {}
    for pack in packs.values():
        if not str(pack.id or '').strip():
            errors.append('pack 注册项缺少 id')
            continue
        if not isinstance(pack.rules, (tuple, list)) or not pack.rules:
            errors.append('pack:%s 未声明 rules' % pack.id)
            continue
        if len(pack.rules) != len(set(pack.rules)):
            errors.append('pack:%s 规则声明存在重复项' % pack.id)
        for rule in pack.rules:
            owner = seen_rule.get(rule)
            if owner and owner != pack.id:
                errors.append(
                    'pack:%s 规则 %s 与 pack:%s 重复声明' % (pack.id, rule, owner))
            seen_rule[rule] = pack.id
    return errors


def _validate_pack(pack: DomainPack, result: Any) -> List[str]:
    """fail-closed 校验：模块规则清单 ↔ 注册表声明 ↔ 执行结果。"""
    errors: List[str] = []
    try:
        module = importlib.import_module(pack.module)
    except Exception as exc:  # noqa: BLE001
        return ['pack:%s 规则模块不可导入 %s: %s: %s' % (
            pack.id, pack.module, type(exc).__name__, exc)]
    module_rules = getattr(module, 'RULES', None)
    if not isinstance(module_rules, (tuple, list)) or not module_rules:
        errors.append('pack:%s 模块 %s 未声明 RULES' % (pack.id, pack.module))
    else:
        if len(module_rules) != len(set(module_rules)):
            errors.append('pack:%s 模块 %s RULES 存在重复项' % (pack.id, pack.module))
        declared = set(pack.rules)
        implemented = set(module_rules)
        missing = sorted(declared - implemented)
        extra = sorted(implemented - declared)
        if missing:
            errors.append('pack:%s 校验项缺失: %s' % (pack.id, ','.join(missing)))
        if extra:
            errors.append('pack:%s 存在未声明规则引用: %s' % (
                pack.id, ','.join(extra)))
    rule_meta = getattr(module, 'RULE_META', None)
    if not isinstance(rule_meta, dict) or not rule_meta:
        errors.append('pack:%s 模块 %s 未声明 RULE_META' % (pack.id, pack.module))
    else:
        missing_meta = [rule for rule in pack.rules if rule not in rule_meta]
        if missing_meta:
            errors.append('pack:%s 规则缺少 RULE_META: %s' % (
                pack.id, ','.join(missing_meta)))
        for rule in pack.rules:
            meta = rule_meta.get(rule)
            if not isinstance(meta, dict):
                continue
            missing_fields = [key for key in RULE_META_REQUIRED
                              if not str(meta.get(key) or '').strip()]
            if missing_fields:
                errors.append('pack:%s 规则 %s RULE_META 缺少: %s' % (
                    pack.id, rule, ','.join(missing_fields)))
    if not isinstance(result, dict):
        errors.append('pack:%s 结果必须为映射' % pack.id)
        return errors
    summary = result.get('summary')
    if not isinstance(summary, dict):
        errors.append('pack:%s 结果缺少 summary' % pack.id)
    else:
        by_rule = summary.get('by_rule')
        if isinstance(by_rule, dict):
            undeclared = sorted(set(by_rule) - set(pack.rules))
            if undeclared:
                errors.append('pack:%s 输出未声明规则: %s' % (
                    pack.id, ','.join(undeclared)))
            unexecuted = [rule for rule in pack.rules if rule not in by_rule]
            if unexecuted:
                errors.append('pack:%s 校验项未执行: %s' % (
                    pack.id, ','.join(unexecuted)))
    for key in ('violations', 'issues'):
        for item in result.get(key) or ():
            if not isinstance(item, dict):
                continue
            rule = item.get('rule')
            if rule and rule not in pack.rules:
                errors.append('pack:%s 违规项引用未声明规则: %r' % (pack.id, rule))
    return errors


def _execute_pack(pack: DomainPack, root: Path,
                  docs: Optional[Sequence[Tuple[str, Any]]],
                  schema_dir: Optional[str]) -> Dict[str, Any]:
    runner = _resolve_pack_runner(pack)
    if runner is None:
        return {
            'ok': False,
            'summary': {},
            'errors': ['pack:%s 执行入口未注册: %s' % (pack.id, pack.runner)],
        }
    try:
        if pack.inputs == 'schema':
            result = runner(docs, schema_dir)
        elif pack.inputs == 'none':
            result = runner()
        else:
            result = runner(root)
    except Exception as exc:  # noqa: BLE001
        return {
            'ok': False,
            'summary': {},
            'errors': ['pack:%s 执行异常: %s: %s' % (
                pack.id, type(exc).__name__, exc)],
        }
    errors = _validate_pack(pack, result)
    entry = dict(result) if isinstance(result, dict) else {
        'ok': False, 'summary': {}, 'errors': []}
    entry['rules'] = _pack_rule_entries(pack, result)
    if errors:
        entry['ok'] = False
        entry['errors'] = list(entry.get('errors') or ()) + errors
    return entry


def _run_subprocess(argv: Sequence[str], root: Path, timeout: int = 300) -> Dict[str, Any]:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            [sys.executable] + list(argv), cwd=str(root),
            capture_output=True, text=True, timeout=timeout)
        output = ((proc.stderr or '') + (proc.stdout or '')).strip()
        lines = output.splitlines()
        return {
            'ok': proc.returncode == 0,
            'returncode': proc.returncode,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': [] if proc.returncode == 0 else lines[-20:],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            'ok': False,
            'returncode': -1,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': ['%s: %s' % (type(exc).__name__, exc)],
        }


def _check_ui_view_config(docs: Optional[Sequence[Tuple[str, Any]]]) -> List[str]:
    from meta.tools import validate_ui_view_config as ui_mod
    result = ui_mod.validate_docs(docs=list(docs) if docs is not None else None)
    errors: List[str] = []
    for key in ('schema', 'widget', 'field', 'contract'):
        for item in result.get(key) or ():
            errors.append('%s: %s' % (key, ' | '.join(str(x) for x in item)))
    return errors


def _check_declaration_gate() -> List[str]:
    from meta.tools import declaration_gate as gate_mod
    errors: List[str] = []
    for source, path, message in gate_mod.collect_errors():
        errors.append('%s | %s | %s' % (source, path, message))
    errors.extend(gate_mod.collect_consumer_errors())
    return errors


def _check_org_domain() -> List[str]:
    from meta.tools import org_domain as domain_tool
    return list(domain_tool.run_check())


def _run_org_pack(docs: Optional[Sequence[Tuple[str, Any]]],
                  schema_dir: Optional[str]) -> Dict[str, Any]:
    from meta.tools import metadata_model_lint
    result = metadata_model_lint.run_lint(docs=docs, schema_dir=schema_dir)
    return {
        'ok': result['ok'],
        'summary': result['summary'],
        'violations': result['violations'],
        'exemptions': result['exemptions'],
    }


def relation_contract_check(root: Path) -> Dict[str, Any]:
    """REL-C-01..14 跨域关系契约检查（单一实现 meta.core.relation_contract）。"""
    started = time.monotonic()
    try:
        from meta.core import relation_contract as rc
        schemas = rc.load_schema_documents(root)
        issues = rc.validate_all(schemas)
        errors = [item for item in issues
                  if str(item.get('severity') or 'error').lower() == 'error']
        warnings = [item for item in issues if item not in errors]
        summary = rc.summarize(issues)
        error_messages = [
            '{0}({1}) {2}.{3}.{4}: {5}'.format(
                item.get('code') or '', item.get('error_code') or '',
                item.get('object') or '',
                item.get('relation') or '-', item.get('field') or '-',
                item.get('message') or '')
            for item in errors]
        return {
            'id': 'relation_contract',
            'ok': not errors,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': error_messages,
            'issues': errors,
            'warnings': warnings,
            'summary': summary,
            'by_rule': summary.get('by_rule') or {},
            'rules': [
                dict(rule_id=rule_id, **rc.RULE_META.get(rule_id, {}),
                     count=int((summary.get('by_rule') or {}).get(rule_id, 0)))
                for rule_id in rc.RULES
            ],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            'id': 'relation_contract',
            'ok': False,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': ['%s: %s' % (type(exc).__name__, exc)],
            'issues': [], 'warnings': [], 'summary': {}, 'by_rule': {},
            'rules': [],
        }


def org_relation_parity_check(root: Path) -> Dict[str, Any]:
    """[ORG-ALIGN-P0-6/P2-4] schema parity_registry 元数据执行器（无硬编码 SQL 清单）。"""
    started = time.monotonic()
    try:
        from meta.core import org_relation_contract as orc
        from meta.core import relation_contract as rc
        schemas = rc.load_schema_documents(root)
        report = orc.execute_parity(schemas, root=root)
        errors = list(report.get('errors') or [])
        warnings = list(report.get('warnings') or [])
        return {
            'id': 'org_relation_parity',
            'ok': not errors,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': errors,
            'warnings': warnings,
            'executed': bool(report.get('executed')),
            'database': report.get('database'),
            'results': report.get('results') or [],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            'id': 'org_relation_parity',
            'ok': False,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': ['%s: %s' % (type(exc).__name__, exc)],
            'warnings': [], 'executed': False, 'database': None, 'results': [],
        }


def _run_item_location_pack(root: Path) -> Dict[str, Any]:
    """[ITEM-LOC P0-5] item_location 域 pack（单实现 meta.core.item_location_contract）。"""
    from meta.core import item_location_contract as ilc
    from meta.core import relation_contract as rc
    schemas = rc.load_schema_documents(root)
    result = ilc.check_item_location(schemas, root=root)
    issues = result.get('issues') or []
    summary = dict(result.get('summary') or {})
    summary.setdefault('issues', len(issues))
    return {
        'ok': summary.get('errors', 0) == 0,
        'summary': summary,
        'issues': issues,
    }


def _run_masterdata_target_pack(root: Path) -> Dict[str, Any]:
    """[MD-TARGET P0-2] masterdata_target 域 pack（单实现 meta.core.masterdata_target_contract）。"""
    from meta.core import masterdata_target_contract as mtd
    result = mtd.check_pack(root)
    return {
        'ok': bool(result.get('ok')),
        'summary': dict(result.get('summary') or {}),
        'issues': list(result.get('issues') or ()),
    }


def item_location_parity_check(root: Path) -> Dict[str, Any]:
    """[ITEM-LOC P0-6] 声明元数据驱动的派生只读数据审计（无手写重复 SQL）。"""
    started = time.monotonic()
    try:
        from meta.core import item_location_contract as ilc
        from meta.core import relation_contract as rc
        schemas = rc.load_schema_documents(root)
        report = ilc.execute_audit(schemas, root=root)
        errors = list(report.get('errors') or [])
        warnings = list(report.get('warnings') or [])
        return {
            'id': 'item_location_parity',
            'ok': not errors,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': errors,
            'warnings': warnings,
            'executed': bool(report.get('executed')),
            'database': report.get('database'),
            'results': report.get('results') or [],
            'skipped': int(report.get('skipped') or 0),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            'id': 'item_location_parity',
            'ok': False,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'errors': ['%s: %s' % (type(exc).__name__, exc)],
            'warnings': [], 'executed': False, 'database': None,
            'results': [], 'skipped': 0,
        }


def _run_identity_pack(root: Path) -> Dict[str, Any]:
    from meta.tools import masterdata_relation_lint
    issues = masterdata_relation_lint.collect_issues(root)
    by_rule: Dict[str, int] = {
        rule: 0 for rule in getattr(masterdata_relation_lint, 'RULES', ())}
    for item in issues:
        rule = item.get('rule')
        if rule:
            by_rule[rule] = by_rule.get(rule, 0) + 1
    return {
        'ok': not issues,
        'summary': {'issues': len(issues), 'by_rule': by_rule},
        'issues': issues,
    }


def run_report(root: Optional[Path] = None,
               *, docs: Optional[Sequence[Tuple[str, Any]]] = None,
               schema_dir: Optional[str] = None,
               skip: Sequence[str] = (),
               fast: bool = False) -> Dict[str, Any]:
    """执行域 pack 与门禁，返回统一审计报告（可序列化为 JSON）。

    ``fast=True`` 时由专属 hook 拦截的检查（ui_view_config/declaration_gate 与
    生成物漂移 sync_schema/tenant_tables/uid_type_codes/party_merge_registry）
    不重复执行，报告保留条目标记 ``skipped`` 并注明拦截方；域 pack 与
    org_domain 配置校验仍全量执行，审计/CI 默认全量执行。
    """
    root = Path(root or ROOT)
    skipped = {str(item).strip() for item in skip if str(item).strip()}
    started = time.monotonic()

    packs: Dict[str, Dict[str, Any]] = {}
    pack_errors: List[str] = _validate_pack_registry(DOMAIN_PACKS)
    for pack in DOMAIN_PACKS.values():
        if pack.id in skipped:
            continue
        packs[pack.id] = _execute_pack(pack, root, docs, schema_dir)
        for error in packs[pack.id].get('errors') or ():
            if error not in pack_errors:
                pack_errors.append(error)

    def run_in_process(check_id: str, runner) -> Dict[str, Any]:
        check_started = time.monotonic()
        try:
            errors = list(runner())
            return {
                'id': check_id,
                'ok': not errors,
                'duration_ms': int((time.monotonic() - check_started) * 1000),
                'errors': errors,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                'id': check_id,
                'ok': False,
                'duration_ms': int((time.monotonic() - check_started) * 1000),
                'errors': ['%s: %s' % (type(exc).__name__, exc)],
            }

    in_process = (
        ('ui_view_config', lambda: _check_ui_view_config(docs)),
        ('declaration_gate', _check_declaration_gate),
        ('org_domain', _check_org_domain),
    )
    # fast 模式下由专属 pre-commit hook 拦截的检查（报告仍显式标记 skipped）
    fast_delegate_hooks = {
        check_id: 'pre-commit hook %s' % hook_id
        for check_id, hook_id in FAST_DELEGATE_HOOKS.items()
    }

    def run_artifact(check_id: str, argv: Tuple[str, ...]) -> Dict[str, Any]:
        entry = _run_subprocess(argv, root)
        entry['id'] = check_id
        return entry

    # 保持顺序：先进程内、后生成物；并行执行压缩总耗时（门禁预算）
    task_fns = []
    for check_id, runner in in_process:
        if check_id in skipped:
            continue
        if fast and check_id in fast_delegate_hooks:
            continue
        task_fns.append((check_id, lambda runner=runner, cid=check_id: run_in_process(cid, runner)))
    if 'relation_contract' not in skipped:
        task_fns.append(('relation_contract',
                         lambda: relation_contract_check(root)))
    if 'org_relation_parity' not in skipped:
        task_fns.append(('org_relation_parity',
                         lambda: org_relation_parity_check(root)))
    if 'item_location_parity' not in skipped:
        task_fns.append(('item_location_parity',
                         lambda: item_location_parity_check(root)))
    artifact_drift_in_fast = False
    if 'artifact_drift' not in skipped:
        if fast:
            artifact_drift_in_fast = True
        else:
            task_fns.append(('artifact_drift',
                             lambda: artifact_drift_check(root)))
    for check_id, argv in ARTIFACT_CHECKS:
        if check_id in skipped:
            continue
        if fast:
            continue
        task_fns.append((check_id, lambda argv=argv, cid=check_id: run_artifact(cid, argv)))
    checks: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(fn) for _, fn in task_fns]
        for future in futures:
            checks.append(future.result())
    if fast:
        for check_id, _runner in in_process:
            if check_id in skipped or check_id not in fast_delegate_hooks:
                continue
            checks.append({
                'id': check_id,
                'ok': True,
                'skipped': True,
                'duration_ms': 0,
                'errors': [],
                'note': 'fast 模式跳过：由 %s 拦截' % fast_delegate_hooks[check_id],
            })
        for check_id, _argv in ARTIFACT_CHECKS:
            if check_id in skipped:
                continue
            checks.append({
                'id': check_id,
                'ok': True,
                'skipped': True,
                'duration_ms': 0,
                'errors': [],
                'note': 'fast 模式跳过：由 %s 拦截' % (
                    fast_delegate_hooks.get(check_id)
                    or '专属门禁（pre-commit hook / agent_done 检查）'),
            })
        if artifact_drift_in_fast:
            checks.append({
                'id': 'artifact_drift',
                'ok': True,
                'skipped': True,
                'duration_ms': 0,
                'errors': [],
                'note': 'fast 模式跳过：10 个生成物均已接入等价 pre-commit hook（artifact_registry.precommit_hook）',
            })

    failed = [name for name, pack in packs.items() if not pack.get('ok')]
    if pack_errors and not any(name.startswith('pack:') or name == 'pack' for name in failed):
        failed.append('pack_registry')
    failed.extend(item['id'] for item in checks if not item.get('ok'))
    artifact_report = collect_artifact_report(root)
    if not artifact_report.get('ok'):
        failed.append('artifacts')
    exemption_ledger = _collect_exemption_ledger(root, packs)
    if exemption_ledger.get('errors'):
        failed.append('exemption_registry')
    skipped_ids = list(skipped) + [
        item['id'] for item in checks if item.get('skipped')]
    org_violations = sum(
        len(pack.get('violations') or ()) for pack in packs.values()
    ) + sum(len(pack.get('issues') or ()) for pack in packs.values())
    parity_check = next((item for item in checks
                         if item.get('id') == 'org_relation_parity'), None)
    il_parity = next((item for item in checks
                      if item.get('id') == 'item_location_parity'), None)
    check_errors = sum(len(item.get('errors') or ()) for item in checks)
    return {
        'schema_version': 1,
        'tool': 'ssot_lint',
        'ok': not failed,
        'root': str(root),
        'generated_at': datetime.datetime.now(
            datetime.timezone.utc).isoformat(timespec='seconds'),
        'duration_ms': int((time.monotonic() - started) * 1000),
        'packs': packs,
        'checks': checks,
        'artifacts': artifact_report,
        'exemptions': exemption_ledger,
        # [ORG-ALIGN-P0-6] parity 执行结果稳定输出（metadata 驱动，无硬编码 SQL）
        'org_relation_parity': {
            'executed': bool(parity_check.get('executed')) if parity_check else False,
            'database': parity_check.get('database') if parity_check else None,
            'results': parity_check.get('results') if parity_check else [],
            'warnings': parity_check.get('warnings') if parity_check else [],
            'errors': parity_check.get('errors') if parity_check else [],
        },
        # [ITEM-LOC P0-6] 派生数据审计稳定输出（字段固定：executed/database/results/skipped/errors/warnings）
        'item_location_parity': {
            'executed': bool(il_parity.get('executed')) if il_parity else False,
            'database': il_parity.get('database') if il_parity else None,
            'results': il_parity.get('results') if il_parity else [],
            'skipped': int(il_parity.get('skipped') or 0) if il_parity else 0,
            'errors': il_parity.get('errors') if il_parity else [],
            'warnings': il_parity.get('warnings') if il_parity else [],
        },
        'summary': {
            'packs': len(packs),
            'checks': len(checks),
            'failed': failed,
            'skipped': skipped_ids,
            'profile': 'fast' if fast else 'full',
            'violations': org_violations,
            'check_errors': check_errors,
            'objects': (packs.get('org', {}).get('summary') or {}).get('objects', 0),
            'pack_errors': pack_errors,
            'artifacts': artifact_report.get('entry_count', 0),
            'artifact_errors': len(artifact_report.get('errors') or ()),
            'exemptions': exemption_ledger.get('total', 0),
            'exemption_errors': len(exemption_ledger.get('errors') or ()),
            'missing_exemption_owner': exemption_ledger.get('missing_owner', 0),
            'missing_exemption_expiry': exemption_ledger.get('missing_expiry', 0),
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='元数据审计单一出口（L-M9）')
    parser.add_argument('--root', default=str(ROOT))
    parser.add_argument('--schema-dir', default=None)
    parser.add_argument('--skip', default='', help='跳过的 pack/check id（逗号分隔）')
    parser.add_argument('--fast', action='store_true',
                        help='快速模式：跳过生成物子进程检查（由专属 hook 拦截）')
    parser.add_argument('--strict', action='store_true',
                        help='严格模式（与默认全量口径一致，保留以兼容 spec 命令）')
    parser.add_argument('--json', action='store_true', help='stdout 输出 JSON 报告')
    parser.add_argument('--out', default=None, help='将 JSON 报告写入文件')
    args = parser.parse_args(argv)

    report = run_report(
        Path(args.root), schema_dir=args.schema_dir,
        skip=[item for item in args.skip.split(',') if item.strip()],
        fast=args.fast)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for name, pack in report['packs'].items():
            if pack.get('ok'):
                print('[OK] pack:%s' % name)
            else:
                print('[FAIL] pack:%s' % name)
                for item in (pack.get('violations') or pack.get('issues') or ())[:20]:
                    print('     %s' % json.dumps(item, ensure_ascii=False))
                for error in (pack.get('errors') or ())[:20]:
                    print('     %s' % error)
        for error in (report['summary'].get('pack_errors') or ())[:20]:
            if not any(error in (p.get('errors') or ()) for p in report['packs'].values()):
                print('[FAIL] %s' % error)
        for item in report['checks']:
            tag = 'OK' if item.get('ok') else 'FAIL'
            print('[%s] check:%s (%sms)' % (tag, item['id'], item.get('duration_ms', 0)))
            if not item.get('ok'):
                for line in (item.get('errors') or ())[:20]:
                    print('     %s' % line)
        summary = report['summary']
        print('ssot_lint: %s | packs=%d checks=%d violations=%d check_errors=%d duration=%dms' % (
            'OK' if report['ok'] else 'FAIL', summary['packs'], summary['checks'],
            summary['violations'], summary['check_errors'], report['duration_ms']))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())

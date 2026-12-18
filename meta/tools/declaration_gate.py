# -*- coding: utf-8 -*-
"""[DP-01B 2026-11-22] 声明闸门：全量 YAML 键校验（后续追加 consumer 覆盖）。

用法::

    python -m meta.tools.declaration_gate
    python -m meta.tools.declaration_gate --schema-dir meta/schemas --json

退出码：0 通过；1 存在 ERROR。pre-commit 与启动自检共用本入口。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# [TEST-EFF 2026-12-11] C 实现 libyaml：本闸门每次全量解析 meta/schemas/*.yaml。
from meta.core import yaml_compat as yaml

from meta.core.declaration_consumers import PLANNED, unconsumed_keys
from meta.core.declaration_schema import ERROR, validate_declaration
from meta.core.yaml_loader import get_yaml_schema_dir


def collect_consumer_errors() -> List[str]:
    """[DP-01C] 白名单键必须有消费者；`PLANNED` 显式挂账的除外。"""
    return ['{0} | {1}'.format(path, reason)
            for path, reason in sorted(unconsumed_keys().items())
            if path not in PLANNED]


#: [P1-4 2026-11-22] 疑似密钥键名（不含 *_ref / ref 后缀）
_SECRET_KEY_RE = re.compile(
    r'(?i)^(?:.*[_-])?(api[_-]?key|secret|password|passwd|token|credential)s?$')
#: 合法写法：引用而非明文
_REF_PREFIXES = ('${', 'env:', 'vault:', 'kms:')
_MIN_SECRET_LEN = 16


def _is_secret_key(key: str) -> bool:
    name = str(key)
    if name.lower().endswith(('_ref', 'ref')):
        return False
    return bool(_SECRET_KEY_RE.match(name))


def scan_plaintext_secrets(data: Any, source: str = '') -> List[Tuple[str, str, str]]:
    """扫描 YAML 中的明文密钥（P1-4）。

    判据：键名像密钥 且 值为长度 >= 16 的字符串 且 不是引用写法。
    只报 ERROR，不做任何自动改写。
    """
    issues: List[Tuple[str, str, str]] = []

    def walk(node: Any, trail: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                path = '{0}.{1}'.format(trail, key) if trail else str(key)
                if _is_secret_key(key) and isinstance(value, str):
                    text = value.strip()
                    if (len(text) >= _MIN_SECRET_LEN
                            and not text.startswith(_REF_PREFIXES)
                            and not text.startswith('*')):
                        issues.append((
                            source, path,
                            '疑似明文密钥（长度 {0}）：密钥必须用 *_ref 引用（env:/vault:）'.format(len(text))))
                walk(value, path)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, '{0}[{1}]'.format(trail, index))

    walk(data, '')
    return issues


def _declared_field_ids(data: Dict[str, Any]) -> set:
    """对象 YAML 中已声明的字段 id 集合（忽略非字典项）。"""
    return {
        item.get('id')
        for item in (data.get('fields') or [])
        if isinstance(item, dict) and item.get('id')
    }


def scan_approval_block(data: Dict[str, Any], source: str = '',
                        known_object_ids: Optional[set] = None
                        ) -> List[Tuple[str, str, str]]:
    """[DP-09 2026-11-22] 审批声明引用校验（只查 YAML 内可判定的事实）。

    校验项：
    - `table` 必须是非空字符串；
    - `amount_fields` / `title_field` / `id_key` 必须引用本对象已声明字段；
    - `decision_actions` 若声明，必须成对包含 approve / reject；
    - `context_object.object_type` 必须是已声明的对象。
    """
    issues: List[Tuple[str, str, str]] = []
    approval = data.get('approval')
    if approval is None:
        return issues
    if not isinstance(approval, dict):
        issues.append((source, 'approval', 'approval 必须是映射'))
        return issues

    table = approval.get('table')
    if not isinstance(table, str) or not table.strip():
        issues.append((source, 'approval.table', 'approval.table 必须是非空字符串'))

    field_ids = _declared_field_ids(data)
    amount_fields = approval.get('amount_fields')
    if amount_fields is not None:
        if not isinstance(amount_fields, list) or not all(
                isinstance(name, str) for name in amount_fields):
            issues.append((
                source, 'approval.amount_fields', 'amount_fields 必须是字符串列表'))
        elif amount_fields and not (set(amount_fields) & field_ids):
            # 允许回退候选（部分对象没有某金额字段），但不能全部不存在
            issues.append((
                source, 'approval.amount_fields',
                '未匹配任何已声明字段: %s' % ', '.join(amount_fields)))

    # id_key 是目标表列名（可能不同于对象字段 id），只要求是非空字符串
    id_key = approval.get('id_key')
    if id_key is not None and (not isinstance(id_key, str) or not id_key.strip()):
        issues.append((source, 'approval.id_key', 'id_key 必须是非空字符串'))

    title_field = approval.get('title_field')
    if title_field and title_field not in field_ids:
        issues.append((
            source, 'approval.title_field',
            '引用了未声明字段: %s' % title_field))

    decision = approval.get('decision_actions')
    if decision is not None:
        if not isinstance(decision, dict):
            issues.append((
                source, 'approval.decision_actions', 'decision_actions 必须是映射'))
        else:
            missing = [k for k in ('approve', 'reject') if not decision.get(k)]
            if missing:
                issues.append((
                    source, 'approval.decision_actions',
                    'approve / reject 必须成对声明，缺少: %s' % ', '.join(missing)))

    context = approval.get('context_object')
    if isinstance(context, dict):
        ctx_type = context.get('object_type')
        if ctx_type and known_object_ids is not None and ctx_type not in known_object_ids:
            issues.append((
                source, 'approval.context_object.object_type',
                '引用了未声明的对象: %s' % ctx_type))
    return issues


_ERROR_CACHE: Dict[Tuple[str, int, int], List[Tuple[str, str, str]]] = {}


def _schema_stamp(directory: Path) -> Optional[Tuple[str, int, int]]:
    """(目录, 文件数, 最新 mtime_ns)：文件增删改即失效，避免复用旧校验结果。"""
    try:
        files = list(directory.glob('*.yaml'))
        mtimes = [p.stat().st_mtime_ns for p in files]
        snapshot = directory / '.rule_ids_snapshot.json'
        if snapshot.exists():
            mtimes.append(snapshot.stat().st_mtime_ns)
        return (str(directory.resolve()), len(files),
                max(mtimes, default=0))
    except OSError:
        return None


def collect_errors(schema_dir: Optional[str] = None) -> List[Tuple[str, str, str]]:
    """遍历 schema 目录，返回 [(文件名, 键路径, 说明), ...]。"""
    directory = Path(schema_dir) if schema_dir else Path(get_yaml_schema_dir())
    stamp = _schema_stamp(directory)
    if stamp is not None:
        cached = _ERROR_CACHE.get(stamp)
        if cached is not None:
            return list(cached)
    errors: List[Tuple[str, str, str]] = []
    docs: List[Tuple[Path, Dict[str, Any]]] = []
    for path in sorted(directory.glob('*.yaml')):
        try:
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception as exc:  # noqa: BLE001 - 解析失败也属于闸门失败
            errors.append((path.name, '<yaml>', '解析失败: %s' % exc))
            continue
        docs.append((path, data))
    # 两遍扫描：先收集对象 id，供审批 context_object 引用校验使用
    known_object_ids = {
        data.get('id') for _, data in docs
        if isinstance(data, dict) and data.get('id')
    }
    for path, data in docs:
        for item in validate_declaration(data, source=path.name):
            if item.level == ERROR:
                errors.append((path.name, item.path, item.message))
        errors.extend(scan_plaintext_secrets(data, source=path.name))
        errors.extend(scan_approval_block(data, path.name, known_object_ids))
    # [B17 2026-12-16] 规则 ID 单源校验（格式/唯一性/别名/悬空 action_ref/快照）
    from meta.core.rule_ids import SCHEMA_DIR as RULE_ID_SCHEMA_DIR
    from meta.core.rule_ids import lint_rule_ids as _lint_rule_ids
    try:
        check_snapshot = directory.resolve() == RULE_ID_SCHEMA_DIR
    except OSError:
        check_snapshot = False
    rule_violations, _ = _lint_rule_ids(
        [(path.name, data) for path, data in docs],
        check_snapshot=check_snapshot,
    )
    errors.extend(rule_violations)
    # [OD-P0 2026-12-18] 组织域策略/枚举/schema 引用门禁（仅默认 schema 目录）
    try:
        if directory.resolve() == (Path(__file__).resolve().parents[1] / 'schemas').resolve():
            from meta.tools.org_domain import run_check as _org_domain_check
            for problem in _org_domain_check():
                errors.append(('org_domain', '<org_domain>', problem))
    except Exception as exc:  # noqa: BLE001 - 门禁自身异常按错误上报
        errors.append(('org_domain', '<org_domain>', '检查异常: %s' % exc))
    if stamp is not None:
        _ERROR_CACHE[stamp] = list(errors)
    return errors


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='声明闸门：全量 YAML 键校验')
    parser.add_argument('--schema-dir', default=None, help='默认取 get_yaml_schema_dir()')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出结果')
    args = parser.parse_args(argv)

    errors = collect_errors(args.schema_dir)
    consumer_errors = collect_consumer_errors()
    if args.json:
        print(json.dumps(
            {'yaml': [{'file': name, 'path': path, 'message': message}
                      for name, path, message in errors],
             'consumers': consumer_errors},
            ensure_ascii=False, indent=2))
    else:
        for name, path, message in errors:
            print('ERROR {0} {1} | {2}'.format(name, path, message))
        for item in consumer_errors:
            print('ERROR consumer {0}'.format(item))
        print('YAML 声明错误: {0}；未登记消费者的键: {1}'.format(
            len(errors), len(consumer_errors)))
    return 1 if (errors or consumer_errors) else 0


if __name__ == '__main__':
    sys.exit(main())

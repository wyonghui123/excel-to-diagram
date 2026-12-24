# -*- coding: utf-8 -*-
"""从 meta/schemas/*.yaml 生成租户表清单（分类单一真源驱动）。

规则（全部读 meta/config/tenancy_policy.yaml，不在本文件维护枚举/缺省/reason 副本）：
- 显式 ``tenancy`` 状态 → 按状态归桶；
- 未声明 ``tenancy`` → policy.default_for_missing；
- ``require_reason`` 中的状态必须同时写 ``tenancy_reason``；
- 视图（非豁免状态）必须能按 policy.view_rules 的租户列过滤。

产物：meta/core/tenant_tables_generated.py（提交到仓库，导入零解析成本）。

不变量（--check / 生成时均校验）：
- 各状态集合互斥且覆盖全部 schema 表；
- 同一 table_name 在多份 schema 中出现时分类必须一致（禁止交叉归类）；
- ``LEGACY_TENANT_TABLES`` 每项必须有 schema 或显式遗留理由
  （meta/config/tenancy_exceptions.yaml，由 tenancy 通用异常校验器校验元数据/过期/stale）。

用法：
    python tools/gen_tenant_tables.py            # 重新生成
    python tools/gen_tenant_tables.py --check     # 只校验，漂移则 exit 1
    python tools/gen_tenant_tables.py --check --tracked-only
        # 只扫描 git 索引内的 schema（pre-commit 用；未跟踪草稿不参与）
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import yaml_compat as yaml  # noqa: E402
from meta.core import tenancy as tenancy_core  # noqa: E402

SCHEMA_DIR = ROOT / 'meta' / 'schemas'
TARGET = ROOT / 'meta' / 'core' / 'tenant_tables_generated.py'
TENANCY_SOURCE = ROOT / 'meta' / 'core' / 'tenancy.py'

HEADER = '''# -*- coding: utf-8 -*-
"""租户表清单（自动生成，请勿手改）。

来源：meta/schemas/*.yaml，生成器：tools/gen_tenant_tables.py
分类规则真源：meta/config/tenancy_policy.yaml；例外：meta/config/tenancy_exceptions.yaml。
分类单一真源：tenancy.py 直接消费本文件的 SCHEMA_* 集合，不再维护手写平台表集合。
"""

'''


def _load_policy():
    return tenancy_core.load_tenancy_policy(ROOT)


def _load_legacy_exceptions():
    return tenancy_core.load_legacy_exceptions(ROOT)


def _tracked_schema_paths():
    """返回 git 索引内的 meta/schemas/*.yaml（未跟踪草稿不参与）。"""
    import subprocess

    proc = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '-z', '--', 'meta/schemas/*.yaml'],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit('[gen_tenant_tables] --tracked-only 需要 git 仓库上下文：%s'
                         % ((proc.stderr or '').strip() or 'git ls-files 失败'))
    return [ROOT / name for name in proc.stdout.split('\0') if name]


def _legacy_tenant_tables():
    """AST 读取 tenancy.py 中的 LEGACY_TENANT_TABLES（不触发模块导入）。"""
    tree = ast.parse(TENANCY_SOURCE.read_text(encoding='utf-8'))
    for node in tree.body:
        target = None
        value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            target = node.target
            value = node.value
        if isinstance(target, ast.Name) and target.id == 'LEGACY_TENANT_TABLES' and value is not None:
            call = value
            if isinstance(call, ast.Call):
                items = call.args[0] if call.args else ast.Set(elts=[])
            else:
                items = call
            result = set()
            for elt in getattr(items, 'elts', []):
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    result.add(elt.value)
            return result
    return set()


def collect(tracked_only: bool = False):
    policy = _load_policy()
    states = list(policy['states'])
    default_state = str(policy['default_for_missing'])
    require_reason = set(policy.get('require_reason') or [])
    view_rules = policy.get('view_rules') or {}
    view_col = str(view_rules.get('tenant_filter_column') or 'tenant_id')
    view_exempt = set(view_rules.get('tenant_filter_exempt_states') or [])
    gap_field = str(view_rules.get('gap_reason_field') or 'tenancy_gap_reason')

    buckets = {state: set() for state in states}
    skipped, violations, gaps = [], [], []
    table_kind = {}
    all_schema_tables = set()
    paths = _tracked_schema_paths() if tracked_only else sorted(SCHEMA_DIR.glob('*.yaml'))
    for path in paths:
        if path.name.startswith('_'):
            skipped.append('%s(_template)' % path.name)
            continue
        try:
            doc = yaml.safe_load(path.read_text(encoding='utf-8'))
        except Exception as e:  # noqa: BLE001 - 单个文件损坏不应中断生成
            skipped.append('%s(%s)' % (path.name, e))
            continue
        if not isinstance(doc, dict):
            skipped.append('%s(non-dict)' % path.name)
            continue
        table = doc.get('table_name')
        if not table:
            skipped.append('%s(no table_name)' % path.name)
            continue
        all_schema_tables.add(table)
        tenancy = str(doc.get('tenancy') or '').strip().lower()
        if tenancy and tenancy not in states:
            violations.append('%s(%s: invalid tenancy %r)' % (path.name, table, tenancy))
            continue
        state = tenancy or default_state
        # 视图必须能按租户列过滤，否则反向默认会因「缺列」静默跳过；
        # 平台级聚合视图用 policy.view_rules 的豁免状态 + tenancy_reason 显式豁免。
        if str(doc.get('object_type') or '').strip().lower() == 'view' and state not in view_exempt:
            if view_col not in str(doc.get('view_definition') or ''):
                gap = doc.get(gap_field)
                if gap:
                    gaps.append('%s: %s' % (table, gap))
                else:
                    violations.append('%s(%s)' % (path.name, table))
        previous = table_kind.get(table)
        if previous is not None and previous != state:
            violations.append(
                '%s(%s: conflicting tenancy %s vs %s)' % (path.name, table, previous, state)
            )
            continue
        table_kind[table] = state
        if state in require_reason and not str(doc.get('tenancy_reason') or '').strip():
            violations.append('%s(%s: missing tenancy_reason for %s)' % (
                path.name, table, state))
            continue
        buckets[state].add(table)

    # 不变量：各状态集合互斥
    for i, state_a in enumerate(states):
        for state_b in states[i + 1:]:
            overlap = buckets[state_a] & buckets[state_b]
            if overlap:
                violations.append('overlap %s/%s: %s' % (
                    state_a, state_b, sorted(overlap)))
    # 不变量：Every schema table 归类唯一
    classified = set().union(*buckets.values()) if buckets else set()
    unclassified = all_schema_tables - classified
    if unclassified:
        violations.append('unclassified schema tables: %s' % sorted(unclassified))
    # 不变量：legacy 表必须有 schema 或显式遗留理由（注册表元数据/过期/stale 校验）
    if not tracked_only:
        legacy = _legacy_tenant_tables()
        missing = legacy - all_schema_tables
        exceptions, exception_issues = _load_legacy_exceptions()
        violations.extend(exception_issues)
        unforeseen = missing - set(exceptions)
        if unforeseen:
            violations.append(
                'LEGACY_TENANT_TABLES without schema or explicit reason: %s' % sorted(unforeseen))
        stale = set(exceptions) - legacy
        if stale:
            violations.append(
                'stale legacy_without_schema exceptions (no longer in LEGACY_TENANT_TABLES): %s'
                % sorted(stale))
    if violations:
        raise SystemExit(
            'gen_tenant_tables invariant violation: ' + '; '.join(violations)
        )
    return buckets, skipped, gaps


def render(buckets):
    policy = _load_policy()
    set_names = policy['registry']['sets']
    blocks = []
    for state in policy['states']:
        name = set_names[state]
        lines = ['%s = frozenset({  # tenancy: %s' % (name, state)]
        lines.extend('    %r,' % v for v in sorted(buckets.get(state) or ()))
        lines.append('})')
        blocks.append('\n'.join(lines))
    return HEADER + '\n\n'.join(blocks) + '\n'


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--tracked-only', action='store_true',
                        help='只扫描 git 索引内的 schema（未跟踪草稿不参与）')
    args = parser.parse_args()

    buckets, skipped, gaps = collect(tracked_only=args.tracked_only)
    content = render(buckets)
    for gap in gaps:
        print('[gen_tenant_tables] GAP(known debt): %s' % gap)
    counts = ' '.join('%s=%d' % (state, len(buckets.get(state) or ()))
                      for state in _load_policy()['states'])

    if args.check:
        current = TARGET.read_text(encoding='utf-8') if TARGET.exists() else ''
        if current != content:
            print('[gen_tenant_tables] DRIFT: %s 需要重新生成' % TARGET.name)
            return 1
        print('[gen_tenant_tables] OK ' + counts)
        return 0

    TARGET.write_text(content, encoding='utf-8', newline='\n')
    print('[gen_tenant_tables] wrote %s %s skipped=%d'
          % (TARGET.name, counts, len(skipped)))
    for item in skipped[:10]:
        print('  skipped: %s' % item)
    return 0


if __name__ == '__main__':
    sys.exit(main())

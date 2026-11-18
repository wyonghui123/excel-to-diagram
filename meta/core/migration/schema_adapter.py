# -*- coding: utf-8 -*-
"""Schema 轨适配器（spec FR-003）。

四阶段严格映射既有能力:
  · plan     → `sync_schema.build_expected_schema` + `load_db_schema`
               + `compare_schema`（**只读**）；
  · apply    → `MigrationRunner.run_pending_migrations()`；
  · verify   → 同一比对（漂移为 0 才成功）；
  · rollback → `MigrationRunner.rollback_migration()`，**只允许最近一版**。

本适配器不执行任何 DDL、不新建迁移表；`schema_migrations` 仍是结构已应用
版本的唯一事实（spec §9.3.3）。
"""

import logging

from . import errors
from .errors import MigrationError
from .protocol import MigrationPlan, MigrationStep, StepResult, VerificationReport

logger = logging.getLogger(__name__)

_STEP_ACTIONS = (
    ('missing_tables', 'create_table'),
    ('missing_columns', 'add_column'),
    ('type_mismatches', 'alter_type'),
    ('check_missing', 'add_check'),
)


def _table_of(item) -> str:
    text = str(item)
    for sep in (':', '.'):
        if sep in text:
            text = text.split(sep, 1)[0]
    return text.strip()


class SchemaAdapter:
    """结构迁移适配器。"""

    kind = 'schema'

    def __init__(self, data_source, schema_provider=None):
        self.data_source = data_source
        #: 测试注入点：返回 expected schema 的可调用对象。
        self._schema_provider = schema_provider

    # ── 计划 ──────────────────────────────────────────────────────────────
    def _expected_schema(self) -> dict:
        if self._schema_provider is not None:
            return self._schema_provider()
        from meta.tools.sync_schema import (build_expected_schema,
                                            get_all_meta_objects)

        return build_expected_schema(get_all_meta_objects())

    def _drift(self) -> dict:
        from meta.tools.sync_schema import compare_schema, load_db_schema

        expected = self._expected_schema()
        actual = load_db_schema(self.data_source)
        report = compare_schema(expected, actual)
        report['_expected_tables'] = sorted(expected)
        return report

    def plan(self, ctx, params) -> MigrationPlan:
        report = self._drift()
        target = str((params or {}).get('target') or 'schema')
        steps = []
        for key, action in _STEP_ACTIONS:
            for item in report.get(key, []):
                steps.append(MigrationStep(
                    object=_table_of(item),
                    action=action,
                    reason='%s: %s' % (key, item),
                    params={'detail': str(item)},
                ))
        return MigrationPlan(kind=self.kind, target=target, steps=steps)

    # ── 预演（不支持） ────────────────────────────────────────────────────
    def simulate(self, ctx, plan) -> VerificationReport:
        raise MigrationError(errors.MODE_NOT_ALLOWED,
                             'schema 轨不支持 simulate（只读预览请用 plan）')

    # ── 执行 ──────────────────────────────────────────────────────────────
    def _runner(self):
        from meta.core.migration_runner import MigrationRunner

        return MigrationRunner(self.data_source)

    def apply(self, ctx, plan) -> list:
        if ctx.should_cancel:
            raise MigrationError(errors.APPLY_FAILED, '已取消，未执行任何迁移')
        runner = self._runner()
        before = set(runner.get_executed_migrations())
        count = runner.run_pending_migrations()
        after = runner.get_executed_migrations()
        new_items = [name for name in after if name not in before]
        if not new_items:
            return [StepResult(step='schema', ok=True, affected=int(count or 0),
                               message='无待执行迁移（幂等）')]
        return [StepResult(step=name, ok=True, affected=1)
                for name in new_items]

    # ── 对账 ──────────────────────────────────────────────────────────────
    def verify(self, ctx, plan) -> VerificationReport:
        report = self._drift()
        expected_tables = report.pop('_expected_tables', [])
        mismatches = []
        per_table = {}
        for key, _action in _STEP_ACTIONS:
            for item in report.get(key, []):
                table = _table_of(item)
                mismatches.append({'type': key, 'detail': str(item)})
                per_table.setdefault(table, 0)
                per_table[table] += 1

        by_object = []
        for table in expected_tables:
            failed = per_table.get(table, 0)
            by_object.append({
                'object': table,
                'total': 1,
                'ok': 0 if failed else 1,
                'failed': 1 if failed else 0,
                'skipped': 0,
            })
        for table in sorted(set(per_table) - set(expected_tables)):
            by_object.append({'object': table, 'total': 1, 'ok': 0,
                              'failed': 1, 'skipped': 0})

        return VerificationReport(ok=not mismatches,
                                  checked=len(expected_tables),
                                  by_object=by_object,
                                  mismatches=mismatches,
                                  partial=False)

    # ── 回滚 ──────────────────────────────────────────────────────────────
    def rollback(self, ctx, plan) -> list:
        runner = self._runner()
        executed = runner.get_executed_migrations()
        if not executed:
            raise MigrationError(errors.ROLLBACK_UNAVAILABLE,
                                 '没有可回滚的迁移版本')
        last = executed[-1]
        if not runner.rollback_migration(last):
            raise MigrationError(errors.ROLLBACK_UNAVAILABLE,
                                 '回滚失败：%s（需人工处理）' % last)
        return [StepResult(step=last, ok=True, affected=1)]

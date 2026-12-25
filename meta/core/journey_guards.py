# -*- coding: utf-8 -*-
"""旅程/旅程任务状态迁移守卫（PTOM J0，2026-12-25）。

口径:
  · 守卫名在 journey.yaml / journey_task.yaml 的 ``transitions[].guards`` 声明，
    由 journey_service 经 ``guard_registry.resolve`` 执行（单一实现，不重复写判定）。
  · ``blocking_tasks_clear`` = SS17 离场阻断唯一真源（复用 journey_service.open_blocking_tasks）。
  · ``journey_active`` = 父旅程非终态（completed/cancelled）才允许继续处理清单项。
"""
from meta.core.guard_registry import GuardContext, GuardResult, register


@register('blocking_tasks_clear')
def blocking_tasks_clear(ctx: GuardContext) -> GuardResult:
    """完成旅程前置：不存在未完成的阻断清单项（SS17）。"""
    journey_id = ctx.row_id
    if journey_id in (None, '') and ctx.old_data:
        journey_id = ctx.old_data.get('id')
    if journey_id in (None, '') or ctx.data_source is None:
        return GuardResult.fail('缺少旅程上下文', field_name='journey_task')
    from meta.services.journey_service import open_blocking_tasks

    blockers = open_blocking_tasks(ctx.data_source, int(journey_id))
    if blockers:
        return GuardResult.fail(
            '存在未完成的阻断任务: %s' % ','.join(
                str(b.get('task_code')) for b in blockers),
            field_name='journey_task', rule='blocking_tasks_open')
    return GuardResult.pass_()


@register('journey_active')
def journey_active(ctx: GuardContext) -> GuardResult:
    """完成清单项前置：父旅程未结束（非 completed/cancelled）。"""
    if ctx.data_source is None:
        return GuardResult.fail('缺少旅程上下文', field_name='journey_id')
    from meta.services.journey_service import _load_journey, _load_task

    journey_id = (ctx.params or {}).get('journey_id')
    if journey_id in (None, '') and ctx.old_data:
        journey_id = ctx.old_data.get('journey_id')
    if journey_id in (None, '') and ctx.row_id not in (None, ''):
        task = _load_task(ctx.data_source, int(ctx.row_id))
        if task is None:
            return GuardResult.fail(
                '旅程任务不存在: %s' % ctx.row_id, field_name='journey_id',
                rule='task_not_found')
        journey_id = task.get('journey_id')
    if journey_id in (None, ''):
        return GuardResult.fail('缺少旅程上下文', field_name='journey_id')
    journey = _load_journey(ctx.data_source, int(journey_id))
    if journey is None:
        return GuardResult.fail(
            '旅程不存在: %s' % journey_id, field_name='journey_id',
            rule='journey_not_found')
    status = journey.get('status')
    if status in ('completed', 'cancelled'):
        return GuardResult.fail(
            '旅程已结束（%s），不能继续处理清单项' % status,
            field_name='journey_id', rule='journey_closed')
    return GuardResult.pass_()

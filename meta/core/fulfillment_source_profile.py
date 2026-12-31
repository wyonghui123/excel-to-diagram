# -*- coding: utf-8 -*-
"""履约来源配置解析（spec-oms-generic-fulfillment-execution §3.3 / §13.14 M1-M3）

职责:
  · 唯一的来源配置解析入口：显式 profile_key > (source_object_type, execution_channel)。
  · 未命中 / 被禁用 / 通道不允许 / 多命中 一律抛 FulfillmentProfileError（fail-closed），
    不允许回落到默认分支。
  · self_check 供启动自检与 CLI 使用：检查种子完整性、枚举合法性、通道重叠。

约束:
  · 服务层不得自行拼 `if source_object_type == ...` 判断（§13.14 M6 扫描项）。
  · 本模块只读配置表，不写任何业务事实。
"""
import argparse
import json
import logging
import sqlite3
from pathlib import Path

from meta.core.document_object_refs import RECEIPT, SALES_ORDER
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

TABLE = 'fulfillment_source_profiles'

CHANNELS = ('ship', 'pickup', RECEIPT, 'acceptance', 'onsite', 'remote')
DIRECTIONS = ('outbound', 'inbound')
COMPLETION_BASES = ('fulfilled_qty', 'delivered_qty', 'accepted_qty')
ACCEPTANCE_SOURCES = ('none', 'customer_signoff', RECEIPT, 'milestone')
SETTLEMENT_MODES = ('per_visit', 'work_hours', 'milestone', 'amount')
SOURCE_OBJECT_TYPES = (SALES_ORDER, 'transfer_order', 'sales_return', 'service_order')
SOURCE_LINE_OBJECT_TYPES = (
    'sales_order_line', 'transfer_order_line', 'sales_return_line', 'service_order_line')

#: legacy 销售订单行来源类型（取值自行级来源枚举，不另写字面量）
SALES_LINE_SOURCE_TYPE = SOURCE_LINE_OBJECT_TYPES[0]

#: 兼容映射：旧单没有 execution_channel 列，按 fulfillment_type 还原通道
CHANNEL_BY_FULFILLMENT_TYPE = {
    'delivery': 'ship',
    'pickup': 'pickup',
    'onsite': 'onsite',
    'remote': 'remote',
}

# 错误码（对外可诊断，前端/日志据此提示）
ERR_MISSING = 'SOURCE_PROFILE_MISSING'
ERR_DISABLED = 'SOURCE_PROFILE_DISABLED'
ERR_CHANNEL = 'SOURCE_PROFILE_CHANNEL_NOT_ALLOWED'
ERR_AMBIGUOUS = 'SOURCE_PROFILE_AMBIGUOUS'
ERR_INVALID = 'SOURCE_PROFILE_INVALID'
ERR_TABLE = 'SOURCE_PROFILE_TABLE_MISSING'


class FulfillmentProfileError(RuntimeError):
    """来源配置解析失败；code 为稳定错误码，detail 用于诊断。"""

    def __init__(self, message, code=ERR_INVALID, **detail):
        super(FulfillmentProfileError, self).__init__(message)
        self.code = code
        self.detail = detail

    def to_dict(self):
        payload = {'code': self.code, 'message': str(self)}
        payload.update(self.detail)
        return payload


def is_sales_line_source(source_type):
    """判定行来源是否为 legacy 销售订单行（行级来源差异判定唯一入口）。

    服务层不得自写 `source_type == 'sales_order_line'` 分支（§13.14 M6-①），
    行级来源差异统一经本函数判定。
    """
    return source_type == SALES_LINE_SOURCE_TYPE


def _fetch(data_source, sql, params=()):
    """兼容 DataSource（.query）与裸 sqlite3 连接（.execute）。"""
    if hasattr(data_source, 'query'):
        return list(data_source.query(sql, params) or [])
    cursor = data_source.execute(sql, params)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _parse_channels(raw):
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    text = str(raw).strip()
    if not text:
        return []
    if text.startswith('['):
        try:
            value = json.loads(text)
        except ValueError:
            return []
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in text.split(',') if item.strip()]


def _normalize(row):
    profile = dict(row)
    profile['allowed_channels'] = _parse_channels(row.get('allowed_channels'))
    profile['enabled'] = bool(row.get('enabled'))
    return profile


def _require_table(data_source):
    # 先做表存在性探测：避免表缺失时严格租户守卫先抛「无 tenant_id 列」，
    # 使 self_check 无法按 ERR_TABLE fail-closed 返回。
    try:
        _fetch(data_source, 'SELECT 1 FROM %s LIMIT 1' % TABLE, ())
    except Exception as exc:  # noqa: BLE001
        raise FulfillmentProfileError(
            '来源配置表不可用：%s（请先执行 schema 同步与 v487 种子）' % exc,
            code=ERR_TABLE, table=TABLE)
    clause, params = tenant_condition(TABLE, data_source)
    if clause:
        sql = 'SELECT 1 FROM %s WHERE %s LIMIT 1' % (TABLE, clause)
        try:
            _fetch(data_source, sql, params)
        except Exception as exc:  # noqa: BLE001
            raise FulfillmentProfileError(
                '来源配置表不可用：%s（请先执行 schema 同步与 v487 种子）' % exc,
                code=ERR_TABLE, table=TABLE)


def load_profiles(data_source, enabled_only=True):
    """读取全部来源配置（解析后，allowed_channels 为列表）。"""
    _require_table(data_source)
    clause, params = tenant_condition(TABLE, data_source)
    conditions = []
    if enabled_only:
        conditions.append('enabled = 1')
    if clause:
        conditions.append(clause)
    sql = 'SELECT * FROM %s' % TABLE
    if conditions:
        sql += ' WHERE ' + ' AND '.join(conditions)
    sql += ' ORDER BY id'
    return [_normalize(row) for row in _fetch(data_source, sql, params)]


def _check_row(row):
    """单行合法性检查，返回问题列表（空列表 = 合法）。"""
    issues = []
    key = row.get('profile_key') or '<empty>'
    if not row.get('profile_key'):
        issues.append('%s: profile_key 为空' % key)
    if row.get('source_object_type') not in SOURCE_OBJECT_TYPES:
        issues.append('%s: source_object_type 非法（%s）'
                      % (key, row.get('source_object_type')))
    if row.get('source_line_object_type') not in SOURCE_LINE_OBJECT_TYPES:
        issues.append('%s: source_line_object_type 非法（%s）'
                      % (key, row.get('source_line_object_type')))
    channels = row.get('allowed_channels')
    channels = _parse_channels(channels) if not isinstance(channels, list) else channels
    if not channels:
        issues.append('%s: allowed_channels 为空或无法解析' % key)
    for channel in channels:
        if channel not in CHANNELS:
            issues.append('%s: 通道非法（%s）' % (key, channel))
    direction = row.get('default_direction')
    if direction not in DIRECTIONS:
        issues.append('%s: default_direction 非法（%s）' % (key, direction))
    if direction == 'inbound':
        for channel in channels:
            if channel in ('ship', 'pickup'):
                issues.append('%s: inbound 不允许通道 %s' % (key, channel))
    if row.get('completion_basis') not in COMPLETION_BASES:
        issues.append('%s: completion_basis 非法（%s）'
                      % (key, row.get('completion_basis')))
    if row.get('acceptance_source') not in ACCEPTANCE_SOURCES:
        issues.append('%s: acceptance_source 非法（%s）'
                      % (key, row.get('acceptance_source')))
    mode = row.get('service_settlement_mode')
    if mode is not None and mode != '' and mode not in SETTLEMENT_MODES:
        issues.append('%s: service_settlement_mode 非法（%s）' % (key, mode))
    for field in ('open_qty_action', 'validate_action', 'writeback_action'):
        ref = row.get(field)
        if ref and not _action_ref_looks_valid(ref):
            issues.append('%s: %s 格式非法（%s）' % (key, field, ref))
    return issues


def _action_ref_looks_valid(ref):
    text = str(ref).strip()
    if not text or len(text) > 120:
        return False
    if ':' not in text and '.' not in text:
        return False
    return all(ch.isalnum() or ch in '_:.->' for ch in text)


def resolve_profile(data_source, source_object_type, execution_channel,
                    profile_key=None):
    """解析来源配置；失败一律抛 FulfillmentProfileError（fail-closed）。"""
    if not source_object_type:
        raise FulfillmentProfileError('缺少 source_object_type', code=ERR_MISSING,
                                      profile_key=profile_key)
    if execution_channel not in CHANNELS:
        raise FulfillmentProfileError(
            'execution_channel 非法：%s' % execution_channel, code=ERR_INVALID,
            execution_channel=execution_channel)

    _require_table(data_source)
    clause, tenant_params = tenant_condition(TABLE, data_source)

    if profile_key:
        sql = 'SELECT * FROM %s WHERE profile_key = ?' % TABLE
        params = [profile_key]
        if clause:
            sql += ' AND ' + clause
            params += tenant_params
        rows = _fetch(data_source, sql, params)
        if not rows:
            raise FulfillmentProfileError(
                '来源配置不存在：%s' % profile_key, code=ERR_MISSING,
                profile_key=profile_key)
        row = rows[0]
        if not bool(row.get('enabled')):
            raise FulfillmentProfileError(
                '来源配置已禁用：%s' % profile_key, code=ERR_DISABLED,
                profile_key=profile_key)
    else:
        sql = (
            'SELECT * FROM %s WHERE enabled = 1 AND source_object_type = ?' % TABLE
        )
        params = [source_object_type]
        if clause:
            sql += ' AND ' + clause
            params += tenant_params
        rows = _fetch(data_source, sql, params)
        matched = [row for row in rows
                   if execution_channel in _parse_channels(row.get('allowed_channels'))]
        if not matched:
            raise FulfillmentProfileError(
                '未配置来源组合：%s / %s' % (source_object_type, execution_channel),
                code=ERR_MISSING, source_object_type=source_object_type,
                execution_channel=execution_channel)
        if len(matched) > 1:
            raise FulfillmentProfileError(
                '来源配置多命中：%s / %s -> %s'
                % (source_object_type, execution_channel,
                   ','.join(sorted(str(row.get('profile_key')) for row in matched))),
                code=ERR_AMBIGUOUS, source_object_type=source_object_type,
                execution_channel=execution_channel)
        row = matched[0]

    profile = _normalize(row)
    if profile.get('source_object_type') != source_object_type:
        raise FulfillmentProfileError(
            '配置与来源类型不匹配：%s != %s'
            % (profile.get('source_object_type'), source_object_type),
            code=ERR_INVALID, profile_key=profile.get('profile_key'))
    if execution_channel not in profile['allowed_channels']:
        raise FulfillmentProfileError(
            '通道未被配置允许：%s 不含 %s'
            % (','.join(profile['allowed_channels']), execution_channel),
            code=ERR_CHANNEL, profile_key=profile.get('profile_key'),
            execution_channel=execution_channel)
    if profile.get('completion_basis') not in COMPLETION_BASES:
        raise FulfillmentProfileError(
            '完成口径非法：%s' % profile.get('completion_basis'),
            code=ERR_INVALID, profile_key=profile.get('profile_key'))
    return profile


def self_check(data_source):
    """启动自检：返回 {'ok': bool, 'issues': [...], 'count': n}（不抛异常）。"""
    issues = []
    try:
        rows = load_profiles(data_source, enabled_only=False)
    except FulfillmentProfileError as exc:
        return {'ok': False, 'count': 0, 'issues': ['%s: %s' % (exc.code, exc)]}

    enabled = [row for row in rows if row.get('enabled')]
    if not enabled:
        issues.append('没有启用的来源配置（种子缺失？）')

    seen_keys = set()
    for row in rows:
        key = row.get('profile_key')
        if key in seen_keys:
            issues.append('%s: profile_key 重复' % key)
        seen_keys.add(key)
        issues.extend(_check_row(row))

    # 同 (类型, 通道) 多命中即歧义
    buckets = {}
    for row in enabled:
        for channel in _parse_channels(row.get('allowed_channels')):
            buckets.setdefault((row.get('source_object_type'), channel), []).append(
                row.get('profile_key'))
    for (object_type, channel), keys in buckets.items():
        if len(keys) > 1:
            issues.append('%s/%s: 多命中 %s' % (object_type, channel, ','.join(map(str, keys))))
    return {'ok': not issues, 'count': len(rows), 'issues': issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description='履约来源配置自检')
    parser.add_argument('--db', default=str(Path('data') / 'app.db'),
                        help='SQLite 数据库路径（默认 data/app.db）')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        print('[fulfillment_source_profile] DB 不存在: %s' % db_path)
        return 2
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        report = self_check(conn)
    finally:
        conn.close()

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print('[fulfillment_source_profile] %s: %d 条配置' %
              ('OK' if report['ok'] else 'FAIL', report['count']))
        for issue in report['issues']:
            print('  - %s' % issue)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
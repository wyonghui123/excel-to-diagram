# -*- coding: utf-8 -*-
"""lookup_sequence.steps 结构校验（CPQ T4，2026-12-02）

契约（唯一真源 meta/schemas/lookup_sequence.yaml）::

    steps = [{"seq": 1, "key_schema_id": 12}, {"seq": 2, "key_schema_id": 13}]

- seq: 正整数，同一条 lookup_sequence 内唯一；列表按 seq 升序参与对齐
- key_schema_id: 正整数，指向 key_schema
- 未知键: 只告警（向前兼容），不阻断
- exclusive / fallback 不属于 steps，由 rate_record.hit_policy + priority 承担

运行时用 :func:`normalize_steps` 容错（坏步骤丢弃并告警，不改变正常数据的行为）；
迁移 / 存量体检用 :func:`validate_repository` 严格模式（有错误即判定失败）。
"""

import json

KNOWN_STEP_KEYS = ('seq', 'key_schema_id')


def _as_positive_int(value):
    """正整数判定；bool 是 int 子类，需显式排除。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer():
        integer = int(value)
        return integer if integer > 0 else None
    return None


def normalize_steps(raw, source=''):
    """把原始 steps 归一为 (合法步骤列表, 错误列表, 告警列表)。

    - raw 可为 None / '' / JSON 字符串 / list
    - 错误步骤被丢弃；合法步骤按 seq 升序返回
    """
    errors = []
    warnings = []
    label = (' %s' % source) if source else ''

    if raw is None or raw == '':
        return [], errors, warnings

    data = raw
    if isinstance(raw, (str, bytes)):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            errors.append('steps%s 不是合法 JSON' % label)
            return [], errors, warnings

    if not isinstance(data, list):
        errors.append('steps%s 必须是数组，实际为 %s' % (label, type(data).__name__))
        return [], errors, warnings

    if not data:
        errors.append('steps%s 为空数组（应缺省为 NULL 或至少一步）' % label)
        return [], errors, warnings

    cleaned = []
    seen_seq = {}
    for index, step in enumerate(data):
        position = 'steps%s[%d]' % (label, index)
        if not isinstance(step, dict):
            errors.append('%s 不是对象' % position)
            continue
        unknown = [key for key in step if key not in KNOWN_STEP_KEYS]
        if unknown:
            warnings.append('%s 含未知键 %s（已忽略）' % (position, ','.join(sorted(unknown))))
        seq = _as_positive_int(step.get('seq'))
        key_schema_id = _as_positive_int(step.get('key_schema_id'))
        if seq is None:
            errors.append('%s.seq 必须是正整数' % position)
        if key_schema_id is None:
            errors.append('%s.key_schema_id 必须是正整数' % position)
        if seq is None or key_schema_id is None:
            continue
        if seq in seen_seq:
            errors.append('%s.seq=%d 与 %s 重复' % (position, seq, seen_seq[seq]))
            continue
        seen_seq[seq] = position
        cleaned.append({'seq': seq, 'key_schema_id': key_schema_id})

    cleaned.sort(key=lambda item: item['seq'])
    return cleaned, errors, warnings


def validate_repository(conn):
    """扫描 lookup_sequences.steps 存量数据。

    返回 {'checked': n, 'errors': [...], 'warnings': [...]}；
    errors 非空即视为不通过（存量迁移校验 / 体检用）。
    """
    report = {'checked': 0, 'errors': [], 'warnings': []}
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'lookup_sequences'"
    ).fetchone()
    if not row:
        report['warnings'].append('缺少表 lookup_sequences，跳过 steps 校验')
        return report
    rows = conn.execute(
        'SELECT id, code, steps FROM lookup_sequences WHERE steps IS NOT NULL'
    ).fetchall()
    for sequence_id, code, steps in rows:
        report['checked'] += 1
        _clean, errors, warnings = normalize_steps(
            steps, source='(id=%s code=%s)' % (sequence_id, code))
        report['errors'].extend(errors)
        report['warnings'].extend(warnings)
    return report
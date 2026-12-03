# -*- coding: utf-8 -*-
"""架构基线元数据契约（spec-platform-l1-governance-2026-12-03 FR-010）。

所有冻结基线 MUST 记录 owner / expires_at / reason：
  - 缺失字段或日期格式非法 → 测试失败；
  - 到期只告警（BASELINE_EXPIRED 清单），不阻断其他断言。
"""
import datetime as dt
import json
from pathlib import Path

BASELINE_PATH = Path(__file__).resolve().parents[1] / 'layering_baseline.json'

REQUIRED_FIELDS = ('owner', 'expires_at', 'reason')


def load_baseline(path=None):
    target = Path(path) if path else BASELINE_PATH
    return json.loads(target.read_text(encoding='utf-8'))


def validate_meta(baseline, rule_ids):
    """返回缺失/非法元数据的描述列表；空列表表示契约满足。"""
    errors = []
    meta = baseline.get('baseline_meta', {})
    for rule_id in rule_ids:
        item = meta.get(rule_id) or {}
        for field in REQUIRED_FIELDS:
            if not item.get(field):
                errors.append('{0}: 缺少 {1}'.format(rule_id, field))
        expires = item.get('expires_at')
        if expires:
            try:
                dt.date.fromisoformat(expires)
            except ValueError:
                errors.append('{0}: expires_at 非 YYYY-MM-DD（{1}）'.format(
                    rule_id, expires))
    return errors


def expired_rules(baseline, rule_ids, today=None):
    """返回已到期规则（只告警，不失败）。"""
    today = today or dt.date.today()
    meta = baseline.get('baseline_meta', {})
    expired = []
    for rule_id in rule_ids:
        expires = (meta.get(rule_id) or {}).get('expires_at')
        if not expires:
            continue
        try:
            deadline = dt.date.fromisoformat(expires)
        except ValueError:
            continue
        if today > deadline:
            expired.append('{0}（到期 {1}）'.format(rule_id, expires))
    return expired

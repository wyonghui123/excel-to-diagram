# -*- coding: utf-8 -*-
"""T-7 交易存量基线逐项处置评审台账生成器（不修改 schema/基线，不伪造审批）。

读取 `meta/config/transaction_baselines.yaml` 与 schema 索引，为 63 条初始基线
逐条输出证据、候选处置、owner 占位（待域 owner 确认）与 decision 字段（pending）。
只有人工审批填写 approved_by/decision_ref 后，才可修改 schema、转 declarations 或
缩减基线；本脚本只读真源，绝不写入配置/基线/schema。

用法：
  python scripts/transaction_baseline_review.py --markdown docs/masterdata/transaction-baseline-review-2026-12-21.md
  python scripts/transaction_baseline_review.py --json docs/masterdata/transaction-baseline-review-2026-12-21.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.governance import runtime  # noqa: E402
from meta.governance.baseline import load_baselines  # noqa: E402
from meta.governance.schema_index import SchemaIndex  # noqa: E402
from meta.transaction import config as tcfg  # noqa: E402

_SPEC = tcfg.SPEC_REF
_SUGGESTIONS = {
    'TBG-01': '核对业务文档/状态流转：补 transitions（候选修复）；若不需状态机则经域 owner 审批转 '
              'status_only_exemptions（含 owner/reason/expires_on/approved_by/decision_ref）',
    'TBG-02': '确认是否需审计：需审计则补 audit.enabled=true；不可变台账/技术表则经域 owner 审批转 '
              'audit_exemptions（class=immutable_ledger|technical|derived）',
    'TBG-03': '确认删除策略语义：补 deletion_policy（通常 restrict；账本需显式不可变策略），'
              '并同步确认 immutable_ledgers 声明',
    'TBG-05': '确认是否内部承载表：无 UI 入口则经域 owner 审批转 internal_only 声明；'
              '需要界面则补 ui_view_config',
}


def _parse_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    key = str(entry.get('key') or '')
    parts = key.split('|')
    return {
        'rule_id': parts[0] if len(parts) > 0 else '',
        'schema_file': parts[1] if len(parts) > 1 else '',
        'object': parts[2] if len(parts) > 2 else '',
        'field': parts[3] if len(parts) > 3 else '',
        'key': key,
        'baseline_owner': str(entry.get('owner') or ''),
        'baseline_reason': str(entry.get('reason') or ''),
        'expires_on': str(entry.get('expires_on') or ''),
        'approved_by': str(entry.get('approved_by') or ''),
        'decision_ref': str(entry.get('decision_ref') or ''),
    }


def _evidence(rec: Optional[Dict[str, Any]], rule_id: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
    if rec is None:
        return {'schema_found': False}
    raw = rec.get('raw') or {}
    out: Dict[str, Any] = {
        'schema_found': True,
        'category': rec.get('category'),
        'table_name': rec.get('table_name'),
        'status_fields': tcfg.status_fields(rec, cfg),
        'states_count': len(rec.get('states') or ()),
        'transitions_count': len(rec.get('transitions') or ()),
        'audit_enabled': isinstance(raw.get('audit'), dict) and (raw.get('audit') or {}).get('enabled') is True,
        'deletion_policy_declared': bool(raw.get('deletion_policy')),
        'ui_view_config_declared': bool(raw.get('ui_view_config')),
    }
    if rule_id == 'TBG-01':
        out['state_codes'] = [
            str(s.get('code')) for s in (raw.get('states') or [])
            if isinstance(s, dict) and s.get('code') is not None
        ][:20]
    return out


def build_ledger(root: Optional[Path] = None) -> Dict[str, Any]:
    root = Path(root or ROOT)
    cfg = tcfg.load_config(root)
    baselines = load_baselines(root, tcfg.TBG_BASELINE_SPEC)
    index = SchemaIndex(root)
    items: List[Dict[str, Any]] = []
    for segment in tcfg.BASELINE_RULES:
        for entry in baselines.get(segment) or []:
            if not isinstance(entry, dict):
                continue
            item = _parse_entry(entry)
            rec = index.get(item['object']) if item['object'] else None
            item.update({
                'segment': segment,
                'evidence': _evidence(rec, item['rule_id'], cfg),
                'candidate_actions': [_SUGGESTIONS.get(item['rule_id'], '人工裁定')],
                'decision': 'pending-domain-owner',
                'decision_owner': '',
                'decision_ref': '',
                'approved_by': '',
                'baseline_reduction_after_fix': True,
                'note': '本条目仅生成评审台账；未获域 owner 人工审批前不得改 schema/转声明/缩减基线',
            })
            items.append(item)
    counts: Dict[str, int] = {}
    for item in items:
        counts[item['rule_id']] = counts.get(item['rule_id'], 0) + 1
    return {
        'version': runtime.CONTRACT_VERSION,
        'tool': 'transaction_baseline_review',
        'spec_ref': _SPEC,
        'baseline_file': tcfg.BASELINE_REL,
        'total': len(items),
        'counts_by_rule': counts,
        'all_pending_human_decision': all(i['decision'] == 'pending-domain-owner' for i in items),
        'baseline_unchanged': True,
        'schema_unchanged': True,
        'items': items,
    }


def to_markdown(ledger: Dict[str, Any]) -> str:
    lines = [
        '# 交易治理存量基线处置评审台账（T-7）',
        '',
        '> 由 `scripts/transaction_baseline_review.py` 只读生成；初始基线 63 条均等待域 owner 人工裁定，',
        '> 未改 schema / 未转 declarations / 未缩减基线。审批后须在 PR 中同步更新基线并记录 decision_ref。',
        '',
        '## 汇总',
        '',
        '- 基线文件：`%s`' % ledger['baseline_file'],
        '- 总数：**%d**，按规则：%s' % (
            ledger['total'],
            ' / '.join('%s=%d' % (k, v) for k, v in sorted(ledger['counts_by_rule'].items()))),
        '- 全部待人工裁定：`%s`；基线未变更：`%s`；schema 未变更：`%s`' % (
            ledger['all_pending_human_decision'], ledger['baseline_unchanged'],
            ledger['schema_unchanged']),
        '',
        '## 逐项处置',
        '',
        '| # | 规则 | 对象 | 字段 | 证据摘要 | 候选处置 | owner/decision |',
        '|---|---|---|---|---|---|---|',
    ]
    for no, item in enumerate(ledger['items'], 1):
        ev = item['evidence']
        if not ev.get('schema_found'):
            summary = 'schema 未找到'
        else:
            summary = 'cat=%s; states=%s; transitions=%s; audit=%s; deletion=%s; ui=%s' % (
                ev.get('category') or '-', ev.get('states_count'),
                ev.get('transitions_count'), ev.get('audit_enabled'),
                ev.get('deletion_policy_declared'), ev.get('ui_view_config_declared'))
        lines.append('| %d | %s | `%s` | `%s` | %s | %s | decision=pending-domain-owner |' % (
            no, item['rule_id'], item['object'], item['field'], summary,
            item['candidate_actions'][0].replace('|', '/')))
    lines += [
        '',
        '## 处置约束（N-6）',
        '',
        '- 新增/延长豁免或修改基线必须人工审批并填写 `approved_by` + `decision_ref`；',
        '- 修复后删除对应基线条目（基线只减不增），并保证 `transaction_meta_gate --strict` 通过；',
        '- 禁止以本台账替代审批，禁止自动改业务 schema/迁移/修数。',
        '',
    ]
    return '\n'.join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='T-7 交易存量基线处置评审台账（只读）')
    parser.add_argument('--root', default='')
    parser.add_argument('--markdown', default='')
    parser.add_argument('--json', nargs='?', const='-', default='')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else ROOT
    try:
        ledger = build_ledger(root)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: transaction_baseline_review: %s' % exc, file=sys.stderr)
        return 2
    if args.markdown:
        target = Path(args.markdown)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(to_markdown(ledger), encoding='utf-8')
    if args.json:
        if args.json == '-':
            print(json.dumps(ledger, ensure_ascii=False, indent=2))
        else:
            target = Path(args.json)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                json.dumps(ledger, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if not args.markdown and not args.json:
        print('transaction baseline review: total=%d counts=%s pending_human=%s' % (
            ledger['total'], ledger['counts_by_rule'],
            ledger['all_pending_human_decision']))
    return 0


if __name__ == '__main__':
    sys.exit(main())

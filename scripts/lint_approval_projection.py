"""[M1-05] 审批投影纪律 lint：`approval_status` 不得参与审批引擎判定。

背景（spec-approval-workflow-2026-11-15 §3.3 / D-AP-05，本 Spec §6.5.6）：
  单据上的 `approval_status` 是**只读投影缓存**，事实源是 tasks + approval_policies。
  审批引擎（策略求值 / 任务创建 / 决策-生效）一旦读取该列，「要不要审批、命中哪条策略」
  就会从 tasks 漂移回单据列，产生双真源。

判定方式：
  tokenize 只扫可执行代码里的 NAME token —— 注释、字符串、SQL 文本、字典键
  `{'approval_status': ...}` 均不计，因此「写投影」不受限，只禁「读判定」。

白名单：
  `meta/services/document_approval_service.py` 为投影唯一写入口（D-AP-05 指定）。

用法：
    python scripts/lint_approval_projection.py          # 全量检查
    python scripts/lint_approval_projection.py --json   # 机器可读
退出码：0 = 通过；1 = 存在违规读取。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tokenize

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FORBIDDEN_NAME = 'approval_status'

#: 审批引擎模块（判定链路）；新增判定模块必须先在此登记
#: 与 meta/tests/test_approval_status_projection.py 的 _ENGINE_MODULES 保持同步
ENGINE_MODULES = (
    'meta/core/approval_meta_loader.py',
    'meta/core/decision_effect.py',
    'meta/services/approval_task_service.py',
    'meta/services/document_approval_service.py',
)

#: 投影写入口白名单（允许出现读回校验，如写后重查）
ALLOWED_MODULES = (
    'meta/services/document_approval_service.py',
)


def scan_module(rel_path: str):
    """返回违规行号列表（NAME token 命中 FORBIDDEN_NAME 的行）。"""
    path = os.path.join(PROJECT_ROOT, rel_path.replace('/', os.sep))
    if not os.path.exists(path):
        return None
    offenders = []
    with open(path, 'rb') as handle:
        for token in tokenize.tokenize(handle.readline):
            if token.type in (tokenize.COMMENT, tokenize.STRING):
                continue
            if token.type == tokenize.NAME and token.string == FORBIDDEN_NAME:
                offenders.append(token.start[0])
    return offenders


def run():
    results = []
    for module in ENGINE_MODULES:
        offenders = scan_module(module)
        if offenders is None:
            results.append({'module': module, 'status': 'missing', 'lines': []})
            continue
        if offenders and module not in ALLOWED_MODULES:
            results.append({'module': module, 'status': 'violation',
                            'lines': offenders})
        else:
            results.append({'module': module, 'status': 'ok', 'lines': offenders})
    failed = [r for r in results if r['status'] != 'ok']
    return results, failed


def main() -> int:
    parser = argparse.ArgumentParser(description='审批投影纪律 lint（M1-05）')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    args = parser.parse_args()

    results, failed = run()
    if args.json:
        print(json.dumps({'results': results, 'ok': not failed},
                         ensure_ascii=False, indent=2))
        return 0 if not failed else 1

    for item in results:
        label = {'ok': 'OK', 'missing': 'MISSING', 'violation': 'VIOLATION'}[item['status']]
        suffix = '（行 %s）' % item['lines'] if item['lines'] else ''
        print('%-10s %s%s' % (label, item['module'], suffix))
    if failed:
        print('')
        print('FAIL：审批引擎不得读 approval_status（事实源 = tasks + approval_policies）')
        return 1
    print('')
    print('PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

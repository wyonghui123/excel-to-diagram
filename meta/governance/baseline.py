# -*- coding: utf-8 -*-
"""共享基线治理（T-00）：加载、结构/审批/过期校验、命中、stale 与 --base 只减不增。"""
from __future__ import annotations

import datetime as _dt
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.governance import runtime

PLACEHOLDER_TEXT = ('', 'tbd', 'todo', 'pending', 'pending-human-review', '待定', '待确认', '待补')


@dataclass(frozen=True)
class BaselineSpec:
    """领域基线规格：路径/分段/默认 owner/spec/是否要求人工审批字段由领域注入。"""
    path: str
    segments: Tuple[str, ...]
    owner: str = 'platform-governance'
    spec_ref: str = ''
    require_approval: bool = True
    container: str = ''  # 可选：基线存放在顶层 container 键下（如 baselines:）

    def file_rel(self) -> str:
        return self.path.replace('\\', '/')


def baseline_path(root: Path, spec: BaselineSpec) -> Path:
    return Path(root) / spec.path


def _empty_baselines(spec: BaselineSpec, exists: bool) -> Dict[str, Any]:
    result: Dict[str, Any] = {'__exists__': exists, '__invalid__': ''}
    for segment in spec.segments:
        result[segment] = []
    return result


def load_baselines(root: Path, spec: BaselineSpec) -> Dict[str, Any]:
    """读取统一基线；结构缺失时返回空段（由 baseline_meta_issues 报错）。"""
    path = baseline_path(root, spec)
    if not path.exists():
        return _empty_baselines(spec, False)
    try:
        data = runtime.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        result = _empty_baselines(spec, True)
        result['__invalid__'] = 'YAML 解析失败: %s' % exc
        return result
    if not isinstance(data, dict):
        result = _empty_baselines(spec, True)
        result['__invalid__'] = 'baseline 根节点必须是 mapping'
        return result
    if spec.container:
        container = data.get(spec.container)
        if not isinstance(container, dict):
            result = _empty_baselines(spec, True)
            result['__invalid__'] = 'baseline 缺少/非法容器 %s（必须是 mapping）' % spec.container
            return result
        data = container
    result = {'__exists__': True, '__invalid__': ''}
    for segment in spec.segments:
        entries = data.get(segment)
        if entries is None:
            entries = []
        if not isinstance(entries, list):
            result['__invalid__'] = 'baseline 段 %s 必须是 list' % segment
            entries = []
        result[segment] = entries
    unknown = sorted(set(data.keys()) - {'version', *spec.segments})
    if unknown and not result['__invalid__']:
        result['__invalid__'] = 'baseline 含未知段: %s' % ','.join(unknown)
    return result


def _parse_date(raw: Any) -> Optional[_dt.date]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return _dt.date.fromisoformat(raw)
    except ValueError:
        return None


def _is_placeholder(raw: str) -> bool:
    return (raw or '').strip().lower() in PLACEHOLDER_TEXT


def baseline_meta_issues(
        baselines: Dict[str, Any],
        *,
        spec: BaselineSpec,
        today: Optional[_dt.date] = None,
        include_stale: bool = True,
        require_approval: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """校验基线自身：必填字段/审批字段/重复键/过期（ERROR）；file 指向 spec.path。"""
    del include_stale  # stale 由 stale_baseline_issues 独占，保留参数仅为兼容旧签名
    today = today or _dt.date.today()
    need_approval = spec.require_approval if require_approval is None else bool(require_approval)
    rel = spec.file_rel()
    issues: List[Dict[str, Any]] = []

    def add(rule_id: str, message: str, *, key: str, fix_hint: str) -> None:
        issues.append(runtime.make_issue(
            rule_id, message, check_id='BASELINE', file=rel,
            fix_hint=fix_hint, owner=spec.owner, spec_ref=spec.spec_ref,
            baseline_key='BASELINE|%s|%s|meta' % (rel, key)))

    if not baselines.get('__exists__'):
        issues.append(runtime.make_issue(
            'BASELINE-MISSING', '缺少基线文件 %s' % rel, check_id='BASELINE',
            file=rel, fix_hint='创建 %s（包含 %s 段空列表）' % (rel, '/'.join(spec.segments)),
            owner=spec.owner, spec_ref=spec.spec_ref,
            baseline_key='BASELINE|%s|missing|' % rel))
        return issues
    if baselines.get('__invalid__'):
        issues.append(runtime.make_issue(
            'BASELINE-INVALID', str(baselines['__invalid__']), check_id='BASELINE',
            file=rel, fix_hint='修正 %s 结构：version + %s 段列表' % (
                rel, '/'.join(spec.segments)),
            owner=spec.owner, spec_ref=spec.spec_ref,
            baseline_key='BASELINE|%s|invalid|' % rel))
    for segment in spec.segments:
        seen = set()
        for index, entry in enumerate(baselines.get(segment) or []):
            prefix = '%s[%d]' % (segment, index)
            if not isinstance(entry, dict):
                add('BASELINE-SHAPE', '%s 条目必须是 mapping' % prefix, key=prefix,
                    fix_hint='改为 {key, owner, reason, expires_on} 结构')
                continue
            key = str(entry.get('key') or '').strip()
            owner = str(entry.get('owner') or '').strip()
            reason = str(entry.get('reason') or '').strip()
            expires_on = _parse_date(entry.get('expires_on'))
            problems = []
            if not key:
                problems.append('缺 key')
            if not owner:
                problems.append('缺 owner')
            if not reason:
                problems.append('缺 reason')
            if expires_on is None:
                problems.append('expires_on 缺失或非 ISO 日期')
            if need_approval:
                approver = str(entry.get('approved_by') or '')
                decision = str(entry.get('decision_ref') or '')
                if _is_placeholder(approver):
                    problems.append('缺 approved_by 或为占位值')
                if _is_placeholder(decision):
                    problems.append('缺 decision_ref 或为占位值')
            if key and key in seen:
                problems.append('重复 key')
            if problems:
                add('BASELINE-META', '%s 基线条目非法：%s' % (prefix, '；'.join(problems)),
                    key=key or prefix,
                    fix_hint='补齐 owner+reason+expires_on%s，删除重复键' % (
                        '+approved_by+decision_ref' if need_approval else ''))
            if key:
                seen.add(key)
            if expires_on is not None and expires_on < today:
                add('BASELINE-EXPIRED', '%s 基线已过期（expires_on=%s）：%s' % (
                    prefix, expires_on.isoformat(), key or '?'),
                    key=key or prefix,
                    fix_hint='修复违规后删除该基线条目，或经评审后更新 expires_on')
    return issues


def apply_baseline(
        issues: Sequence[Dict[str, Any]],
        entries: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], set]:
    """按 key 命中基线；返回 (issues_with_flags, matched_keys)。"""
    index = {}
    for entry in entries or []:
        if isinstance(entry, dict) and entry.get('key'):
            index[str(entry['key'])] = entry
    matched = set()
    result = []
    for issue in issues:
        item = dict(issue)
        key = str(item.get('baseline_key') or '')
        if key and key in index:
            item['baseline_hit'] = True
            matched.add(key)
        result.append(item)
    return result, matched


def stale_baseline_issues(
        entries: Sequence[Dict[str, Any]],
        matched_keys: Iterable[str],
        *,
        spec: BaselineSpec,
        segment: str,
        strict: bool = False,
) -> List[Dict[str, Any]]:
    matched = set(matched_keys)
    rel = spec.file_rel()
    severity = 'ERROR' if strict else 'WARN'
    status = 'fail' if strict else 'warn'
    issues = []
    for entry in entries or []:
        if not isinstance(entry, dict) or not entry.get('key'):
            continue
        key = str(entry['key'])
        if key in matched:
            continue
        issues.append(runtime.make_issue(
            'BASELINE-STALE',
            '%s 段基线条目无命中（stale）：%s' % (segment, key),
            severity=severity, check_id='BASELINE', file=rel, status=status,
            fix_hint='从 %s 的 %s 段删除该死豁免' % (rel, segment),
            owner=spec.owner, spec_ref=spec.spec_ref,
            baseline_key='BASELINE|%s|%s|stale' % (rel, key)))
    return issues


def _git_head_file(root: Path, ref: str, rel_path: str) -> Tuple[Optional[str], str]:
    """读取 base ref 中的基线文件；无法区分时返回 (None, reason)。"""
    check = runtime.run_command(['git', 'rev-parse', '--is-inside-work-tree'], root, timeout=30)
    if check['returncode'] != 0:
        return None, 'not_git_repo'
    top = runtime.run_command(['git', 'rev-parse', '--show-toplevel'], root, timeout=30)
    if top['returncode'] != 0:
        return None, 'not_git_repo'
    try:
        if Path(top['stdout'].strip()).resolve() != Path(root).resolve():
            # 临时夹具目录位于大仓库内部时不能把父仓库当真源
            return None, 'not_git_repo'
    except OSError:
        return None, 'not_git_repo'
    verify = runtime.run_command(['git', 'rev-parse', '--verify', '%s^{commit}' % ref], root, timeout=30)
    if verify['returncode'] != 0:
        return None, 'base_ref_unavailable:%s' % ref
    exists = runtime.run_command(
        ['git', 'cat-file', '-e', '%s:%s' % (ref, rel_path)], root, timeout=30)
    if exists['returncode'] != 0:
        # 基线首次引入（base 尚无该文件）允许 bootstrap；合并后新增/扩大由后续 base 校验拦截
        return '__absent__', ''
    show = runtime.run_command(['git', 'show', '%s:%s' % (ref, rel_path)], root, timeout=30)
    if show['returncode'] != 0:
        return None, 'git_show_failed:%s' % ref
    return show.get('stdout') or '', ''


def baseline_growth_issues(
        root: Path,
        spec: BaselineSpec,
        base_ref: str,
        current: Dict[str, Any],
        *,
        today: Optional[_dt.date] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """只减不增技术强制：对比 base_ref 中同路径基线，新增 object key 或条目数增加即 ERROR。"""
    del today
    rel = spec.file_rel()
    issues: List[Dict[str, Any]] = []
    if not base_ref:
        return issues, {'status': 'not_requested', 'base': ''}
    text, reason = _git_head_file(root, base_ref, rel)
    if reason:
        if reason == 'not_git_repo':
            return issues, {'status': 'not_git_repo', 'base': base_ref}
        issues.append(runtime.make_issue(
            'BASELINE-BASE', '无法读取基线对比引用 %s 中的 %s（%s）' % (base_ref, rel, reason),
            check_id='BASELINE', file=rel,
            fix_hint='确认 --base 引用存在且已 fetch；或显式传入可用 base 引用',
            owner=spec.owner, spec_ref=spec.spec_ref,
            baseline_key='BASELINE|%s|base|' % rel))
        return issues, {'status': 'base_unavailable', 'base': base_ref}
    if text == '__absent__':
        return issues, {'status': 'base_file_absent', 'base': base_ref}
    prior: Dict[str, Any] = _empty_baselines(spec, False)
    if text.strip():
        try:
            data = runtime.load_yaml_text(text)
        except Exception as exc:  # noqa: BLE001
            issues.append(runtime.make_issue(
                'BASELINE-BASE', '基线对比引用 %s 的 %s 解析失败：%s' % (base_ref, rel, exc),
                check_id='BASELINE', file=rel,
                fix_hint='修正目标分支基线 YAML 或确认 base 引用', owner=spec.owner,
                spec_ref=spec.spec_ref, baseline_key='BASELINE|%s|base-parse|' % rel))
            return issues, {'status': 'base_parse_error', 'base': base_ref}
        if isinstance(data, dict):
            if spec.container:
                container = data.get(spec.container)
                data = container if isinstance(container, dict) else {}
            prior = {'__exists__': True, '__invalid__': ''}
            for segment in spec.segments:
                entries = data.get(segment)
                prior[segment] = entries if isinstance(entries, list) else []
    added_by_seg: Dict[str, List[str]] = {}
    removed_by_seg: Dict[str, List[str]] = {}
    for segment in spec.segments:
        prior_keys = {str(e.get('key')) for e in (prior.get(segment) or [])
                      if isinstance(e, dict) and e.get('key')}
        current_entries = [e for e in (current.get(segment) or []) if isinstance(e, dict)]
        current_keys = {str(e.get('key')) for e in current_entries if e.get('key')}
        added = sorted(current_keys - prior_keys)
        removed = sorted(prior_keys - current_keys)
        grew = bool(added) or len(current_entries) > len(prior.get(segment) or [])
        if added:
            added_by_seg[segment] = added
        if removed:
            removed_by_seg[segment] = removed
        if grew:
            detail = ','.join(added[:10]) if added else '条目数 %d -> %d' % (
                len(prior.get(segment) or []), len(current_entries))
            issues.append(runtime.make_issue(
                'BASELINE-GROWTH',
                '%s 段基线只减不增：相对 %s 新增/扩大（%s）' % (segment, base_ref, detail),
                check_id='BASELINE', file=rel,
                fix_hint='删除新增基线条目；确需豁免改为人工审批的声明（approved_by+decision_ref）或修复违规',
                owner=spec.owner, spec_ref=spec.spec_ref,
                baseline_key='BASELINE|%s|%s|growth' % (rel, segment)))
    return issues, {
        'status': 'checked', 'base': base_ref,
        'added': added_by_seg, 'removed': removed_by_seg,
    }

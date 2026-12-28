# -*- coding: utf-8 -*-
"""分层 / 域轴匹配的单一实现。

真源仍是 meta/tests/layering_baseline.json；本模块只做读取与判定，
供守卫测试与诊断脚本共用，避免同一匹配逻辑出现第二份实现。
"""
import re
from pathlib import Path

SERVICES_DIR = Path(__file__).resolve().parents[1] / 'services'


def match_layer(rel, layers):
    """按 layers.order 与 module_patterns 判定层；未命中返回 None。"""
    for code in layers['order']:
        for pattern in layers['definitions'][code]['module_patterns']:
            if re.search(pattern, rel):
                return code
    return None


def match_domain(rel, domains):
    """按 domains.order 与 module_patterns 判定域；未命中返回 None。"""
    for code in domains['order']:
        for pattern in domains['definitions'][code]['module_patterns']:
            if re.search(pattern, rel):
                return code
    return None


def schema_domain_candidates(stem, domains):
    """返回 schema 命中的全部 (域, pattern)，每域只保留首个命中的 pattern。

    与 match_domain 不同，这里不在首个命中处提前返回，用于检测宽前缀
    跨域抢匹配（例如 D04 ^skill 抢先命中 D10 的 skill_*）。
    """
    hits = []
    for code in domains['order']:
        for pattern in domains['definitions'][code].get('schema_patterns', []):
            if re.search(pattern, stem):
                hits.append((code, pattern))
                break
    return hits


def module_rel(path):
    """服务文件相对 meta/services 的无后缀点分路径（不含 __init__）。"""
    rel = path.relative_to(SERVICES_DIR).with_suffix('')
    parts = list(rel.parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def iter_top_level_services():
    for path in sorted(SERVICES_DIR.glob('*.py')):
        if path.name != '__init__.py':
            yield path


def iter_all_service_modules():
    for path in sorted(SERVICES_DIR.rglob('*.py')):
        if path.name == '__init__.py' or '__pycache__' in path.parts:
            continue
        yield path


def subpackage_key(path):
    """子包模块返回相对 SERVICES_DIR 的父目录（posix）；顶层模块返回 None。"""
    rel = path.relative_to(SERVICES_DIR)
    if len(rel.parts) == 1:
        return None
    return rel.parent.as_posix()


def resolve_domain(path, domains):
    """顶层按模块名首匹配；子包按 subpackage_domains 显式声明（目录优先）。"""
    key = subpackage_key(path)
    if key is None:
        return match_domain(module_rel(path), domains)
    return domains.get('subpackage_domains', {}).get(key)


def scan_layer_domain_pairs(layers, domains):
    """返回 {(domain, layer): [模块相对名]}，覆盖顶层模块与子包模块。"""
    pairs = {}
    for path in iter_all_service_modules():
        rel = module_rel(path)
        layer = match_layer(rel, layers)
        domain = resolve_domain(path, domains)
        if layer and domain:
            pairs.setdefault((domain, layer), []).append(rel)
    return pairs


def external_layer(target, layers):
    """非 meta.services 目标根（如 meta.core/api/tools）的层归属，来自基线。"""
    for root, code in layers.get('external_roots', {}).items():
        if target == root or target.startswith(root + '.'):
            return code
    return None

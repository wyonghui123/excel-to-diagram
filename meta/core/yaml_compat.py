# -*- coding: utf-8 -*-
"""YAML 解析统一入口：优先 libyaml (CSafeLoader)，缺失时回退纯 Python SafeLoader。

[schema 全量解析实测] 213 个文件 / 2.4MB
  SafeLoader   29.4s
  CSafeLoader   3.8s   (约 7.7x)

create_app() 启动阶段会多次全量解析 schema（register_from_directory 等），
是测试 session 固定开销与服务冷启动的主要来源，故统一走本模块。

[ITEM-LOC 2026-12-23] 重复键拒绝：同一映射内出现重复 key 时直接报错，
避免后值静默覆盖前值（如 product.yaml 重复声明 aspects 导致 owner_aspect 丢失）。
"""
import yaml

_BaseLoader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


class DuplicateKeyError(yaml.YAMLError):
    """YAML 映射存在重复键。"""


class _StrictLoader(_BaseLoader):
    def construct_mapping(self, node, deep=False):
        if isinstance(node, yaml.MappingNode):
            seen = {}
            for key_node, _ in node.value:
                key = self.construct_object(key_node, deep=True)
                try:
                    hash(key)
                except TypeError:
                    continue
                if key in seen:
                    raise DuplicateKeyError(
                        'YAML 重复键 {0!r}（首次出现行 {1}，重复行 {2}）'.format(
                            key, seen[key] + 1, key_node.start_mark.line + 1))
                seen[key] = key_node.start_mark.line
        return super(_StrictLoader, self).construct_mapping(node, deep)


Loader = _StrictLoader
# 兼容 `from meta.core import yaml_compat as yaml; yaml.load(...)` 的调用形态
load = yaml.load


def safe_load(stream):
    """等价 yaml.safe_load，但使用 C 实现（可用时）并拒绝重复键。"""
    return yaml.load(stream, Loader=Loader)

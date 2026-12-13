"""
测试数据工厂库 (Phase 4 v3.18.3+)
====================================

提供 13+ 个核心工厂, 解决:
- 硬编码 ID 泛滥 (1495 处 → ≤50)
- 工厂采用率 0.28% → 80%
- 清理率 0% → 95%
- 唯一性规范化 (TBD-4)

设计原则:
1. 必须走真实 API (不能用 mock)
2. 必须支持多 Agent 并行 (含 PID)
3. 必须配 cleanup() 防止 DB 污染
4. 必须生成唯一标识 (counter + random + ts)
5. 必须有 docstring 和使用示例

使用示例:
    from meta.tests.factories import UserFactory, BusinessObjectFactory

    def test_user_create(test_users):
        user = test_users()  # auto-cleanup
        assert user['id'] > 0
"""
from ._base import (
    BaseFactory,
    unique_id,
    unique_str,
    unique_email,
    FACTORY_REGISTRY,
    register_factory,
)
from .user import UserFactory
from .role import RoleFactory
from .org import UserGroupFactory
from .bo import BusinessObjectFactory
from .version import VersionFactory
from .domain import DomainFactory
from .subscription import SubscriptionFactory
from .annotation import AnnotationFactory
from .audit import AuditLogFactory
from .permission import PermissionFactory
from .relationship import RelationshipFactory
from .product import ProductFactory
from .import_export import ImportExportFactory
from .webhook import WebhookFactory


__all__ = [
    # 基础
    'BaseFactory',
    'unique_id',
    'unique_str',
    'unique_email',
    'FACTORY_REGISTRY',
    'register_factory',
    # 工厂类
    'UserFactory',
    'RoleFactory',
    'UserGroupFactory',
    'BusinessObjectFactory',
    'VersionFactory',
    'DomainFactory',
    'SubscriptionFactory',
    'AnnotationFactory',
    'AuditLogFactory',
    'PermissionFactory',
    'RelationshipFactory',
    'ProductFactory',
    'ImportExportFactory',
    'WebhookFactory',
]


__version__ = '3.18.3'
__phase__ = 'Phase 4'


def main(argv=None) -> int:
    """列出可用工厂：`python -m meta.tests.factories`（造数前先查，别再就地复制）。"""
    import sys

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ('list', '--list', '-l'):
        print('用法: python -m meta.tests.factories [--list]')
        return 2

    print('工厂注册表（共 %d 个；默认字段即为唯一标识 + 合理默认值）' % len(FACTORY_REGISTRY))
    for obj_type, cls in sorted(FACTORY_REGISTRY.items()):
        try:
            fields = ', '.join(cls._base_defaults().keys())
        except NotImplementedError:
            fields = '(子类未提供默认值)'
        print(f'  {obj_type:18s} {cls.__name__:24s} {fields}')
    print('\n用法: from meta.tests.factories import ProductFactory\n'
          '      data = ProductFactory.build(code="自定义")   # 只构造，不写库\n'
          '      obj = ProductFactory.create()               # 走真实 API 写库\n'
          '      ProductFactory.cleanup(obj["id"])')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

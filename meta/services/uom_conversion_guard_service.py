# -*- coding: utf-8 -*-
"""计量单位换算守卫 —— 跨对象一致性校验（两层模型）。

依据:
  docs/superpowers/specs/2026-10-24-uom-conversion-model-design.md §6（一期 V1–V8）
  docs/superpowers/specs/2026-10-24-uom-group-tier-upgrade/spec.md §4（二期 V9–V14）

两层换算：
  item_uom_conversion —— 物料级例外（允许跨组，如 KG ↔ PC）；
  uom_conversion      —— 组内标准换算（uom 必须属组，且以组基本单位 base_uom_id 为基准）。

各条落点（V1 / V3 不在此处）：
  V1 factor > 0 且 ≤10 位小数 —— 字段级 `constraints: numeric_range`，
     由 `MetadataDrivenValidator._check_numeric_range` 执行；
  V3 唯一键（item 级 / 组级各自）—— 唯一索引 + `_check_unique_indexes`；
  V2 / V4 / V5 —— `validate_conversion_write`（物料级换算行写前）；
  V7 —— `validate_item_update`（物料改基本单位前）；
  V8 / V14 —— `validate_uom_update`（单位停用前，含类级引用与组基本单位占用）；
  V9 / V10 —— `validate_group_conversion_write`（组内换算行写前）；
  V11 / V12 —— `validate_group_update`（组改基本单位前）；
  V13 —— `validate_uom_group_change`（单位改组前）。
  T5 —— `validate_item_immutable_fields`（商品已签发且有过账交易 / 非零库存时，
      `code` / `item_type` / `base_uom` / `is_weighted` 冻结），依据
      docs/specs/spec-item-master-data-2026-12-13.md §7.1（I-03 / I-04）。
  T17 —— `validate_item_conversion_delete`（换算行删除守卫；`deletion_policy.mode`
      无运行时消费，只能落在拦截器 `crud_delete` 前置），依据
      docs/specs/spec-item-master-data-2026-12-13.md §4.3（I-13 / Q7）。

查询失败一律 fail-open + 告警（与 party_relation 镜像行守卫同口径）：
读侧守卫不应因一次瞬时查询异常把整条写入路径打死。
"""

import logging
from typing import Any, Dict, Optional

from meta.core.coercion import as_bool
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.uom_quantity_service import UomQuantityService

logger = logging.getLogger(__name__)

#: 物料「已签发」口径：draft = 未签发；active / frozen / inactive 均为已签发过的物料
_UNISSUED_STATUS = 'draft'

#: 商品签发后冻结字段 → 中文标签（spec §7.1；freeze_on_issue 仅是声明）
_IMMUTABLE_ITEM_FIELDS = (
    ('code', '商品编码'),
    ('item_type', '商品类型'),
    ('base_uom', '基本单位'),
    ('is_weighted', '称重标识'),
)
_ITEM_IMMUTABLE_RULE = 'item_immutable_after_posting'

#: 商品主数据不变量（spec §5.2）按字段分组，避免无关写入做多余查询
_WEIGHTED_FIELDS = ('is_weighted', 'base_uom', 'serial_tracked', 'structure_role')
_EXPIRY_FIELDS = ('near_expiry_days', 'min_remaining_shelf_life_days',
                  'shelf_life_days', 'batch_tracked')
_STYLE_FIELDS = ('style_code', 'item_group_id', 'base_uom')

#: I-13 / Q7「未结单据引用」口径：表名 → 该表的未结行条件。
#: 只覆盖「行上同时记 item_id 与 uom_id」的三类主入口单据，避免遍历全仓单据表；
#: 缺表 / 查询失败一律 fail-open（守卫读侧不打断正常删除）。
_OPEN_DOC_UOM_REFS = (
    ('inventory_issue_line', "line_status IN ('draft', 'issued')"),
    ('purchase_order_line', "status = 'open'"),
    ('sales_order_line', "status = 'open'"),
)


def _normalize_field_value(value: Any) -> Any:
    """布尔 / 数字 / 字符串统一成可比较形态（'true' 与 1 视为同值）。"""
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ('true', 'false'):
            return 1 if low == 'true' else 0
    return value


def _to_number(value: Any) -> Optional[float]:
    """数值化；空值 / 非数字返回 None（用于区分「未设置」与 0）。"""
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class UomConversionGuardError(ValueError):
    """换算守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule


class UomConversionGuardService:
    """两类单位换算（物料级 / 组级）的跨对象校验。

    覆写 `_fetch_*` / `_count_*` 即可注入测试数据（不依赖真实库）。
    """

    ITEM_TABLE = 'items'
    UOM_TABLE = 'uoms'
    GROUP_TABLE = 'uom_groups'
    ITEM_CONV_TABLE = 'item_uom_conversions'
    GROUP_CONV_TABLE = 'uom_conversions'
    INVENTORY_TX_TABLE = 'inventory_transactions'
    INVENTORY_BALANCE_TABLE = 'inventory_balances'

    def __init__(self, data_source):
        self.ds = data_source

    # ---------- 公开入口：物料级换算 ----------

    def validate_conversion_write(self, data: Dict[str, Any]) -> None:
        """物料级换算行写入前校验 V5 / V4 / V2。"""
        item_id = data.get('item_id')
        uom_id = data.get('uom_id')

        item = self._fetch_item(item_id) if item_id is not None else None
        if item is not None and item.get('status') == _UNISSUED_STATUS:
            raise UomConversionGuardError(
                '未签发（草稿）物料不允许维护单位换算，请先签发物料',
                field_name='物料', rule='item_not_issued')

        uom = self._fetch_uom(uom_id) if uom_id is not None else None
        if uom is not None and uom.get('status') != 'active':
            name = uom.get('name') or uom_id
            raise UomConversionGuardError(
                f'计量单位「{name}」已停用，不能新增换算',
                field_name='换算单位', rule='uom_inactive')

        # V2 依赖物料的基本单位；物料行取不到时（脏数据 / 越权）交给 FK 校验兜底
        if item is not None and uom_id is not None:
            base_uom = item.get('base_uom')
            if base_uom is not None and str(uom_id) == str(base_uom):
                raise UomConversionGuardError(
                    '换算单位不能与物料的基本单位相同',
                    field_name='换算单位', rule='uom_equals_base')

    def validate_item_levels(self, item_id: Any, level_no: Any,
                             factor: Any, exclude_id: Any = None) -> None:
        """物料级换算的层级一致性（spec §4.3 / I-09）。

        同商品内 `level_no` 唯一（唯一索引兜底，此处给出可读报错）；
        按 `level_no` 升序 `factor` 严格递增 —— 只比对本行与上下相邻层级，
        存量脏数据（其他行之间已乱序）不阻断无关写入。
        更新时传 `exclude_id` 排除自身。查询失败 / 参数缺失 fail-open。
        """
        if item_id is None or level_no is None or factor is None:
            return
        try:
            new_level = int(level_no)
            new_factor = float(factor)
        except (TypeError, ValueError):
            return

        rows = self._fetch_item_conversions(item_id)
        if rows is None:
            return

        lower: Optional[tuple] = None  # 相邻下一层 (level, factor)
        upper: Optional[tuple] = None  # 相邻上一层 (level, factor)
        for row in rows:
            if exclude_id is not None and str(row.get('id')) == str(exclude_id):
                continue
            try:
                row_level = int(row.get('level_no'))
                row_factor = float(row.get('factor'))
            except (TypeError, ValueError):
                continue
            if row_level == new_level:
                raise UomConversionGuardError(
                    f'该物料的包装层级 {new_level} 已被占用，'
                    '同一物料内每个层级只能有一条换算',
                    field_name='包装层级', rule='level_no_duplicate')
            if row_level < new_level:
                if lower is None or row_level > lower[0]:
                    lower = (row_level, row_factor)
            elif upper is None or row_level < upper[0]:
                upper = (row_level, row_factor)

        if lower is not None and new_factor <= lower[1]:
            raise UomConversionGuardError(
                f'包装层级 {new_level} 的换算率必须大于层级 {lower[0]} 的 {lower[1]:g}'
                '（层级越高，1 个该单位折合的基本单位数必须越多）',
                field_name='换算率', rule='factor_not_increasing')
        if upper is not None and new_factor >= upper[1]:
            raise UomConversionGuardError(
                f'包装层级 {new_level} 的换算率必须小于层级 {upper[0]} 的 {upper[1]:g}'
                '（层级越高，1 个该单位折合的基本单位数必须越多）',
                field_name='换算率', rule='factor_not_increasing')

    # ---------- 公开入口：物料级换算删除 ----------

    def validate_item_conversion_delete(self, row: Any) -> None:
        """物料级换算行删除前校验（spec §4.3 I-13 / Q7）。

        `deletion_policy: restrict` 只是声明（`DeletionPolicy` 无 `mode` 字段，
        平台无运行时消费），故在拦截器 `crud_delete` 前置落守卫。三条引用口径：
          ① 该「商品 + 单位」已被过账库存事务引用（台账 append-only，删行会让历史不可回溯）；
          ② 该单位是商品当前 `sales_uom`（删掉会破坏 I-10）；
          ③ 该「商品 + 单位」仍出现在未结单据行（库存出库 draft/issued、
             采购/销售 open 行）。
        行取不到 / 查询失败一律 fail-open。
        """
        if not isinstance(row, dict):
            return
        item_id = row.get('item_id')
        uom_id = row.get('uom_id')
        if item_id in (None, '') or uom_id in (None, ''):
            return

        in_stock = self._count_uom_transactions(item_id, uom_id)
        if in_stock:
            raise UomConversionGuardError(
                f'该换算单位已有 {in_stock} 条过账库存事务，不能删除'
                '（历史台账按单位留痕，删除后无法回溯）',
                field_name='换算单位', rule='conversion_in_use_by_stock')

        item = self._fetch_item(item_id)
        sales_uom = item.get('sales_uom') if item is not None else None
        if sales_uom not in (None, '') and str(sales_uom) == str(uom_id):
            raise UomConversionGuardError(
                '该换算单位是商品的销售单位（items.sales_uom），'
                '请先把销售单位改为基本单位或其他可销售单位，再删除该换算行',
                field_name='换算单位', rule='conversion_is_sales_uom')

        # [SCM P1 2026-12-19] D11：物料采购单位 / 供应商物料记录采购单位引用保护
        purchase_uom = item.get('purchase_uom_id') if item is not None else None
        if purchase_uom not in (None, '') and str(purchase_uom) == str(uom_id):
            raise UomConversionGuardError(
                '该换算单位是商品的采购单位（items.purchase_uom_id），'
                '请先把采购单位改为基本单位或其他可换算单位，再删除该换算行',
                field_name='换算单位', rule='conversion_is_purchase_uom')
        supplier_refs = self._count_supplier_item_info_refs(item_id, uom_id)
        if supplier_refs:
            raise UomConversionGuardError(
                f'该换算单位被 {supplier_refs} 条供应商物料信息记录引用'
                '（supplier_item_infos.purchase_uom_id），'
                '请先调整或删除相关记录后再删除换算行',
                field_name='换算单位',
                rule='conversion_in_use_by_supplier_item_info')

        open_docs = self._count_open_document_refs(item_id, uom_id)
        if open_docs:
            raise UomConversionGuardError(
                f'该换算单位仍被 {open_docs} 条未结单据行引用，'
                '请先关闭或取消相关单据后再删除',
                field_name='换算单位', rule='conversion_in_use_by_open_doc')

    # ---------- 公开入口：组级标准换算 ----------

    def validate_group_conversion_write(self, data: Dict[str, Any]) -> None:
        """组内换算行写入前校验 V9 / V10 / V4。"""
        group_id = data.get('uom_group_id')
        uom_id = data.get('uom_id')

        group = self._fetch_group(group_id) if group_id is not None else None
        if group is not None and group.get('status') != 'active':
            name = group.get('name') or group_id
            raise UomConversionGuardError(
                f'计量单位组「{name}」已停用，不能维护组内换算',
                field_name='计量单位组', rule='group_inactive')

        # V10（前半）：组没有基本单位时，换算率无基准，拒绝维护
        if group is not None and group.get('base_uom_id') is None:
            raise UomConversionGuardError(
                '该组尚未设置基本单位，无法定义组内换算率；请先在组上选择基本单位',
                field_name='计量单位组', rule='group_base_uom_unset')

        uom = self._fetch_uom(uom_id) if uom_id is not None else None
        if uom is None:
            return  # 单位行取不到时交给 FK 存在性校验兜底

        if uom.get('status') != 'active':
            name = uom.get('name') or uom_id
            raise UomConversionGuardError(
                f'计量单位「{name}」已停用，不能新增换算',
                field_name='换算单位', rule='uom_inactive')

        if group is not None:
            # V9：组内换算的单位必须属于本组
            uom_group_id = uom.get('uom_group_id')
            if uom_group_id is None or str(uom_group_id) != str(group_id):
                raise UomConversionGuardError(
                    '组内换算的单位必须属于该计量单位组',
                    field_name='换算单位', rule='uom_group_mismatch')
            # V10（后半）：换算单位不能就是组基本单位
            if str(uom_id) == str(group.get('base_uom_id')):
                raise UomConversionGuardError(
                    '换算单位不能与组基本单位相同（基本单位的换算率恒为 1，无需定义）',
                    field_name='换算单位', rule='uom_equals_group_base')

    # ---------- 公开入口：物料 / 单位 / 组更新 ----------

    def validate_item_update(self, item_id: Any, new_base_uom: Any) -> None:
        """物料更新前校验 V7 与 V-SU-2。

        V7：已有换算行时禁止变更基本单位；
        V-SU-2：已有 `sales_uom` 时，新基本单位必须与其可换算。
        查询失败 / 数据不足一律放行（fail-open）。
        """
        if item_id is None or new_base_uom is None:
            return
        item = self._fetch_item(item_id)
        if item is None:
            return
        old_base = item.get('base_uom')
        if old_base is None or str(old_base) == str(new_base_uom):
            return
        count = self._count_by_item(item_id)
        if count:
            raise UomConversionGuardError(
                f'该物料已维护 {count} 条单位换算，变更基本单位会使全部换算失效，请先清理换算记录',
                field_name='基本单位', rule='base_uom_locked')

        sales_uom = item.get('sales_uom')
        if sales_uom is not None and str(sales_uom) != str(new_base_uom):
            compatible = UomQuantityService(self.ds).is_compatible(
                item_id, sales_uom, new_base_uom)
            if compatible is False:
                raise UomConversionGuardError(
                    '物料销售单位与基本单位不可换算',
                    field_name='销售单位',
                    rule='sales_uom_incompatible_with_base')

        # [SCM P1 2026-12-19] D11：采购单位变更基本单位后同样须可换算
        purchase_uom = item.get('purchase_uom_id')
        if purchase_uom is not None and str(purchase_uom) != str(new_base_uom):
            compatible = UomQuantityService(self.ds).is_compatible(
                item_id, purchase_uom, new_base_uom)
            if compatible is False:
                raise UomConversionGuardError(
                    '物料采购单位与基本单位不可换算',
                    field_name='采购单位',
                    rule='purchase_uom_incompatible_with_base')

    def validate_item_sales_uom(self, item_id: Any, sales_uom: Any,
                                base_uom: Any = None) -> None:
        """物料写入 `sales_uom` 前校验 V-SU-1。

        `sales_uom` 为空或等于基本单位时通过；否则必须可换算到基本单位。
        创建时可传 `item_id=None`（此时仅做组内换算判定）。
        查询失败 / 数据不足（`is_compatible` 返回 None）放行。
        """
        if sales_uom is None:
            return
        if base_uom is None and item_id is not None:
            item = self._fetch_item(item_id)
            if item is None:
                return
            base_uom = item.get('base_uom')
        if base_uom is None or str(sales_uom) == str(base_uom):
            return
        compatible = UomQuantityService(self.ds).is_compatible(
            item_id, sales_uom, base_uom)
        if compatible is False:
            raise UomConversionGuardError(
                '物料销售单位与基本单位不可换算',
                field_name='销售单位', rule='sales_uom_incompatible')

    def validate_item_purchase_uom(self, item_id: Any, purchase_uom_id: Any,
                                   base_uom: Any = None) -> None:
        """物料写入 `purchase_uom_id` 前校验（D11 / SS-09，与 sales_uom 对称）。

        `purchase_uom_id` 为空或等于基本单位时通过；否则必须可换算到基本单位
        （复用 `UomQuantityService.is_compatible`，不新建第二套换算逻辑）。
        创建时可传 `item_id=None`（此时仅做组内换算判定）。
        查询失败 / 数据不足（`is_compatible` 返回 None）放行。
        """
        if purchase_uom_id is None:
            return
        if base_uom is None and item_id is not None:
            item = self._fetch_item(item_id)
            if item is None:
                return
            base_uom = item.get('base_uom')
        if base_uom is None or str(purchase_uom_id) == str(base_uom):
            return
        compatible = UomQuantityService(self.ds).is_compatible(
            item_id, purchase_uom_id, base_uom)
        if compatible is False:
            raise UomConversionGuardError(
                '物料采购单位与基本单位不可换算',
                field_name='采购单位', rule='purchase_uom_incompatible')

    def validate_item_immutable_fields(self, item_id: Any,
                                       changes: Dict[str, Any]) -> None:
        """商品已签发且已有交易时，冻结项不可直改（spec §7.1 / I-03 / I-04）。

        冻结项：`code` / `item_type` / `base_uom` / `is_weighted`（`freeze_on_issue`
        只是声明，平台无运行时消费，故在此落守卫）。仅当更新入参含该字段且值确有
        变化时才判定；存在过账库存事务或非零库存 ⇒ 拒绝并指引 change_request。
        未签发（draft）不受限；查询失败 / 行取不到一律 fail-open。
        """
        if item_id is None or not isinstance(changes, dict):
            return
        candidates = [(field, label) for field, label in _IMMUTABLE_ITEM_FIELDS
                      if field in changes]
        if not candidates:
            return
        item = self._fetch_item(item_id)
        if item is None or str(item.get('status') or '') == _UNISSUED_STATUS:
            return

        changed = [
            (field, label) for field, label in candidates
            if _normalize_field_value(item.get(field))
            != _normalize_field_value(changes.get(field))
        ]
        if not changed:
            return
        if (self._count_item_transactions(item_id) <= 0
                and self._count_item_balances(item_id) <= 0):
            return

        field, label = changed[0]
        raise UomConversionGuardError(
            f'商品「{item.get("code") or item_id}」已签发且已有过账交易/库存，'
            f'字段「{label}」不可直接修改；请通过变更单（change_request）审批，'
            '审批通过后只对新交易生效',
            field_name=label, rule=_ITEM_IMMUTABLE_RULE)

    def validate_uom_update(self, uom_id: Any, new_status: Any) -> None:
        """单位更新前校验 V8 / V14：被引用的单位禁止停用。"""
        if uom_id is None or new_status != 'inactive':
            return
        uom = self._fetch_uom(uom_id)
        if uom is not None and uom.get('status') == 'inactive':
            return  # 已是停用态，重复提交不拦

        item_count = self._count_by_uom(uom_id)
        if item_count:
            raise UomConversionGuardError(
                f'该单位被 {item_count} 条物料换算引用，请先清理换算记录后再停用',
                field_name='状态', rule='uom_referenced')

        group_conv_count = self._count_group_conv_by_uom(uom_id)
        if group_conv_count:
            raise UomConversionGuardError(
                f'该单位被 {group_conv_count} 条组内换算引用，请先清理换算记录后再停用',
                field_name='状态', rule='uom_referenced')

        base_count = self._count_group_by_base(uom_id)
        if base_count:
            raise UomConversionGuardError(
                f'该单位是 {base_count} 个计量单位组的基本单位，请先更换组基本单位后再停用',
                field_name='状态', rule='uom_is_group_base')

    def validate_uom_group_change(self, uom_id: Any, new_group_id: Any) -> None:
        """单位更新前校验 V13：已有组内换算的单位禁止改组。"""
        if uom_id is None or new_group_id is None:
            return
        uom = self._fetch_uom(uom_id)
        if uom is None:
            return
        old_group_id = uom.get('uom_group_id')
        if old_group_id is not None and str(old_group_id) == str(new_group_id):
            return
        count = self._count_group_conv_by_uom(uom_id)
        if count:
            raise UomConversionGuardError(
                f'该单位已维护 {count} 条组内换算，变更所属组会使换算失效，请先清理换算记录',
                field_name='计量单位组', rule='uom_group_locked')

    def validate_group_update(self, group_id: Any, new_base_uom: Any) -> None:
        """组更新前校验 V11 / V12：基本单位变更的锁定与有效性。"""
        if group_id is None:
            return
        group = self._fetch_group(group_id)
        if group is None:
            return
        old_base = group.get('base_uom_id')
        if old_base is None and new_base_uom is None:
            return  # 未变更（均为空）
        if old_base is not None and new_base_uom is not None \
                and str(old_base) == str(new_base_uom):
            return  # 未变更

        if new_base_uom is not None:
            uom = self._fetch_uom(new_base_uom)
            if uom is not None:
                # V12：基本单位必须属于本组且启用
                uom_group_id = uom.get('uom_group_id')
                if uom_group_id is None or str(uom_group_id) != str(group_id):
                    raise UomConversionGuardError(
                        '基本单位必须属于本计量单位组',
                        field_name='基本单位', rule='base_uom_group_mismatch')
                if uom.get('status') != 'active':
                    name = uom.get('name') or new_base_uom
                    raise UomConversionGuardError(
                        f'计量单位「{name}」已停用，不能设为组基本单位',
                        field_name='基本单位', rule='base_uom_inactive')

        # V11：已有组内换算时，基本单位（含清空）一律锁定
        count = self._count_group_conv_by_group(group_id)
        if count:
            raise UomConversionGuardError(
                f'该组已维护 {count} 条组内换算，变更基本单位会使全部换算失效，请先清理换算记录',
                field_name='基本单位', rule='base_uom_locked')

    # ---------- 公开入口：商品主数据不变量 ----------

    def validate_item_master_fields(self, item_id: Any, changes: Dict[str, Any],
                                    old_data: Optional[Dict[str, Any]] = None) -> None:
        """商品主数据不变量守卫（spec §5.2 I-01 / I-02 / I-10 / I-30）。

        - I-01：`is_weighted=true` ⇒ 基本单位 `decimal_places ≥ 1`、
          `serial_tracked=false`、`structure_role='none'`；
        - I-02：`near_expiry_days` / `min_remaining_shelf_life_days` 仅在
          `shelf_life_days` 非空（或 `batch_tracked=true`）时可填，且
          `near < shelf`、`min_remaining ≤ shelf`；
        - I-10：`sales_uom` 非空且不等于基本单位时，其换算行必须
          `is_sales_uom=true`（换算行不存在时交由 V-SU-1 判定）；
        - I-30：同 `style_code` 的 `item_group_id` / `base_uom` 必须一致。

        `changes` 为本次写入的字段；`old_data` 为更新前的行，用于补齐未提交字段。
        只对本次涉及的字段分组做查询与判定；查询失败 / 数据缺失一律 fail-open。
        """
        if not isinstance(changes, dict):
            return
        merged: Dict[str, Any] = dict(old_data or {})
        if item_id is not None:
            current = self._fetch_item(item_id)
            if current:
                merged.update(current)
        merged.update(changes)

        if any(field in changes for field in _WEIGHTED_FIELDS):
            self._validate_weighted_fields(merged)
        if any(field in changes for field in _EXPIRY_FIELDS):
            self._validate_expiry_fields(merged)
        if any(field in changes for field in _STYLE_FIELDS):
            self._validate_style_consistency(item_id, merged)
        if changes.get('sales_uom') not in (None, ''):
            self._validate_sales_uom_declared(item_id, merged)

    def _validate_weighted_fields(self, merged: Dict[str, Any]) -> None:
        """I-01：称重商品必须是小数单位、不序列号管理、不充当结构模型。"""
        if not as_bool(merged.get('is_weighted')):
            return
        base_uom = merged.get('base_uom')
        if base_uom not in (None, ''):
            places = self._fetch_uom_decimal_places(base_uom)
            if places is not None and places < 1:
                raise UomConversionGuardError(
                    '称重商品的基本单位必须支持小数（小数位 ≥ 1），'
                    '当前单位只能表达整数数量',
                    field_name='基本单位', rule='weighted_uom_precision')
        if as_bool(merged.get('serial_tracked')):
            raise UomConversionGuardError(
                '称重商品不允许启用序列号管理（称重数量无法按件编号）',
                field_name='序列号管理', rule='weighted_serial_tracking')
        role = merged.get('structure_role')
        if role not in (None, '', 'none'):
            raise UomConversionGuardError(
                f'称重商品的结构角色必须为「标准件」（none），当前为 {role}',
                field_name='结构角色', rule='weighted_structure_role')

    def _validate_expiry_fields(self, merged: Dict[str, Any]) -> None:
        """I-02：临期 / 最小剩余保质期阈值的字段级前提与大小关系。"""
        shelf = _to_number(merged.get('shelf_life_days'))
        batch_tracked = as_bool(merged.get('batch_tracked'))
        near = _to_number(merged.get('near_expiry_days'))
        min_remaining = _to_number(merged.get('min_remaining_shelf_life_days'))

        if near is not None:
            if shelf is None and not batch_tracked:
                raise UomConversionGuardError(
                    '未维护保质期天数（且未启用批次管理）时不能设置临期天数',
                    field_name='临期天数', rule='near_expiry_requires_shelf_life')
            if shelf is not None and near >= shelf:
                raise UomConversionGuardError(
                    f'临期天数（{near:g}）必须小于保质期天数（{shelf:g}）',
                    field_name='临期天数', rule='near_expiry_exceeds_shelf_life')

        if min_remaining is not None:
            if shelf is None and not batch_tracked:
                raise UomConversionGuardError(
                    '未维护保质期天数（且未启用批次管理）时不能设置最小剩余保质期',
                    field_name='最小剩余保质期',
                    rule='min_remaining_requires_shelf_life')
            if shelf is not None and min_remaining > shelf:
                raise UomConversionGuardError(
                    f'最小剩余保质期（{min_remaining:g}）不能大于保质期天数（{shelf:g}）',
                    field_name='最小剩余保质期',
                    rule='min_remaining_exceeds_shelf_life')

    def _validate_style_consistency(self, item_id: Any,
                                    merged: Dict[str, Any]) -> None:
        """I-30：同 `style_code` 下 `item_group_id` / `base_uom` 必须一致。"""
        style_code = str(merged.get('style_code') or '').strip()
        if not style_code:
            return
        peers = self._fetch_style_peers(style_code, exclude_id=item_id)
        if not peers:
            return  # 无同款 / 查询失败 → fail-open
        item_group_id = merged.get('item_group_id')
        base_uom = merged.get('base_uom')
        for peer in peers:
            peer_group = peer.get('item_group_id')
            if (item_group_id not in (None, '') and peer_group not in (None, '')
                    and str(peer_group) != str(item_group_id)):
                raise UomConversionGuardError(
                    f'同款式「{style_code}」的商品必须属于同一商品分类'
                    f'（已有分类 {peer_group}，本次为 {item_group_id}）',
                    field_name='商品分类', rule='style_group_mismatch')
            peer_base = peer.get('base_uom')
            if (base_uom not in (None, '') and peer_base not in (None, '')
                    and str(peer_base) != str(base_uom)):
                raise UomConversionGuardError(
                    f'同款式「{style_code}」的商品必须使用同一基本单位'
                    f'（已有 {peer_base}，本次为 {base_uom}）',
                    field_name='基本单位', rule='style_base_uom_mismatch')

    def _validate_sales_uom_declared(self, item_id: Any,
                                     merged: Dict[str, Any]) -> None:
        """I-10：非基本单位的 `sales_uom` 必须指向 `is_sales_uom=true` 的换算行。"""
        sales_uom = merged.get('sales_uom')
        base_uom = merged.get('base_uom')
        if item_id is None or sales_uom in (None, '') or base_uom in (None, ''):
            return
        if str(sales_uom) == str(base_uom):
            return
        row = self._fetch_conversion_sales_flag(item_id, sales_uom)
        if not row or row.get('is_sales_uom') is None:
            return  # 行 / 列取不到 → fail-open，交由 V-SU-1 判定可换算性
        if not as_bool(row.get('is_sales_uom')):
            raise UomConversionGuardError(
                '销售单位必须在单位换算行上标记「可销售单位」（is_sales_uom=true）',
                field_name='销售单位', rule='sales_uom_flag_required')

    # ---------- 查询（可覆写，便于单测注入）----------

    def _tenant_scoped_one(self, sql: str, params: list) -> Optional[Dict[str, Any]]:
        try:
            rows = tenant_scoped_query(self.ds, sql, params)
        except Exception as e:  # [B1-5a] 查询失败 → fail-closed（阻断写入）
            logger.error(f'[uom_conversion_guard] 查询失败: {e}')
            raise UomConversionGuardError(
                '主数据校验暂不可用，已阻断写入',
                rule='MASTER_DATA_GUARD_UNAVAILABLE') from e
        return rows[0] if rows else None

    def _tenant_scoped_rows(self, sql: str, params: list) -> Optional[list]:
        """多行查询；[B1-5a] 查询失败 → fail-closed（抛 UomConversionGuardError）。"""
        try:
            return tenant_scoped_query(self.ds, sql, params)
        except Exception as e:
            logger.error(f'[uom_conversion_guard] 查询失败: {e}')
            raise UomConversionGuardError(
                '主数据校验暂不可用，已阻断写入',
                rule='MASTER_DATA_GUARD_UNAVAILABLE') from e

    def _fetch_item_conversions(self, item_id: Any) -> Optional[list]:
        """该物料的全部换算行（`level_no` / `factor` 用于层级校验）。"""
        return self._tenant_scoped_rows(
            f"SELECT id, level_no, factor FROM {self.ITEM_CONV_TABLE}"
            " WHERE item_id = ? AND tenant_id = ?",
            [item_id, int(current_tenant_id())])

    def _fetch_item(self, item_id: Any) -> Optional[Dict[str, Any]]:
        return self._tenant_scoped_one(
            "SELECT id, code, item_type, base_uom, sales_uom, purchase_uom_id,"
            " is_weighted, status,"
            " item_group_id, shelf_life_days, batch_tracked, serial_tracked,"
            " structure_role, style_code, near_expiry_days,"
            f" min_remaining_shelf_life_days FROM {self.ITEM_TABLE} WHERE id = ?",
            [item_id])

    def _fetch_uom_decimal_places(self, uom_id: Any) -> Optional[int]:
        """单位的小数位数（I-01 称重前提）；取不到返回 None（fail-open）。"""
        row = self._tenant_scoped_one(
            f"SELECT id, decimal_places FROM {self.UOM_TABLE} WHERE id = ?",
            [uom_id])
        if not row:
            return None
        try:
            return int(row.get('decimal_places'))
        except (TypeError, ValueError):
            return None

    def _fetch_style_peers(self, style_code: str,
                           exclude_id: Any = None) -> Optional[list]:
        """同 `style_code` 的其他商品（I-30 一致性比对）；取不到返回 None。"""
        sql = (f"SELECT id, item_group_id, base_uom FROM {self.ITEM_TABLE}"
               " WHERE style_code = ? AND tenant_id = ?")
        params: list = [style_code, int(current_tenant_id())]
        if exclude_id is not None:
            sql += " AND id <> ?"
            params.append(exclude_id)
        return self._tenant_scoped_rows(sql, params)

    def _fetch_conversion_sales_flag(self, item_id: Any,
                                     uom_id: Any) -> Optional[Dict[str, Any]]:
        """该商品指定单位的换算行（I-10 只需 `is_sales_uom`）。"""
        return self._tenant_scoped_one(
            f"SELECT id, is_sales_uom FROM {self.ITEM_CONV_TABLE}"
            " WHERE item_id = ? AND uom_id = ? AND tenant_id = ?",
            [item_id, uom_id, int(current_tenant_id())])

    def _fetch_uom(self, uom_id: Any) -> Optional[Dict[str, Any]]:
        return self._tenant_scoped_one(
            f"SELECT id, name, status, uom_group_id FROM {self.UOM_TABLE} WHERE id = ?",
            [uom_id])

    def _fetch_group(self, group_id: Any) -> Optional[Dict[str, Any]]:
        return self._tenant_scoped_one(
            f"SELECT id, name, base_uom_id, status FROM {self.GROUP_TABLE} WHERE id = ?",
            [group_id])

    def _count_by_item(self, item_id: Any) -> int:
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.ITEM_CONV_TABLE} WHERE item_id = ?",
            [item_id])

    def _count_by_uom(self, uom_id: Any) -> int:
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.ITEM_CONV_TABLE} WHERE uom_id = ?",
            [uom_id])

    def _count_group_conv_by_uom(self, uom_id: Any) -> int:
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.GROUP_CONV_TABLE} WHERE uom_id = ?",
            [uom_id])

    def _count_group_conv_by_group(self, group_id: Any) -> int:
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.GROUP_CONV_TABLE} WHERE uom_group_id = ?",
            [group_id])

    def _count_group_by_base(self, uom_id: Any) -> int:
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.GROUP_TABLE} WHERE base_uom_id = ?",
            [uom_id])

    def _count_item_transactions(self, item_id: Any) -> int:
        """该商品的过账库存事务条数（台账 append-only，存在行即已过账）。"""
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.INVENTORY_TX_TABLE}"
            " WHERE item_id = ? AND tenant_id = ?",
            [item_id, int(current_tenant_id())])

    def _count_item_balances(self, item_id: Any) -> int:
        """该商品非零库存余额行数（与 I-03 的「已有非零库存」同口径）。"""
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.INVENTORY_BALANCE_TABLE}"
            " WHERE item_id = ? AND qty_on_hand != 0 AND tenant_id = ?",
            [item_id, int(current_tenant_id())])

    def _count_uom_transactions(self, item_id: Any, uom_id: Any) -> int:
        """该「商品 + 单位」的过账库存事务条数（I-13 口径①②的基础）。"""
        return self._count(
            f"SELECT COUNT(*) AS cnt FROM {self.INVENTORY_TX_TABLE}"
            " WHERE item_id = ? AND uom_id = ? AND tenant_id = ?",
            [item_id, uom_id, int(current_tenant_id())])

    def _count_supplier_item_info_refs(self, item_id: Any, uom_id: Any) -> int:
        """供应商物料信息记录对该「商品 + 单位」的采购单位引用数（D11）。

        表缺失 / 查询失败按 0 计（fail-open，不阻断旧库/旧测试夹具的删除路径）。
        """
        rows = self._tenant_scoped_rows(
            "SELECT COUNT(*) AS cnt FROM supplier_item_infos"
            " WHERE item_id = ? AND purchase_uom_id = ?",
            [item_id, uom_id])
        if not rows:
            return 0
        try:
            return int(rows[0].get('cnt') or 0)
        except (TypeError, ValueError):
            return 0

    def _count_open_document_refs(self, item_id: Any, uom_id: Any) -> int:
        """未结单据行引用数（I-13 口径③）；表缺失 / 查询失败按 0 计（fail-open）。"""
        total = 0
        for table, condition in _OPEN_DOC_UOM_REFS:
            rows = self._tenant_scoped_rows(
                f"SELECT COUNT(*) AS cnt FROM {table}"
                f" WHERE item_id = ? AND uom_id = ? AND {condition}",
                [item_id, uom_id])
            if not rows:
                continue
            try:
                total += int(rows[0].get('cnt') or 0)
            except (TypeError, ValueError):
                continue
        return total

    def _count(self, sql: str, params: list) -> int:
        row = self._tenant_scoped_one(sql, params)
        if not row:
            return 0
        try:
            return int(row.get('cnt') or 0)
        except (TypeError, ValueError):
            return 0

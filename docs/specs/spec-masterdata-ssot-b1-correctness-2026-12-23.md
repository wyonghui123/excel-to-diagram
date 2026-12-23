# 主数据单一事实修复（B1 正确性批次）

> 状态：已细化，待实施（2026-12-23）
> 范围：汇率/税率取数单一实现、合并 fail-closed、查重/外部身份/业务键唯一校验租户化、租户守卫 fail-open 收紧
> 上游：2026-12-23 全盘主数据 SSOT 审视（四路只读审计 + 门禁工具实跑，未改代码）
> 相关规范：
> - `spec-masterdata-enterprise-followup-2026-12-18.md`（S1–S22 单一事实裁定）
> - `spec-master-data-governance-2026-11-22.md`（MDM-P0：uid / business_key / collab_identity_alias / DQ）
> - `spec-tenant-model-2026-11-17/spec.md`（租户模型与 fail-open 降级）
> - `spec-scm-sales-master-data-2026-12-19.md` §5.7（`purchase_pricing_determinations` 租户化 P2）

---

## 0. 实现契约摘要（≤50 行）

```text
1. 本批 0 迁移、0 新表、0 新列；只改 core / services / api / schema 声明 / generated 清单 / tests / docs。
2. 汇率：唯一取数实现 meta/core/currency_convert.py（新增 resolve_rate_detail，resolve_rate 保留为兼容包装）。
   - 参数 rate_types（有序回退链，默认 ('spot',)）、allow_inverse（默认 True）、rate_date（默认今天）
   - 租户一律 apply_tenant_scope(table='currency_rates')，禁止手写 tenant_id = ?
   - 排序统一 valid_from DESC, id DESC；倒数 = 1/rate 保留 10 位 ROUND_HALF_UP
   - 无记录返回 None；查询/租户异常上抛，不得伪装成「无汇率」
3. 税率：新增唯一解析器 meta/core/tax_rate_resolver.py。
   - 语义 = tax_rate schema 声明：effective_from <= on_date AND (effective_to IS NULL OR on_date < effective_to)
   - ORDER BY effective_from DESC, id DESC；租户 apply_tenant_scope(table='tax_rates')
   - 提供纯函数 is_effective / ranges_overlap 供守卫复用；无记录返回 None；异常上抛
4. 合并（master_data_merge）：
   - _tenant_scoped 去 except 回退；异常上抛 → 事务回滚（fail-closed）
   - _ensure_same_tenant：表有 tenant 列且任一侧 None → 409 MERGE_TENANT_UNRESOLVED；不等 → 403（既有）
   - 合并对象白名单仅 party（含 person 子集）；其它（含 item）→ 409 MERGE_OBJECT_UNSUPPORTED
   - 不新增 merged_into_party_id 列；删除 _record_merged_into 死分支；响应键 merged_into_recorded 保留恒 False
   - _write_audit_merge 用 tenant_insert_parts(ds,'audit_logs') 盖章（audit_logs 是租户表）
   - unmerge 契约不变：已迁移引用不回滚（仅租户作用域改为 fail-closed）
5. 查重/身份/业务键唯一校验：
   - master_data.check_duplicates：查询加 tenant_condition；异常/无 ds → 抛 DuplicateCheckError；
     API duplicate-check 捕获 → 503 DUPLICATE_CHECK_UNAVAILABLE（不再返回 decision='clear'）
   - collab_identity 全部读写（resolve/get_active_or_latest/list/retire/write 去重）加
     apply_tenant_scope(table='collab_identity_alias')；写路径缺盖章则补 tenant_insert_parts
   - action_executor._validate_business_key_uniqueness：WHERE 加 tenant_condition；删除 except: pass
6. 租户守卫 fail-closed：
   - tax_guard / currency_rate_guard / uom_conversion_guard 查询异常不再返回 None/[] 放行，
     改为按各守卫既有违规结构返回阻断错误，错误码 MASTER_DATA_GUARD_UNAVAILABLE
   - purchase_pricing_determinations：schema 显式 tenancy: exempt + tenancy_reason（v179 无 tenant_id，
     租户化 P2）→ 重生成 tenant_tables_generated.py；与 tenancy.PLATFORM_TABLES 口径对齐
   - has_tenant_column 探针语义不变（兼容桩/旧库），新增门禁测试防静默 fail-open
7. 新增错误码（error_codes.py + error_fix_hints.py 同步）：
   MERGE_OBJECT_UNSUPPORTED / MERGE_TENANT_UNRESOLVED / DUPLICATE_CHECK_UNAVAILABLE /
   MASTER_DATA_GUARD_UNAVAILABLE
8. 测试：新增 4 个 SSOT 测试文件 + 更新受影响既有测试（金额边界日/合并/守卫/查重/身份）。
9. 非目标（B2/B3/B4）：写路径收口与事件、治理元数据与门禁、结构债（见 §9）。
```

---

## 1. 问题基线（审计取证，2026-12-23）

| 主题 | 现状 | 证据 |
|---|---|---|
| 汇率取数 | 5 套独立实现：租户/rate_type/排序/倒数/异常语义各不相同；`expense_common` 无租户、无 rate_type 过滤；`currency_convert.resolve_rate` 实际无调用方（仅注释声称唯一） | `meta/core/currency_convert.py:76-84`、`meta/services/sales_order_pricing_service.py:396-404`、`meta/services/rebate_volume_service.py:309-329`、`meta/services/expense_common.py:97-102`、`meta/services/customer_credit/exposure_service.py:508-510` |
| 税率有效期 | 同一 `tax_rate` 三种端点语义：金额半开 `[from,to)`、供应商奖励含截止日（`effective_to >=`）、返利结算忽略 `effective_to`；金额取数异常吞成 None | `meta/core/amount_writer.py:339-345`、`meta/services/supplier_award_service.py:124-130`、`meta/services/rebate_settlement_service.py:642-645`、`meta/schemas/tax_rate.yaml` |
| 合并 | `_tenant_scoped` 异常吞掉回退裸 SQL；`_ensure_same_tenant` 任一侧 None 放行；item 合并零引用迁移（子表留在 inactive 源）；`_record_merged_into` 依赖不存在列；审计 INSERT 缺 `tenant_id` | `meta/core/master_data_merge.py:39-50,141-144,177-181,189-209,250-260,737-747` |
| 查重/身份/唯一键 | `check_duplicates` 无租户、异常返回 `[]`；`collab_identity` 全部查询无租户；`_validate_business_key_uniqueness` 无租户且 `except: pass` | `meta/core/master_data.py:93-158`、`meta/core/collab_identity.py:85-153`、`meta/core/action_executor.py:709-764` |
| 租户守卫 | 三个守卫查询异常 fail-open；`purchase_pricing_determinations` 同时在 generated 租户表与手写平台表 | `meta/services/tax_guard_service.py:145-170`、`meta/services/currency_rate_guard_service.py:91-98`、`meta/services/uom_conversion_guard_service.py:640-655`、`meta/core/tenant_tables_generated.py:397`、`meta/core/tenancy.py:44-46` |

---

## 2. B1-1 汇率解析单一实现

### 2.1 单一事实裁定

`currency_rates` 的**取数语义**唯一实现 = `meta/core/currency_convert.py`。业务服务只调用解析器，禁止再写 `FROM currency_rates` 的换算 SQL（写前守卫 `currency_rate_guard_service` 的校验查询除外）。

### 2.2 解析器契约

```python
# meta/core/currency_convert.py
DEFAULT_RATE_TYPES = ("spot",)

def resolve_rate_detail(
    data_source, from_currency_id, to_currency_id, rate_date=None, *,
    rate_types=DEFAULT_RATE_TYPES, tenant_id=None, allow_inverse=True,
) -> Optional[dict]:
    """返回 {'rate': Decimal, 'rate_type': str, 'valid_from': str, 'row_id': int,
             'direction': 'same'|'direct'|'inverse'}；无记录返回 None。"""

def resolve_rate(...)  # 兼容包装：rate_types=('spot',), allow_inverse=False，行为与现网一致
```

规则：

| # | 规则 |
|---|---|
| 1 | 同币种直接返回 `rate=1, direction='same'`，不查库 |
| 2 | `rate_date` 缺省 = 今天（沿用现状） |
| 3 | 租户：`apply_tenant_scope(sql, params, table='currency_rates', data_source=data_source)`，禁止手写 `tenant_id = ?`；异常上抛 |
| 4 | 按 `rate_types` 顺序回退：对每个 type 先查 direct（`currency_id=from AND to_currency_id=to`），未命中且 `allow_inverse` 再查 reverse（`currency_id=to AND to_currency_id=from`），命中即返回并停止后续 type |
| 5 | 排序统一 `ORDER BY valid_from DESC, id DESC LIMIT 1`（同日多行取最大 id） |
| 6 | 倒数统一 `Decimal(1) / Decimal(raw)`，`quantize(Decimal('0.0000000001'), ROUND_HALF_UP)` |
| 7 | 仅「查无记录」返回 None；数据库/租户异常原样上抛 |

### 2.3 调用方收口（5 处 → 1 处）

| 调用方 | 收口后参数 | 行为变化 |
|---|---|---|
| `sales_order_pricing_service._resolve_exchange_rate` | `rate_types=('spot',), allow_inverse=True` | 新增反向汇率回退（原无）；缺汇率仍走既有错误码 |
| `rebate_volume_service._rate_on` | `rate_types=('corporate','spot'), allow_inverse=True` | 补 `id DESC` 同日决胜；其余不变 |
| `expense_common.fx_rate` | `rate_types=('spot',), allow_inverse=True` | **修复**：补租户过滤、补 rate_type 约束；仅捕获 `CurrencyRateMissing` 返回 None，其它异常上抛 |
| `customer_credit/exposure_service` | `rate_types=(ctx_rate_type or 'spot',), allow_inverse=True` | 语义不变，改委托解析器（去掉自写子查询） |
| `currency_convert.resolve_rate`（既有调用方） | 兼容包装 `allow_inverse=False` | 不变 |

### 2.4 测试

新增 `meta/tests/core/test_fx_resolver_ssot.py`：
- 同币种短路；direct；inverse（含 10 位量化）；同日多行取 id 最大；`valid_from` 未来不命中；
- `rate_types=('corporate','spot')`：corporate 有则命中，无则回退 spot；
- 租户隔离：租户 2 的汇率对租户 1 不可见（同库双租户）；
- 无记录返回 None；异常（桩 ds 抛错）向上抛；
- 断言：`meta/services/**` 中除 `currency_rate_guard_service.py` 外不再出现 `FROM currency_rates`。

---

## 3. B1-2 税率解析单一实现（半开区间）

### 3.1 单一事实裁定

- 有效期语义真源 = `meta/schemas/tax_rate.yaml` 的声明：**半开区间 `[effective_from, effective_to)`**，`effective_to IS NULL` 表示长期有效。
- 解析唯一实现 = 新增 `meta/core/tax_rate_resolver.py`；业务服务禁止再写 `FROM tax_rates` 取数 SQL（守卫重叠校验除外）。

### 3.2 解析器契约

```python
# meta/core/tax_rate_resolver.py
def resolve_tax_rate(data_source, tax_code_id, on_date=None, *, tenant_id=None) -> Optional[dict]:
    """返回 {'id', 'rate_percent', 'effective_from', 'effective_to'}；无命中返回 None。"""

def is_effective(row: dict, on_date: str) -> bool: ...          # 纯函数：半开判定
def ranges_overlap(a_from, a_to, b_from, b_to) -> bool: ...     # 纯函数：[from, to) 重叠
```

规则：

| # | 规则 |
|---|---|
| 1 | 条件：`effective_from <= on_date AND (effective_to IS NULL OR on_date < effective_to)` |
| 2 | 排序：`ORDER BY effective_from DESC, id DESC LIMIT 1` |
| 3 | 租户：`apply_tenant_scope(..., table='tax_rates', data_source=data_source)`；禁止手写 `tenant_id = ?` |
| 4 | 无命中返回 None；数据库/租户异常上抛（不得静默按 0 税） |

### 3.3 调用方收口（4 处）

| 调用方 | 改动 | 行为变化 |
|---|---|---|
| `amount_writer._lookup_rate_percent` | 委托解析器；去掉 `except Exception → None` | 异常不再被当作「无税率」 |
| `supplier_award_service._resolve_tax_rate` | 委托解析器；去掉手写 `tenant_id = ?` 与 `effective_to >=` | **修复**：`effective_to` 当天不再命中旧税率（半开） |
| `rebate_settlement_service._tax_defaults` | 委托解析器 | **修复**：补 `effective_to` 上界（原忽略，过期税率仍命中） |
| `tax_guard_service`（重叠/边界校验） | 复用 `is_effective` / `ranges_overlap` | 校验项集合不变，只统一端点判定 |

### 3.4 测试

新增 `meta/tests/core/test_tax_rate_resolver_ssot.py`：
- `effective_from` 当天命中、`effective_to` 当天**不**命中（半开）、`effective_to IS NULL` 长期命中；
- 多行重叠取 `effective_from` 最大，同日取 id 最大；
- 租户隔离；无命中 None；异常上抛；
- `ranges_overlap` 边界：`[1/1, 2/1)` 与 `[2/1, 3/1)` 不重叠，`[1/1, 2/1]` 输入按半开处理。
- 更新 `supplier_award` / `rebate_settlement` / `amount_writer` 既有测试中依赖旧端点语义的用例，并各补一条「边界日」回归。

---

## 4. B1-3 合并 fail-closed 与引用边界

| ID | 改动 | 说明 |
|---|---|---|
| B1-3a | `_tenant_scoped` 删除 `except Exception` 回退原 SQL；统一经 `apply_tenant_scope(..., data_source=ds)`，异常上抛 | `_load_row` / `_migrate_party_references` / `_verify_merge_consistency` / `_write_audit_merge` / unmerge 全部覆盖 |
| B1-3b | `_ensure_same_tenant`：`has_tenant_column(ds, table)` 为真时，任一侧 `tenant_id is None` → 409 `MERGE_TENANT_UNRESOLVED`；两侧有值且不等 → 403（既有）；表无 tenant 列（旧库/桩）→ 维持放行 | 不再「任一侧 None 即放行」 |
| B1-3c | `validate_merge` 对象白名单 = `party`（含 `person` 子集）；其它对象（尤其 `item`）→ 409 `MERGE_OBJECT_UNSUPPORTED` | item 合并零引用迁移，先禁用；B4 补 item 迁移后再开放 |
| B1-3d | 不新增 `merged_into_party_id` 列（归并关系唯一载体 = `collab_identity_alias`）；删除 `_record_merged_into` 与调用；响应键 `merged_into_recorded` 保留恒 `False` | 去掉死分支，DTO 契约不破坏 |
| B1-3e | `_write_audit_merge` INSERT 用 `tenant_insert_parts(ds, 'audit_logs')` 盖章 | `audit_logs` 是租户表（`tenant_tables_generated.py:48`），原实现跨租户落到默认租户，且 `_verify_merge_consistency` 审计校验在非 1 租户必失败 |
| B1-3f | unmerge 契约不变（已迁移引用不回滚，仅恢复状态与别名）；租户作用域随 B1-3a fail-closed | 在模块 docstring 显式标注该边界 |

测试（`meta/tests/core/test_master_data_merge.py` 扩展）：
- 双租户库：A 租户 party 不可被 B 租户合并（404/403），`_tenant_scoped` 异常场景合并整体回滚；
- `tenant_id` 为 NULL（列存在）→ 409 `MERGE_TENANT_UNRESOLVED`；无 tenant 列（桩库）→ 行为不变；
- `item` 合并 → 409 `MERGE_OBJECT_UNSUPPORTED`；既有 item 合并用例同步改为断言拒绝；
- 租户 2 下 party 合并：审计行 `tenant_id=2`，`_verify_merge_consistency` 通过。

---

## 5. B1-4 查重 / 外部身份 / 业务键唯一校验：租户 + fail-closed

| 目标 | 改动 | 失败语义 |
|---|---|---|
| `meta/core/master_data.py` `check_duplicates` / `_query_by_group` | 查询追加 `tenant_condition(meta_obj.table_name, data_source)`；删除 `except Exception: return []`；`data_source is None` 不再返回 `decision='clear'` | 抛 `DuplicateCheckError`（保留原始异常为 `__cause__`） |
| `meta/api/bo/actions.py` duplicate-check 路由 | 捕获 `DuplicateCheckError` → 503 + `DUPLICATE_CHECK_UNAVAILABLE` | 不静默返回「无重复」 |
| `meta/core/collab_identity.py` | `resolve_uid_alias` / `get_active_or_latest_uid_alias` / `list_uid_aliases` / `retire_uid_alias` / `write_uid_alias` 的去重查询统一 `apply_tenant_scope(..., table=TABLE, data_source=ds)`；`TABLE='collab_identity_alias'`（租户表，`tenant_tables_generated.py:104`）；写路径缺盖章处补 `tenant_insert_parts` | 异常上抛 |
| `meta/core/action_executor.py` `_validate_business_key_uniqueness` | 唯一性 SQL 追加 `tenant_condition(meta_object.table_name, self.ds)`；删除 `except Exception: pass` | 异常上抛 → 保存失败（不再跳过唯一校验） |

测试：
- 新增 `meta/tests/core/test_master_data_tenant_isolation.py`：租户 A/B 同名 party、同业务键 item 互不可见；查重跨租户不命中；`check_duplicates` 在 ds 异常时抛 `DuplicateCheckError`，API 返回 503；
- `collab_identity`：A 租户写入 `uid_alias`，B 租户 `resolve_uid_alias` 返回 None；同租户正常解析；
- `action_executor`：跨租户同业务键可保存；查询异常时保存被阻断。

---

## 6. B1-5 租户守卫与平台表口径

| ID | 改动 | 说明 |
|---|---|---|
| B1-5a | 三守卫查询异常 fail-open → fail-closed：`tax_guard_service._one/_all/_load_tax_code`、`currency_rate_guard_service._one`、`uom_conversion_guard_service._tenant_scoped_one/_tenant_scoped_rows` | 查询失败不再返回 None/[] 放行；按各守卫既有违规结构返回阻断结果，错误码 `MASTER_DATA_GUARD_UNAVAILABLE`；调用方签名不变 |
| B1-5b | `purchase_pricing_determinations` 口径对齐：`meta/schemas/purchase_pricing_determination.yaml` 显式 `tenancy: exempt` + `tenancy_reason`（v179 历史表无 tenant_id，租户化 P2，引 `spec-scm-sales-master-data-2026-12-19.md` §5.7）；重生成 `meta/core/tenant_tables_generated.py`（移出 `SCHEMA_TENANT_TABLES` 入 `SCHEMA_EXEMPT_TABLES`）；`tenancy.PLATFORM_TABLES` 条目按 `test_tenant_classification` 约束处理 | 消除「generated=租户表 / 手写=平台表 / DDL 无 tenant_id」三方矛盾；`is_tenant_scoped` 统一为 False |
| B1-5c | `has_tenant_column` 探针语义不变（兼容桩/旧库）；新增防回归测试：真实库上 `SCHEMA_TENANT_TABLES - 已知历史无列清单` 全部 `has_tenant_column=True`，且 `reset_tenant_column_cache` 后仍成立 | 防止探针异常静默变成全局 fail-open |

测试：
- 守卫：桩 ds 抛错时三守卫均返回阻断结果（含 `MASTER_DATA_GUARD_UNAVAILABLE`），正常库不受影响；
- `test_tenant_classification.py` 通过；`tenant_tables_generated.py` 重新生成后无 diff 漂移。

---

## 7. 错误码与提示登记

| 错误码 | HTTP/出口 | 触发 | 修复提示（error_fix_hints） |
|---|---|---|---|
| `MERGE_OBJECT_UNSUPPORTED` | 409 | 非 party/person 对象调用合并 | 当前仅支持业务伙伴（party/person）合并 |
| `MERGE_TENANT_UNRESOLVED` | 409 | 租户表记录 `tenant_id` 为空 | 先补齐记录租户归属再合并 |
| `DUPLICATE_CHECK_UNAVAILABLE` | 503 | 查重查询失败/数据源不可用 | 稍后重试或联系管理员检查数据库 |
| `MASTER_DATA_GUARD_UNAVAILABLE` | 守卫既有出口 | 税率/汇率/单位守卫查询失败 | 主数据校验暂不可用，已阻断写入 |

登记位置：`meta/core/error_codes.py` + `meta/core/error_fix_hints.py`（与 Phase 0 错误码登记同模式）。

---

## 8. 实施顺序、验证与门禁

1. B1-1 → B1-2（纯新增解析器 + 调用方委托，风险最低，先落）；
2. B1-3（合并 fail-closed；注意 item 合并测试改断言）；
3. B1-4（查重/身份/唯一校验租户化）；
4. B1-5（守卫 fail-closed + 平台表口径 + 探针防回归）；
5. B1-6 收尾：错误码/提示、文档注记、全量定向测试。

验证命令（唯一测试入口，禁 pytest）：

```powershell
python d:/filework/test.py --file meta/tests/core/test_fx_resolver_ssot.py
python d:/filework/test.py --file meta/tests/core/test_tax_rate_resolver_ssot.py
python d:/filework/test.py --file meta/tests/core/test_master_data_tenant_isolation.py
python d:/filework/test.py --file meta/tests/core/test_master_data_merge.py
python d:/filework/test.py --failed        # 串行确认
```

静态门禁：`lint_tests --changed`、`check_agent_knowledge --strict`（若改规则/知识库）、`gen_specs_index`（本 spec 入库后）。

分支与提交：`agent/md-ssot`（worktree `D:/filework/md-ssot-worktree`），按 B1-1…B1-5 分 5 个 commit，全部完成后 merge 主干并做 L9 双端校验。

### 验收清单

- [ ] `meta/services/**`（除 `currency_rate_guard_service.py`）无 `FROM currency_rates`；
- [ ] `meta/**`（除 `tax_rate_resolver.py`、`tax_guard_service.py`）无 `FROM tax_rates`；
- [ ] `check_duplicates` / `collab_identity` / `_validate_business_key_uniqueness` 均有跨租户测试且无 `except ... pass/return []`；
- [ ] 合并：item 拒绝、tenant 未定拒绝、审计 tenant 正确、无 tenant 列兼容；
- [ ] 三守卫异常场景均阻断；
- [ ] `purchase_pricing_determinations` 仅出现在 `SCHEMA_EXEMPT_TABLES`；
- [ ] 4 个新错误码已登记且有 hint；
- [ ] 定向测试 + `test.py --failed` 全绿。

---

## 9. 非目标（留给 B2 / B3 / B4）

- **B2 写路径收口**：transition 发 `masterdata.changed.v1`、补齐 `change_fields`、org_adjustment / seed / offer / variant / mirror 直写收编、导入 `skip_audit`、事件载荷 `tenant_id`。
- **B3 治理元数据与门禁**：`document_type` sharing/tenancy 矛盾、MG-01/MG-02、`category=master_data` 口径、service_bindings/DQ/CDE 覆盖、断链 spec_ref、`registry --check` 入 CI。
- **B4 结构债**：`org_hierarchy` 退役、`person_profile.mobile/email` 收口、`org_legal_entity` 谓词、`sales_uom` 双声明、item 合并引用迁移、`tax_classification` 映射、`party.name` 同步、`employee` 枚举漂移、`uom` 两层换算校验、汇率/税率停用与版本列。

## 10. 风险与待决

| 风险 | 应对 |
|---|---|
| 税率半开边界修正会改变边界日金额（supplier_award / rebate_settlement） | 属口径纠错（以 schema 声明为准）；测试显式覆盖边界日；上线说明标注 |
| 汇率新增反向回退（sales_order_pricing）可能让原先报「缺汇率」的单据通过 | 与其余 4 处对齐；如产品要求销售定价禁止倒数，只改该调用方 `allow_inverse=False` |
| 守卫 fail-closed 在库结构异常时阻断写入 | 错误码 + hint 明确；回滚路径 = revert 对应 commit（无迁移，无数据不可逆） |
| item 合并被临时禁用 | 合并入口提示 `MERGE_OBJECT_UNSUPPORTED`；B4 补引用迁移后开放 |
| 待决：`expense_common` 报销汇率是否需 `corporate` 优先 | 默认 `('spot',)`；若财务确认，仅改该调用方 `rate_types=('corporate','spot')` |

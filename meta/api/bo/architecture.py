# -*- coding: utf-8 -*-
"""BO 架构预览路由（T13 拆分）。"""

from meta.api.bo.blueprints import bo_bp
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403

# ── Architecture Preview ──

@bo_bp.route('/architecture/preview', methods=['GET'])
@login_required
def get_architecture_preview():
    """架构预览聚合 API - 一次返回完整树结构数据"""
    try:
        bo = _get_bo()
        version_id = request.args.get('version_id', type=int)
        domain_ids = request.args.get('domain_ids', '')
        sub_domain_ids = request.args.get('sub_domain_ids', '')
        service_module_ids = request.args.get('service_module_ids', '')
        business_object_ids = request.args.get('business_object_ids', '')

        # 构建版本过滤条件
        version_filter = {'version_id': version_id} if version_id else {}

        # [BUG-V032 修复 2026-06-29] 循环分页拿全量, 绕过 MAX_USER_PAGE_SIZE=500 cap
        # 根因: bo.query → query_bo (line 463) 把 page_size 强制 min(_, 500),
        #       V863 有 2850 BO/5634 Rel, 单次 5000 实际被截到 500, 导致后续按 ID 过滤时大量缺失
        # 修复: 用分页循环 (每页 500), 直到 last_page < page_size 才停
        _PAGE_SIZE_INTERNAL = 500
        _MAX_PAGES = 100  # 防御死循环: 上限 50000 行
        _data_source_local = _get_data_source()

        def _fetch_all_by_version(object_type, version_filter_arg):
            """循环分页拉全量, 过滤条件 = version_filter_arg (或 page_size 内部 cap 500)"""
            from meta.core.query_builder import QueryBuilder
            from meta.core.models import registry
            meta_obj = registry.get(object_type)
            if not meta_obj:
                return []
            all_data = []
            for page_idx in range(_MAX_PAGES):
                builder = QueryBuilder(_data_source_local, meta_obj)
                for k, v in version_filter_arg.items():
                    builder.where_eq(k, v)
                builder.page(page_idx + 1, _PAGE_SIZE_INTERNAL)
                rows = builder.execute()
                if not rows:
                    break
                all_data.extend(rows)
                if len(rows) < _PAGE_SIZE_INTERNAL:
                    break
            return all_data

        domains = _fetch_all_by_version('domain', version_filter.copy())
        sub_domains = _fetch_all_by_version('sub_domain', version_filter.copy())
        modules = _fetch_all_by_version('service_module', version_filter.copy())
        business_objects = _fetch_all_by_version('business_object', version_filter.copy())
        relationships = _fetch_all_by_version('relationship', version_filter.copy())

        # 解析过滤 ID 列表
        domain_id_list = [int(x) for x in domain_ids.split(',') if x.strip()]
        sub_domain_id_list = [int(x) for x in sub_domain_ids.split(',') if x.strip()]
        module_id_list = [int(x) for x in service_module_ids.split(',') if x.strip()]
        bo_id_list = [int(x) for x in business_object_ids.split(',') if x.strip()]

        # 按 ID 过滤
        if domain_id_list:
            domains = [d for d in domains if d.get('id') in domain_id_list]
        if sub_domain_id_list:
            sub_domains = [d for d in sub_domains if d.get('id') in sub_domain_id_list]
        if module_id_list:
            modules = [m for m in modules if m.get('id') in module_id_list]
        if bo_id_list:
            business_objects = [b for b in business_objects if b.get('id') in bo_id_list]

        # ── [V1.1.13 2026-06-15] SAP 风格 dim scope 层级包容 (Hierarchical Inclusion) ──
        # 业务语义: "通过关系" 引入的外部 BO, 应当递归引出完整层级 (BO->SM->SD->D)
        # 之前 V1.1.11/12 只补全外部节点元数据 (is_external=true, 仍受 dim scope 隔离)
        # V1.1.13 把外部节点加入 dim scope (跟 SAP 风格一致):
        #   - 引入 1 个 BO = 引入它的 SM, SM = 引入它的 SD, SD = 引入它的 D
        #   - "通过关系" 关系另一头 (任一端) 递归加入
        # 实施:
        #   1. 收集当前 dim scope 派生的"中心" (4 个层级的 id)
        #   2. 调用 DimScopeRelationshipIncluder 扩展 (BFS 反推)
        #   3. 用扩展后的 scope 拉元数据 (raw SQL, 绕过 DataPermissionInterceptor)
        #   4. 把"已扩展"实体加入业务对象/模块/子域/域列表 (is_external=false)
        #   V1.1.11/12 仍跑 (处理更深一层的"无关系引用"情况), 但 V1.1.13 优先
        # ────────────────────────────────────────────
        try:
            from meta.services.dim_scope_relationship_includer import DimScopeRelationshipIncluder
            _ds2 = _get_data_source()
            includer = DimScopeRelationshipIncluder(_ds2)
            # 1. 收集当前 4 个层级 id 作为 initial
            initial = {
                'domain_ids': [d.get('id') for d in domains if d.get('id')],
                'sub_domain_ids': [sd.get('id') for sd in sub_domains if sd.get('id')],
                'sm_ids': [m.get('id') for m in modules if m.get('id')],
                'bo_ids': [b.get('id') for b in business_objects if b.get('id')],
            }
            # 2. 扩展
            expanded = includer.expand(initial, relationships)
            # 3. 拉扩展后的元数据
            existing_d_ids = set(initial['domain_ids'])
            existing_sd_ids = set(initial['sub_domain_ids'])
            existing_sm_ids = set(initial['sm_ids'])
            existing_bo_ids = set(initial['bo_ids'])
            new_d_ids = expanded['d'] - existing_d_ids
            new_sd_ids = expanded['sd'] - existing_sd_ids
            new_sm_ids = expanded['sm'] - existing_sm_ids
            new_bo_ids = expanded['bo'] - existing_bo_ids
            # 4. 拉元数据并加入列表 (is_external=false 因为是"已扩展 dim scope")
            if new_bo_ids:
                ph = ','.join('?' * len(new_bo_ids))
                # [V1.1.13 fix] 外部 BO 的 domain_id/sub_domain_id 可能为 NULL,
                # 必须通过 SM→SD→D 链路获取层级信息
                rows = _ds2.execute(
                    f"SELECT bo.id, bo.code, bo.name, bo.domain_id, bo.sub_domain_id, "
                    f"bo.service_module_id, bo.visibility, "
                    f"COALESCE(d_direct.name, d_chain.name) as domain_name, "
                    f"COALESCE(sd_direct.name, sd_chain.name) as sub_domain_name, "
                    f"COALESCE(sm_direct.name, sm_chain.name) as service_module_name, "
                    f"COALESCE(sm_direct.code, sm_chain.code) as service_module_code, "
                    f"COALESCE(bo.domain_id, d_chain.id) as effective_domain_id, "
                    f"COALESCE(bo.sub_domain_id, sd_chain.id) as effective_sub_domain_id "
                    f"FROM business_objects bo "
                    f"LEFT JOIN domains d_direct ON bo.domain_id = d_direct.id "
                    f"LEFT JOIN sub_domains sd_direct ON bo.sub_domain_id = sd_direct.id "
                    f"LEFT JOIN service_modules sm_direct ON bo.service_module_id = sm_direct.id "
                    f"LEFT JOIN service_modules sm_chain ON bo.service_module_id = sm_chain.id "
                    f"LEFT JOIN sub_domains sd_chain ON sm_chain.sub_domain_id = sd_chain.id "
                    f"LEFT JOIN domains d_chain ON sd_chain.domain_id = d_chain.id "
                    f"WHERE bo.id IN ({ph})", list(new_bo_ids)
                ).fetchall()
                # [V1.2.6] 去重 + 替换: 同 code 时, version 764 的 BO 优先于 version 1 的
                # 原 bug: V1.1.11 添加 version 1 的 BO (domain_name=采购管理),
                #   V1.1.13 添加 version 764 的 BO (domain_name=库存管理x) 被跳过,
                #   导致 availableDomains 缺少外域领域
                existing_bo_codes_v13 = {b.get('code') for b in business_objects if b.get('code')}
                added_codes_v13 = set()
                for r in rows:
                    r_code = r[1]
                    if r_code and r_code in added_codes_v13:
                        continue
                    new_bo = {
                        'id': r[0], 'code': r[1], 'name': r[2],
                        'domain_id': r[11] or r[3], 'sub_domain_id': r[12] or r[4],
                        'service_module_id': r[5],
                        'visibility': r[6],
                        'domain_name': r[7] or '',
                        'sub_domain_name': r[8] or '',
                        'service_module_name': r[9] or '',
                        'service_module_code': r[10] or '',
                        'is_external': True,
                    }
                    if r_code and r_code in existing_bo_codes_v13:
                        # [V1.2.6] 替换: 找到已有的同 code BO, 用 version 764 的替换
                        for i, b in enumerate(business_objects):
                            if b.get('code') == r_code:
                                business_objects[i] = new_bo
                                break
                    else:
                        business_objects.append(new_bo)
                    if r_code: added_codes_v13.add(r_code)
            if new_sm_ids:
                ph = ','.join('?' * len(new_sm_ids))
                rows = _ds2.execute(
                    f"SELECT sm.id, sm.name, sm.code, sm.sub_domain_id, sd.name as sub_domain_name "
                    f"FROM service_modules sm LEFT JOIN sub_domains sd ON sm.sub_domain_id = sd.id "
                    f"WHERE sm.id IN ({ph})", list(new_sm_ids)
                ).fetchall()
                for r in rows:
                    modules.append({
                        'id': r[0], 'name': r[1], 'code': r[2], 'sub_domain_id': r[3],
                        'sub_domain_name': r[4] or '',
                        'is_included_via_relationship': True,
                    })
            if new_sd_ids:
                ph = ','.join('?' * len(new_sd_ids))
                rows = _ds2.execute(
                    f"SELECT sd.id, sd.name, sd.domain_id, d.name as domain_name "
                    f"FROM sub_domains sd LEFT JOIN domains d ON sd.domain_id = d.id "
                    f"WHERE sd.id IN ({ph})", list(new_sd_ids)
                ).fetchall()
                for r in rows:
                    sub_domains.append({
                        'id': r[0], 'name': r[1], 'domain_id': r[2],
                        'domain_name': r[3] or '',
                        'is_included_via_relationship': True,
                    })
            if new_d_ids:
                ph = ','.join('?' * len(new_d_ids))
                rows = _ds2.execute(
                    f"SELECT id, name, code, version_id FROM domains WHERE id IN ({ph})", list(new_d_ids)
                ).fetchall()
                for r in rows:
                    domains.append({
                        'id': r[0], 'name': r[1], 'code': r[2], 'version_id': r[3],
                        'is_included_via_relationship': True,
                    })
            logger.info(
                f'[V1.1.13] SAP-style hierarchical inclusion: '
                f'added d={len(new_d_ids)} sd={len(new_sd_ids)} sm={len(new_sm_ids)} bo={len(new_bo_ids)}'
            )
        except Exception as e:
            logger.warning(f'[V1.1.13] dim scope inclusion failed: {e}')

        # ── [v32 2026-06-11] 补全 hierarchy 范围（外部 BO 引用的 SM/SD/Domain 需保留）
        # 场景：用户在管理页勾选 SM 范围 + 关系范围"内+外部"，
        #      外部 SM 的 BO 会出现在 business_objects 中（因 bo_id_list 为空），
        #      但 modules/sub_domains/domains 已被严格过滤掉。
        # 结果：前端 buildServiceModules 无法为外部 SM 创建容器，
        #      外部 SM 的 BO 变成蓝色孤儿节点。
        # 修复：从 business_objects 反推缺失的 SM/SD/Domain 并补回。
        module_id_set = set(module_id_list) if module_id_list else None
        sub_domain_id_set = set(sub_domain_id_list) if sub_domain_id_list else None
        domain_id_set = set(domain_id_list) if domain_id_list else None
        referenced_sm_ids = set()
        referenced_sub_domain_ids = set()
        referenced_domain_ids = set()
        for b in business_objects:
            sm_id = b.get('service_module_id')
            sd_id = b.get('sub_domain_id')
            d_id = b.get('domain_id')
            if sm_id and (module_id_set is None or sm_id not in module_id_set):
                referenced_sm_ids.add(sm_id)
            if sd_id and (sub_domain_id_set is None or sd_id not in sub_domain_id_set):
                referenced_sub_domain_ids.add(sd_id)
            if d_id and (domain_id_set is None or d_id not in domain_id_set):
                referenced_domain_ids.add(d_id)
        if referenced_sm_ids or referenced_sub_domain_ids or referenced_domain_ids:
            # [BUG-V032 修复] 改用 modules/sub_domains/domains (list) 替代 .data (ActionResult)
            extra_modules = [m for m in modules if m.get('id') in referenced_sm_ids]
            extra_sub_domains = [sd for sd in sub_domains if sd.get('id') in referenced_sub_domain_ids]
            extra_domains = [d for d in domains if d.get('id') in referenced_domain_ids]
            seen = {m.get('id') for m in modules}
            for m in extra_modules:
                if m.get('id') not in seen:
                    modules.append(m)
                    seen.add(m.get('id'))
            seen = {sd.get('id') for sd in sub_domains}
            for sd in extra_sub_domains:
                if sd.get('id') not in seen:
                    sub_domains.append(sd)
                    seen.add(sd.get('id'))
            seen = {d.get('id') for d in domains}
            for d in extra_domains:
                if d.get('id') not in seen:
                    domains.append(d)
                    seen.add(d.get('id'))

        # ── [v1.1.11 2026-06-15] 补全关系引用的外部 BO 节点 (上下文读取) ──
        # 原 bug: BO list 受 dim scope 限制, 但关系 list 走 OR 语义允许 source/target
        #         任一端在 dim scope 内 (跨域 association 推导 V1.1.9)
        #   → cross-boundary 关系的 target BO 在域外, 不在 business_objects
        #   → 图表渲染: 边存在 (target_bo_name 来自关系 join), 节点缺失
        #   → 图表显示异常: 5 个孤立节点 + 10 条边 (其中 3 条指向"幽灵节点")
        # 业界标准 (SAP 字段级授权 + Salesforce OWD 引用模式):
        #   关系引用的 BO 走"上下文读取"模式, 元数据 (id/code/name/type/domain) 可见
        #   敏感字段 (description / attributes / custom_field) 仍受 BO 自身 dim scope 控制
        #   (v1.1.10 单条 get 已加 dim scope 校验, 这里补的是"图谱节点元数据"可见性)
        # 实施: 收集所有关系引用的 BO id, diff 出"在关系里但不在 business_objects"
        #       的 BO, 用 raw SQL 拉元数据字段 (绕过 DataPermissionInterceptor),
        #       标记 is_external=true 让前端区分 (灰显/特殊样式)
        try:
            _ds = _get_data_source()
            referenced_bo_ids = set()
            for r in relationships:
                sid = r.get('source_bo_id') or r.get('sourceBoId')
                tid = r.get('target_bo_id') or r.get('targetBoId')
                if sid: referenced_bo_ids.add(sid)
                if tid: referenced_bo_ids.add(tid)
            existing_bo_ids = {b.get('id') for b in business_objects}
            external_bo_ids = referenced_bo_ids - existing_bo_ids
            if external_bo_ids:
                placeholders = ','.join('?' * len(external_bo_ids))
                # [V1.2.5 2026-06-17] LEFT JOIN SM→SD→D 链路获取 effective domain/sub_domain
                # 原 bug: 外部 BO (version 1) 的 domain_id/sub_domain_id 为 NULL,
                #   导致前端 availableDomains/availableSubDomains 无法包含外域容器名称,
                #   颜色配置中缺少外域领域/子领域选项
                # 逻辑: BO.domain_id 有值 → 直接用; 为 NULL → 通过 SM.sub_domain_id → SD → D 反推
                ext_rows = _ds.execute(
                    f"""SELECT bo.id, bo.code, bo.name, bo.domain_id, bo.sub_domain_id,
                               bo.service_module_id, bo.visibility,
                               COALESCE(bo.sub_domain_id, sd_chain.id) as effective_sub_domain_id,
                               COALESCE(bo.domain_id, d_chain.id) as effective_domain_id,
                               sd_chain.name as effective_sub_domain_name,
                               d_chain.name as effective_domain_name,
                               sm.name as service_module_name,
                               sm.code as service_module_code
                        FROM business_objects bo
                        LEFT JOIN service_modules sm ON bo.service_module_id = sm.id
                        LEFT JOIN sub_domains sd_chain ON sm.sub_domain_id = sd_chain.id
                        LEFT JOIN domains d_chain ON sd_chain.domain_id = d_chain.id
                        WHERE bo.id IN ({placeholders})""",
                    list(external_bo_ids)
                ).fetchall()
                # [V1.2.7 2026-06-17] 对同 code 的外部 BO, 优先使用当前 version 的 BO
                # 原 bug: 关系引用 version 1 的 BO (如 BO#8 BO_INVENTORY, domain=采购管理),
                #   但 version 764 有同名 BO (如 BO#474, domain=库存管理x),
                #   V1.1.11 只添加 version 1 的, 导致 domain_name 不对 → posX 错误 + 统计不准
                # 修复: 先收集所有外部 BO 的 code, 再从当前 version 查找同名 BO 替换
                ext_bo_codes = set()
                for row in ext_rows:
                    if row[1]:
                        ext_bo_codes.add(row[1])
                # 查找当前 version 中同 code 的 BO
                version_bo_map = {}  # code → row (from current version)
                if ext_bo_codes:
                    vph = ','.join('?' * len(ext_bo_codes))
                    version_id_val = version_id
                    # [V1.2.7] 修复: version 764 的 BO domain_id/sub_domain_id 可能为 NULL,
                    # 需要走 SM→SD→D 链路反推 (与 V1.2.5 ext_rows 查询一致)
                    version_rows = _ds.execute(
                        f"""SELECT bo.id, bo.code, bo.name, bo.domain_id, bo.sub_domain_id,
                                   bo.service_module_id, bo.visibility,
                                   COALESCE(bo.sub_domain_id, sd_chain.id) as effective_sub_domain_id,
                                   COALESCE(bo.domain_id, d_chain.id) as effective_domain_id,
                                   sd_chain.name as effective_sub_domain_name,
                                   d_chain.name as effective_domain_name,
                                   sm.name as service_module_name,
                                   sm.code as service_module_code
                            FROM business_objects bo
                            LEFT JOIN service_modules sm ON bo.service_module_id = sm.id
                            LEFT JOIN sub_domains sd_chain ON sm.sub_domain_id = sd_chain.id
                            LEFT JOIN domains d_chain ON sd_chain.domain_id = d_chain.id
                            WHERE bo.code IN ({vph}) AND bo.version_id = ?""",
                        list(ext_bo_codes) + [version_id_val]
                    ).fetchall()
                    for vr in version_rows:
                        if vr[1]:
                            version_bo_map[vr[1]] = vr
                # 收集外部 BO 涉及的层级 id (用于 V1.1.12 补外部容器)
                ext_domain_ids = set()
                ext_sd_ids = set()
                ext_sm_ids = set()
                # [V1.2.6] 去重: 如果 business_objects 中已有同 code 的 BO, 不再添加
                # [V1.2.7] 优先使用当前 version 的 BO (domain_name 更准确)
                existing_bo_codes = {b.get('code') for b in business_objects if b.get('code')}
                added_codes = set()
                for row in ext_rows:
                    bo_code = row[1]
                    # [V1.2.7] 如果当前 version 有同名 BO, 优先用它
                    if bo_code and bo_code in version_bo_map:
                        vr = version_bo_map[bo_code]
                        eff_domain_id = vr[7] or vr[3]
                        eff_sub_domain_id = vr[8] or vr[4]
                    else:
                        eff_domain_id = row[7] if row[7] else row[3]
                        eff_sub_domain_id = row[8] if row[8] else row[4]
                    # 收集层级 id (无论是否跳过, 都需要用于容器补全)
                    if eff_domain_id: ext_domain_ids.add(eff_domain_id)
                    if eff_sub_domain_id: ext_sd_ids.add(eff_sub_domain_id)
                    sm_id = (version_bo_map.get(bo_code, [None])[5]
                             if bo_code and bo_code in version_bo_map else row[5])
                    if sm_id: ext_sm_ids.add(sm_id)
                    # 去重: 已有同 code 的 BO 或本次已添加同 code 的 BO, 跳过
                    if (bo_code and bo_code in existing_bo_codes) or (bo_code and bo_code in added_codes):
                        continue
                    # 构造 BO dict: 优先用 version 764 的数据
                    if bo_code and bo_code in version_bo_map:
                        vr = version_bo_map[bo_code]
                        bo = {
                            'id': vr[0], 'code': vr[1], 'name': vr[2],
                            'domain_id': vr[8] or vr[3],
                            'sub_domain_id': vr[7] or vr[4],
                            'service_module_id': vr[5],
                            'visibility': vr[6],
                            'domain_name': vr[10] or '',
                            'sub_domain_name': vr[9] or '',
                            'service_module_name': vr[11] or '',
                            'service_module_code': vr[12] or '',
                            'is_external': True,
                        }
                    else:
                        bo = {
                            'id': row[0], 'code': row[1], 'name': row[2],
                            'domain_id': eff_domain_id,
                            'sub_domain_id': eff_sub_domain_id,
                            'service_module_id': row[5],
                            'visibility': row[6],
                            'domain_name': row[10] or '',
                            'sub_domain_name': row[9] or '',
                            'service_module_name': row[11] or '',
                            'service_module_code': row[12] or '',
                            'is_external': True,
                        }
                    business_objects.append(bo)
                    if bo_code: added_codes.add(bo_code)
                logger.info(
                    f'[v1.1.11] chart view external BO nodes: '
                    f'external_added={len(external_bo_ids)} total_now={len(business_objects)}'
                )

                # ── [V1.1.12 2026-06-15] 补外部 BO 涉及的层级容器 (domain / sub_domain / service) ──
                # 原 bug: V32 的 hierarchy 补全在 V1.1.11 之前跑, 看不到 V1.1.11 补的外部 BO
                #   → 图表渲染: 外部 BO 节点有 data, 但没有父级 group 包裹, 变成蓝色孤儿
                # 修复: V1.1.11 补完外部 BO 后, 再从 business_objects (含外部) 反推 SM/SD/Domain
                # 业界标准: 拉容器 id+name+parent_id 3 字段, 不拉 description/其他敏感字段
                # ────────────────────────────────────────────
                # 收集当前 business_objects 涉及的 SM/SD/Domain id
                # (注意: V1.1.11 补的 BO 也在 business_objects 内, 所以这里能拿到外部的)
                # 同样用 module_result.data / sub_domain_result.data / domain_result.data
                # 拉未过滤的全量数据, 这样能拿到不在 dim scope 内的容器
                cur_referenced_sm_ids = set()
                cur_referenced_sub_domain_ids = set()
                cur_referenced_domain_ids = set()
                for b in business_objects:
                    sm_id = b.get('service_module_id')
                    sd_id = b.get('sub_domain_id')
                    d_id = b.get('domain_id')
                    if sm_id: cur_referenced_sm_ids.add(sm_id)
                    if sd_id: cur_referenced_sub_domain_ids.add(sd_id)
                    if d_id: cur_referenced_domain_ids.add(d_id)
                # diff: 在 referenced 里但不在当前容器列表
                existing_module_ids_set = {m.get('id') for m in modules}
                existing_sd_ids_set = {sd.get('id') for sd in sub_domains}
                existing_domain_ids_set = {d.get('id') for d in domains}
                need_sm = cur_referenced_sm_ids - existing_module_ids_set
                need_sd = cur_referenced_sub_domain_ids - existing_sd_ids_set
                need_d = cur_referenced_domain_ids - existing_domain_ids_set

                # [V1.2.4 2026-06-17] Phase 1: 添加外部 SM, 并从 SM 反推 SD → D
                # 原 bug: 外部 BO (version 1) 的 domain_id/sub_domain_id 为 NULL,
                #   V1.1.12 只从 BO 的 domain_id/sub_domain_id 收集, 无法发现外部容器。
                #   但外部 BO 有 service_module_id, 添加外部 SM 后可从 SM.sub_domain_id
                #   反推 SD → D, 完成容器链补全。
                if need_sm:
                    ph_sm = ','.join('?' * len(need_sm))
                    # [V1.2.8] 补全外部 SM 的 code + domain_name/sub_domain_name
                    sm_rows = _ds.execute(
                        f"""SELECT sm.id, sm.name, sm.code, sm.sub_domain_id,
                                   sd.name as sub_domain_name,
                                   d.name as domain_name,
                                   d.id as domain_id
                            FROM service_modules sm
                            LEFT JOIN sub_domains sd ON sm.sub_domain_id = sd.id
                            LEFT JOIN domains d ON sd.domain_id = d.id
                            WHERE sm.id IN ({ph_sm})""",
                        list(need_sm)
                    ).fetchall()
                    for r in sm_rows:
                        modules.append({
                            'id': r[0], 'name': r[1], 'code': r[2] or '',
                            'sub_domain_id': r[3],
                            'sub_domain_name': r[4] or '',
                            'domain_name': r[5] or '',
                            'domain_id': r[6],
                            'is_external': True,
                        })
                        # [V1.2.4] 从 SM 的 sub_domain_id 反推 SD
                        if r[3]:
                            cur_referenced_sub_domain_ids.add(r[3])

                # [V1.2.4] Phase 2: 从反推的 sub_domain_ids 补外部 SD, 再从 SD 反推 D
                need_sd = cur_referenced_sub_domain_ids - existing_sd_ids_set
                if need_sd:
                    ph_sd = ','.join('?' * len(need_sd))
                    # [V1.2.8] 补全外部 SD 的 code + domain_name
                    sd_rows = _ds.execute(
                        f"""SELECT sd.id, sd.name, sd.code, sd.domain_id,
                                   d.name as domain_name
                            FROM sub_domains sd
                            LEFT JOIN domains d ON sd.domain_id = d.id
                            WHERE sd.id IN ({ph_sd})""",
                        list(need_sd)
                    ).fetchall()
                    for r in sd_rows:
                        sub_domains.append({
                            'id': r[0], 'name': r[1], 'code': r[2] or '',
                            'domain_id': r[3],
                            'domain_name': r[4] or '',
                            'is_external': True,
                        })
                        # [V1.2.4] 从 SD 的 domain_id 反推 D
                        if r[3]:
                            cur_referenced_domain_ids.add(r[3])

                # [V1.2.4] Phase 3: 从反推的 domain_ids 补外部 Domain
                need_d = cur_referenced_domain_ids - existing_domain_ids_set
                if need_d:
                    ph_d = ','.join('?' * len(need_d))
                    # [V1.2.8] 补全外部 Domain 的 code
                    d_rows = _ds.execute(
                        f"SELECT id, name, code, version_id FROM domains WHERE id IN ({ph_d})",
                        list(need_d)
                    ).fetchall()
                    for r in d_rows:
                        domains.append({
                            'id': r[0], 'name': r[1], 'code': r[2] or '',
                            'version_id': r[3],
                            'is_external': True,
                        })

                if need_sm or need_sd or need_d:
                    logger.info(
                        f'[v1.1.12+V1.2.4] chart view external containers: '
                        f'added_sm={len(need_sm) if need_sm else 0} '
                        f'added_sd={len(need_sd) if need_sd else 0} '
                        f'added_d={len(need_d) if need_d else 0}'
                    )
        except Exception as e:
            logger.warning(f'[bo_api.get_architecture_preview] external BO/containers ref fetch failed: {e}')

        # 计算 center_scope（中心范围的 BO code 列表）
        # [V1.2.9 修复] 无显式 hierarchyFilter 时，基于 dim scope 过滤后的 domains 计算
        # 之前：无 domain_id_list 等参数时 center_scope 为空，导致所有关系被标为 internal
        # 修复：用 DataPermissionInterceptor 过滤后的 domain ids 作为 fallback
        center_scope = []
        if bo_id_list:
            center_scope = [b.get('code', '') for b in business_objects if b.get('id') in bo_id_list]
        elif module_id_list:
            center_scope = [b.get('code', '') for b in business_objects if b.get('service_module_id') in module_id_list]
        elif sub_domain_id_list:
            center_scope = [b.get('code', '') for b in business_objects if b.get('sub_domain_id') in sub_domain_id_list]
        elif domain_id_list:
            center_scope = [b.get('code', '') for b in business_objects if b.get('domain_id') in domain_id_list]
        else:
            # [V1.2.9] 无显式过滤参数时，dim scope 过滤后的 domains 即为中心范围
            # DataPermissionInterceptor 已按用户 dim scope 过滤了 domains
            # 非 is_external 的 BO 都在用户 dim scope 内，即中心范围
            center_scope = [b.get('code', '') for b in business_objects if not b.get('is_external')]

        # ── Relation Classification（scope_type + category_type 下沉到后端）──
        # 构建 BO id → {domain_id, sub_domain_id, service_module_id} 映射
        bo_id_map = {}
        for b in business_objects:
            bo_id_map[b.get('id')] = {
                'domain_id': b.get('domain_id'),
                'sub_domain_id': b.get('sub_domain_id'),
                'service_module_id': b.get('service_module_id'),
            }

        # 确定哪些 BO 在范围内
        center_scope_set = set(center_scope)
        bo_code_map = {b.get('code'): b.get('id') for b in business_objects if b.get('code')}

        # 对每条 relationship 附加 scope_type 和 category_type
        for rel in relationships:
            src_code = rel.get('source_code') or rel.get('sourceCode')
            tgt_code = rel.get('target_code') or rel.get('targetCode')

            # 自环关系
            if src_code and tgt_code and src_code == tgt_code:
                rel['scope_type'] = 'external'
                rel['category_type'] = 'cross-domain'
                continue

            # 获取源和目标 BO 的层级信息
            src_bo_id = bo_code_map.get(src_code)
            tgt_bo_id = bo_code_map.get(tgt_code)
            src_info = bo_id_map.get(src_bo_id, {}) if src_bo_id else {}
            tgt_info = bo_id_map.get(tgt_bo_id, {}) if tgt_bo_id else {}

            # 计算 scope_type
            src_in_scope = src_code in center_scope_set if center_scope_set else True
            tgt_in_scope = tgt_code in center_scope_set if center_scope_set else True

            if src_in_scope and tgt_in_scope:
                scope_type = 'internal'
            elif src_in_scope or tgt_in_scope:
                scope_type = 'cross-boundary'
            else:
                scope_type = 'external'

            # 计算 category_type
            src_domain_id = src_info.get('domain_id')
            tgt_domain_id = tgt_info.get('domain_id')
            src_sub_domain_id = src_info.get('sub_domain_id')
            tgt_sub_domain_id = tgt_info.get('sub_domain_id')
            src_module_id = src_info.get('service_module_id')
            tgt_module_id = tgt_info.get('service_module_id')

            if src_domain_id and tgt_domain_id and src_domain_id != tgt_domain_id:
                category_type = 'cross-domain'
            elif src_sub_domain_id and tgt_sub_domain_id and src_sub_domain_id != tgt_sub_domain_id:
                category_type = 'same-domain-cross-subdomain'
            elif src_module_id and tgt_module_id and src_module_id != tgt_module_id:
                category_type = 'same-subdomain-cross-module'
            else:
                category_type = 'same-module'

            # 修正：外部关系但分类为同模块时，提升到更高级别
            if scope_type != 'internal' and category_type == 'same-module':
                if src_sub_domain_id and tgt_sub_domain_id and src_sub_domain_id != tgt_sub_domain_id:
                    category_type = 'same-domain-cross-subdomain'
                elif src_domain_id and tgt_domain_id and src_domain_id != tgt_domain_id:
                    category_type = 'cross-domain'

            rel['scope_type'] = scope_type
            rel['category_type'] = category_type

        # [V1.2.4→V1.2.9] 过滤 external 关系（对象范围外）
        # DataPermissionInterceptor V1.2.9 已过滤权限域外关系（source 和 target 都不在 dim scope 内）
        # 这里过滤的是对象范围外关系（source 和 target 都不在 center_scope 内）
        # 两层过滤互补:
        #   - 权限域外: source 和 target 都不在 dim scope (如库存管理→销售管理, 对采购管理用户)
        #   - 对象范围外: source 和 target 都不在 center_scope (如跨权限域但不在选中范围内)
        relationships = [r for r in relationships if r.get('scope_type') != 'external']

        # ── [V_NEW 2026-06-29] annotation 聚合 - 备注文本是辅助信息, 不影响主路径
        # 主线不受影响: 失败时所有 BO/Rel/SM/SD/D 都返回空 annotation_content/category
        # 这样前端 archDataConverter 即使没拿到字段也不会报错
        try:
            from meta.services.preview_service import aggregate_annotations_for_targets

            _ds_ann = _get_data_source()

            # BO annotations
            bo_ids = [b.get('id') for b in business_objects if b.get('id')]
            bo_ann = aggregate_annotations_for_targets('business_object', bo_ids, _ds_ann)
            for b in business_objects:
                ann = bo_ann.get(b.get('id'), {'contents': [], 'categories': []})
                b['annotation_contents'] = ann['contents']
                b['annotation_categories'] = ann['categories']

            # Relationship annotations
            rel_ids = [r.get('id') for r in relationships if r.get('id')]
            rel_ann = aggregate_annotations_for_targets('relationship', rel_ids, _ds_ann)
            for r in relationships:
                ann = rel_ann.get(r.get('id'), {'contents': [], 'categories': []})
                r['annotation_contents'] = ann['contents']
                r['annotation_categories'] = ann['categories']

            # SubDomain annotations
            sd_ids = [sd.get('id') for sd in sub_domains if sd.get('id')]
            sd_ann = aggregate_annotations_for_targets('sub_domain', sd_ids, _ds_ann)
            for sd in sub_domains:
                ann = sd_ann.get(sd.get('id'), {'contents': [], 'categories': []})
                sd['annotation_contents'] = ann['contents']
                sd['annotation_categories'] = ann['categories']

            # ServiceModule annotations
            sm_ids = [m.get('id') for m in modules if m.get('id')]
            sm_ann = aggregate_annotations_for_targets('service_module', sm_ids, _ds_ann)
            for m in modules:
                ann = sm_ann.get(m.get('id'), {'contents': [], 'categories': []})
                m['annotation_contents'] = ann['contents']
                m['annotation_categories'] = ann['categories']

            # Domain annotations
            d_ids = [d.get('id') for d in domains if d.get('id')]
            d_ann = aggregate_annotations_for_targets('domain', d_ids, _ds_ann)
            for d in domains:
                ann = d_ann.get(d.get('id'), {'contents': [], 'categories': []})
                d['annotation_contents'] = ann['contents']
                d['annotation_categories'] = ann['categories']
        except Exception as e:
            # 主线不受影响: annotation 聚合失败时, 给所有对象填空数组
            logger.warning(f'[bo_api.get_architecture_preview] annotation aggregation failed: {e}')
            for b in business_objects:
                b.setdefault('annotation_contents', [])
                b.setdefault('annotation_categories', [])
            for r in relationships:
                r.setdefault('annotation_contents', [])
                r.setdefault('annotation_categories', [])
            for sd in sub_domains:
                sd.setdefault('annotation_contents', [])
                sd.setdefault('annotation_categories', [])
            for m in modules:
                m.setdefault('annotation_contents', [])
                m.setdefault('annotation_categories', [])
            for d in domains:
                d.setdefault('annotation_contents', [])
                d.setdefault('annotation_categories', [])

        return ok({
            'domains': domains,
            'sub_domains': sub_domains,
            'service_modules': modules,
            'business_objects': business_objects,
            'relationships': relationships,
            'center_scope': center_scope
        })
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] architecture preview error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


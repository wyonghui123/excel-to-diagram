# -*- coding: utf-8 -*-
"""[MODULE] 级联导入入口 Mixin

[DESCRIPTION] P1-③ 第 9 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 Excel 级联导入总入口 import_cascade（preview/execute/validate 三模式）。
"""
import logging
import os
from typing import Any, Dict, Optional

from openpyxl import load_workbook

from meta.core.models import registry
from meta.services.import_export.constants import IMPORT_ERRORS_GLOBAL_CAP
from meta.services.import_export_types import ImportPreview, ImportResult

logger = logging.getLogger('meta.services.import_export_service')


class ImportCascadeMixin:
    """Excel 级联导入总入口。"""

    def import_cascade(self, file_path: str, mode: str = "execute",
                       conflict_strategy: str = "upsert",
                       context: Optional[Dict[str, Any]] = None,
                       progress_callback: Optional[callable] = None,
                       force_override_explicit_mode: bool = False) -> Any:
        """
        级联导入：从Excel文件导入多个对象类型的数据

        Args:
            file_path: Excel文件路径
            mode: 导入模式 (preview | execute)
            conflict_strategy: 冲突处理策略 (upsert | update_only | skip)
            context: 导入上下文，包含version_id和product_id等
            progress_callback: 进度回调函数，接收 dict: {progress, current_type, current_type_name, total_types, current_index, message}
            force_override_explicit_mode: [FIX 2026-06-24] 是否让 conflict_strategy 覆盖 Excel 的"操作模式"列
                - True (默认): 忽略 Excel "操作模式"列, 完全按 conflict_strategy 处理
                  UI 用户的 intent (更新模式 + 无则创建) 永远是真理, Excel 列是数据
                - False: 保留 v1.2.18l 行为, Excel 显式"操作模式"列优先级最高
                  仅供老脚本显式 opt-in 使用 (前端 ImportDialog 不传该字段)

        Returns:
            ImportPreview 或 ImportResult
        """

        context = context or {}

        # [V007.20] 记录 import 开始时间, 用于 BATCH_IMPORT summary audit 的 duration
        import time as _v720_start_time_mod
        self._v007_20_import_start = _v720_start_time_mod.time()

        if not os.path.exists(file_path):
            trace_id = self._get_current_trace_id()
            if mode == "preview":
                return ImportPreview(trace_id=trace_id)
            errors = [{"message": "File not found: {0}".format(file_path)}]
            self._record_import_error_messages(errors, trace_id=trace_id)
            return ImportResult(
                success=False,
                errors=errors,
                trace_id=trace_id,
            )
        
        try:
            wb = load_workbook(file_path, read_only=True, data_only=True)
        except Exception as e:
            if mode == "preview":
                return ImportPreview()
            errors = [{"message": "Failed to read Excel: {0}".format(str(e))}]
            self._record_import_error_messages(errors)
            return ImportResult(success=False, errors=errors)
        
        sheets = []
        # [SYMBOL] 收集所有需要完整数据的Sheet（可能被其他Sheet引用）
        full_data_sheets = self._build_full_data_sheets()

        for sheet_name in wb.sheetnames:
            if sheet_name == "元数据":
                continue

            object_type = self._sheet_name_to_object_type(sheet_name)
            if not object_type:
                continue

            # [H15.2 FIX] 添加导入权限检查
            from meta.services.permission_service import PermissionService
            from meta.services.auth_middleware import get_current_user, is_admin
            from meta.services.query_service import _get_thread_user
            user = _get_thread_user()
            if not user:
                try:
                    user = get_current_user()
                except RuntimeError:
                    # [FIX 2026-11-07] 无 Flask app/request context 时（纯服务层调用、CLI、单元测试）
                    # g 不可用会抛 RuntimeError；与 auth_middleware.is_admin 一致，视为未登录。
                    user = None
            if user and not is_admin(user):
                perm_service = PermissionService(self.data_source)
                has_permission = perm_service.check_permission_unified(
                    user['user_id'],
                    object_type,
                    'import'
                )
                # [FIX BUG-V054 2026-07-11] owner chain 豁免: 如果用户是目标 product 的 owner,
                # 即使没有 domain:import / business_object:import 等功能权限, 也应允许导入
                # (与 UI 创建路径一致: bo_framework 拦截器链中 OwnerChainInterceptor 命中后
                #  PermissionInterceptor 直接放行, 不检查 domain:create 等功能权限)
                if not has_permission:
                    try:
                        from meta.services.chain_owner_resolver import resolve_root_product_id
                        version_id = context.get('version_id')
                        product_id = context.get('product_id')
                        user_id = user.get('user_id') or user.get('id')
                        is_owner = False
                        if version_id:
                            # 从 version 追溯 product.owner_id
                            root_pid = resolve_root_product_id(self.data_source, 'version', version_id)
                            if root_pid:
                                row = self.data_source.execute(
                                    'SELECT owner_id FROM products WHERE id = ?', [root_pid]
                                ).fetchone()
                                if row and row[0] == user_id:
                                    is_owner = True
                        elif product_id:
                            row = self.data_source.execute(
                                'SELECT owner_id FROM products WHERE id = ?', [product_id]
                            ).fetchone()
                            if row and row[0] == user_id:
                                is_owner = True
                        if is_owner:
                            logger.info(
                                f'[Import BUG-V054] 用户 {user.get("username")} 是 product owner, '
                                f'豁免 {object_type}:import 权限检查'
                            )
                            has_permission = True
                    except Exception as e:
                        logger.debug(f'[Import BUG-V054] owner chain check failed: {e}')
                if not has_permission:
                    logger.warning(f"[Import] 用户 {user.get('username')} 没有 {object_type}:import 权限，跳过 sheet {sheet_name}")
                    continue

            ws = wb[sheet_name]
            rows = list(ws.iter_rows(values_only=True))

            if len(rows) < 2:
                continue

            headers = [str(h).strip() if h is not None else "" for h in rows[0]]

            # [SYMBOL] 预览时：
            # - 业务对象等可能被引用的Sheet：收集所有数据（用于引用完整性检查）
            # - 其他Sheet：只取前10行
            if object_type in full_data_sheets:
                data_rows = [list(row) for row in rows[1:]]  # 收集所有行
                logger.info(f"[Import] 收集完整数据: {sheet_name} ({len(data_rows)} 行)")
            else:
                data_rows = [list(row) for row in rows[1:10]]  # 预览只取前10行

            sheets.append({
                "name": sheet_name,
                "object_type": object_type,
                "row_count": len(rows) - 1,
                "columns": headers,
                "preview_rows": data_rows
            })

        # [FIX V049 2026-07-05] 强制 close + gc, 避免 openpyxl 临时文件泄漏
        #   背景: read_only 模式每个 wb 持有 3-5 个临时文件 FD
        #   Linux ulimit -n 默认 1024, 累积到导入主流程 + _import_sheet 二次 load + 并发 → 超限
        try:
            wb.close()
        except Exception:
            pass
        import gc
        gc.collect()

        import_order = self._sort_by_hierarchy([s["object_type"] for s in sheets])

        # [FIX 2026-06-24] relationship 排序修复
        # 问题: _sort_by_hierarchy 只看 parent_object, 忽略 associations
        #   relationship 的 parent_object=version (不在 object_types 中)
        #   所以 relationship 没有依赖项, 排到 business_object 之前
        #   正确顺序应该是: business_object 之后, 因为 relationship 引用 business_object (源+目标)
        # 修复: 把 relationship 移到 business_object 之后
        if 'relationship' in import_order and 'business_object' in import_order:
            import_order.remove('relationship')
            bo_idx = import_order.index('business_object')
            import_order.insert(bo_idx + 1, 'relationship')

        # [FIX 2026-06-24] Deep Delete 顺序修复
        # 问题: import 始终按 _sort_by_hierarchy (父在前, 子在后) 遍历 sheets
        #   对 create 模式正确, 但对 delete 模式错误 (应该在后父先在先)
        #   例: 删 service_module 时如果业务对象还没删, cascade_service.before_delete 会返回 has_restrict
        # 修复: 检测所有 sheets 的所有 rows 是否都是 delete 模式,
        #   如果是, 反转 import_order (子在先父在后)
        # 边界:
        #   - create + delete 混合: 不反转 (create 仍然需要父在先, delete 单独会通过 cascade 删子)
        #   - update/delete 混合: 不反转 (update 父先合理, delete 依赖 cascade)
        all_delete = self._is_all_sheets_all_delete(sheets)
        if all_delete:
            import_order = list(reversed(import_order))
            logger.info(f"[Import] Deep delete detected, reversed import_order: {import_order}")

        logger.info(f"[Import] sheets: {[s['object_type'] for s in sheets]}")
        logger.info(f"[Import] import_order: {import_order}")

        # [M3 2026-11-16] 导入三段式第 1 段：原始行落 staging 账本。
        # 失败只告警，不阻断导入（staging 是旁路事实，不是导入的前置条件）。
        staging_service = None
        staging_batch_no = ''
        staging_rows = 0
        try:
            from meta.services.import_staging_service import ImportStagingService

            staging_service = ImportStagingService(self.data_source)
            staging_batch_no = staging_service.new_batch_no()
            staged = staging_service.stage_workbook(
                staging_batch_no, file_path, sheets,
                batch_run_id=(context or {}).get('_batch_run_id'),
            )
            staging_rows = int(staged.get('staged_rows') or 0)
            logger.info("[Import] staging batch=%s rows=%s",
                        staging_batch_no, staging_rows)
        except Exception as _staging_err:
            staging_service = None
            logger.warning("[Import] staging 落行失败（不影响导入）: %s", _staging_err)

        if mode == "preview":
            validation = self._validate_sheets(sheets, context)
            # [M3] 预览阶段的校验报错回写 staging 行（其余行保持 pending）
            if staging_service and staging_batch_no:
                try:
                    staging_service.apply_preview(
                        staging_batch_no, validation, sheets)
                except Exception as _staging_err:
                    logger.warning("[Import] staging 预览回写失败: %s", _staging_err)
            return ImportPreview(
                sheets=sheets,
                validation=validation,
                import_order=import_order,
                trace_id=self._get_current_trace_id(),
                batch_no=staging_batch_no,
                staging_rows=staging_rows,
            )
        
        results = {}
        all_errors = []
        all_errors_truncated = False

        enabled_types = [ot for ot in import_order if registry.get(ot) and registry.get(ot).import_export.import_enabled]
        total_types = len(enabled_types)
        completed_count = 0
        # [FIX v1.2.16 2026-06-20] 用 enabled_types (而不是 import_order) 计算进度,
        # 否则 current_index/total_types 数字不匹配 (例如业务关系 0/5)
        # 保留 original_index 给 progress_callback 显示真实导入顺序 (供 log 用)
        enabled_with_idx = [(i, ot) for i, ot in enumerate(import_order)
                            if registry.get(ot) and registry.get(ot).import_export.import_enabled]

        if progress_callback:
            progress_callback({
                'progress': 0,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': 0,
                'message': '开始导入，共 {0} 种对象类型'.format(total_types)
            })

        for enabled_pos, (orig_i, ot) in enumerate(enabled_with_idx):
            sheet_info = next((s for s in sheets if s["object_type"] == ot), None)
            if not sheet_info:
                continue

            obj = registry.get(ot)
            if not obj or not obj.import_export.import_enabled:
                continue

            type_name = obj.name or ot
            current_index = enabled_pos + 1  # [FIX v1.2.16] 用 enabled 位置计算, 而不是 orig_i+1

            type_progress_base = int((enabled_pos / total_types) * 100) if total_types > 0 else 0
            type_progress_weight = int(100 / total_types) if total_types > 0 else 100

            if progress_callback:
                progress_callback({
                    'progress': type_progress_base,
                    'current_type': ot,
                    'current_type_name': type_name,
                    'total_types': total_types,
                    'current_index': current_index,
                    'message': '开始导入: {0} ({1}/{2})'.format(type_name, current_index, total_types)
                })

            obj_conflict_strategy = conflict_strategy
            if obj and obj.import_export and obj.import_export.conflict_strategy:
                obj_conflict_strategy = obj.import_export.conflict_strategy
            sheet_result = self._import_sheet(file_path, sheet_info, obj_conflict_strategy, context,
                                              progress_callback, type_progress_base, type_progress_weight,
                                              force_override_explicit_mode=force_override_explicit_mode)
            results[ot] = sheet_result
            completed_count += 1

            if sheet_result.get("errors"):
                room = IMPORT_ERRORS_GLOBAL_CAP - len(all_errors)
                picked = sheet_result["errors"] if room <= 0 else sheet_result["errors"][:room]
                if room > 0:
                    all_errors.extend([
                        {"object_type": ot, **e} for e in picked
                    ])
                # 单类型已被 _import_sheet 截断，或总上限放不下 → 标记截断
                if len(picked) < len(sheet_result["errors"]):
                    all_errors_truncated = True

            if progress_callback:
                progress_callback({
                    'progress': min(99, int(((enabled_pos + 1) / total_types) * 100)) if total_types > 0 else 100,
                    'current_type': ot,
                    'current_type_name': type_name,
                    'total_types': total_types,
                    'current_index': current_index,
                    'message': '已完成: {0} ({1}/{2})'.format(type_name, completed_count, total_types)
                })

        if progress_callback:
            progress_callback({
                'progress': 100,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': total_types,
                'message': '导入完成'
            })

        # [V007.20 2026-07-06] 写 1 条 BATCH_IMPORT summary audit log
        # 背景: import_cascade 内部所有 manage_service.create 都传 skip_audit=True,
        #       不写细粒度 audit (1w+ 行会撞锁). 但导入本身是一次业务事件, 必须有 audit.
        # 修法: import_cascade 返回前写 1 条 BATCH_IMPORT summary, 含
        #       file_path / total_types / total_rows / success_count / failed_count / duration
        # 保护: try/except 兜底, audit 失败不影响 ImportResult 返回
        import time as _v720_time
        _v720_start_time = getattr(self, '_v007_20_import_start', None)
        _v720_duration = (_v720_time.time() - _v720_start_time) if _v720_start_time else 0.0
        try:
            audit_service = None
            executor = getattr(self.manage_service, 'executor', None)
            if executor is not None:
                audit_logger = getattr(executor, 'audit_logger', None)
                if audit_logger is not None:
                    audit_service = getattr(audit_logger, 'audit_service', None)
            if audit_service is not None:
                total_success = sum(
                    len([r for r in v.get('successes', [])])
                    for v in results.values() if isinstance(v, dict)
                )
                total_failed = sum(
                    len([e for e in v.get('errors', [])])
                    for v in results.values() if isinstance(v, dict)
                )
                audit_service.log(
                    object_type='BATCH_IMPORT',
                    object_id=os.path.basename(file_path) if file_path else 'unknown',
                    action='IMPORT',
                    outcome='success' if len(all_errors) == 0 else 'partial',
                    extra_data={
                        'file_path': file_path,
                        'object_types': list(results.keys()),
                        'total_object_types': total_types,
                        'success_count': total_success,
                        'failed_count': total_failed,
                        'duration_seconds': round(_v720_duration, 3),
                        'mode': mode,
                        'conflict_strategy': conflict_strategy,
                    },
                    log_category='BATCH_IMPORT',
                    log_level='INFO',
                )
                logger.info(
                    "[V007.20] BATCH_IMPORT summary audit written: "
                    "file=%s types=%d success=%d failed=%d duration=%.2fs",
                    os.path.basename(file_path) if file_path else 'unknown',
                    total_types, total_success, total_failed, _v720_duration,
                )
        except Exception as _audit_err:
            # audit 写失败不影响 ImportResult 返回
            logger.warning("[V007.20] BATCH_IMPORT summary audit failed (non-fatal): %s", _audit_err)

        # [M3] 导入三段式第 2/3 段：执行结果回写 staging + 生成错误报告。
        # `error_report_path` 从本里程碑起真正赋值（此前恒为空串）。
        error_report_path = ''
        if staging_service and staging_batch_no:
            try:
                staging_service.apply_result(staging_batch_no, results)
                if all_errors:
                    error_report_path = staging_service.write_error_report(
                        staging_batch_no)
            except Exception as _staging_err:
                logger.warning("[Import] staging 结果回写/报告生成失败: %s",
                               _staging_err)

        self._record_import_error_messages(all_errors,
                                           trace_id=self._get_current_trace_id())
        return ImportResult(
            success=len(all_errors) == 0,
            results=results,
            errors=all_errors,
            trace_id=self._get_current_trace_id(),
            errors_truncated=all_errors_truncated,
            error_report_path=error_report_path,
            batch_no=staging_batch_no,
            staging_rows=staging_rows,
        )

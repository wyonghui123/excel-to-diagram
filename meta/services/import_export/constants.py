"""导出 Excel 渲染用共享常量与 Comment 辅助（从 import_export_service.py 拆出）。

本模块承载「导出 Excel 渲染」与 ImportExportService 其余方法共用的
comment 文案常量与 Comment 构造 helper，供两边同时 import，
避免 Mixin 反向依赖 import_export_service 造成循环导入。
"""

from meta.services.import_export_types import _sanitize_xml_string


# [FIX v1.2.43c 2026-06-22] 统一 Comment 创建 helper
# 业务编码列头 comment 包含 key_template 描述（多行内容），默认 Comment 框太小
# 导致用户需要手动拖动才能看到全部内容，体验差
# 解决: 根据内容行数自动调整 Comment 框的 height 和 width
def _make_header_comment(text: str, author: str = "\u7cfb\u7edf"):
    """创建带自适应尺寸的 openpyxl Comment

    [FIX v1.2.43c 2026-06-22] 业务编码列头 comment 包含 key_template 描述，
    默认 Comment 框太小，需要根据内容行数自动调整 height 和 width，
    确保 key_template 等多行内容能完整显示。

    Args:
        text: comment 文本
        author: comment 作者

    Returns:
        openpyxl.comments.Comment 对象
    """
    from openpyxl.comments import Comment
    # 1 行约 60 字符宽度
    # 默认宽度 220（约 3-4 行），高度根据行数自适应
    # key_template 完整信息通常 4-7 行 (描述 + 规则 + 示例)
    sanitized = _sanitize_xml_string(text) if text else ""
    cmt = Comment(sanitized, author)

    # 根据行数调整高度
    line_count = sanitized.count('\n') + 1 if sanitized else 1
    # 每行约 18 单位高度，最小 100，最大 400
    height = max(100, min(400, line_count * 18 + 40))
    # 宽度固定 300（足够显示 ~50 字符/行），用户鼠标悬停时可看到完整内容
    width = 300
    cmt.height = height
    cmt.width = width
    return cmt


# [FIX 2026-06-23] 父对象/FK 对象编码列的统一定义描述 (列头 comment 用)
# 与 _write_meta_section 中"浅绿色"颜色示例文案保持完全一致
# 业务规则: 创建必填 (新增记录时必填), 更新不可变更 (已有记录不可修改)
# [FIX 2026-06-24] 加 "录入的话系统会忽略" 说明
PARENT_FK_COMMENT = "父对象编码或者FK对象编码字段，创建必填，更新不可变更，录入的话系统会忽略"

# [NEW 2026-06-24] 系统填充只读字段 (parent_key_display=true, 如 BO.domain_code/SM.domain_code)
# 这类字段是从父对象自动推导的虚拟字段, 用户不能填也不应该填
# 颜色与 parent_key 一致 (浅绿) 但语义不同, comment 也要区分
READONLY_SYSTEM_COMMENT = "系统填充只读字段，基于父对象自动推导，不可编辑、不可填写"

#: 导入错误全局硬上限（spec FR-006）：单类型 ≤200 由 `_import_sheet` 负责，
#: 级联汇总时再套一层 2000 条总上限，超限置 `errors_truncated=True`。
IMPORT_ERRORS_GLOBAL_CAP = 2000

#: 统一迁移平台（M2）行级导入模式（spec-migration-platform-2026-11-18）
IMPORT_MODES = ('create', 'upsert', 'update_only', 'delete')


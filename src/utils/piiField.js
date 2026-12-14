/**
 * PII 字段前端判定（B2 招聘规格 §5.3：默认掩码 + 按权限揭示）
 *
 * 口径：
 *  - 掩码由后端读面完成（`meta/core/field_masking_service.py` 依 YAML `semantics.pii.mask`
 *    输出 `*******8000` / `[REDACTED]`），前端**不重复脱敏**，只决定是否给「揭示」入口；
 *  - 字段元数据来自 view-config 的 `fields[].semantics.pii`（level / mask / reveal_permission），
 *    与 `meta/core/pii_targets.py` 的权限码派生同源；
 *  - 未声明 `semantics.pii` 的字段一律走原渲染路径（零行为变化）。
 */

/**
 * 取字段的 PII 声明（兼容字段定义与列表列两种载体）
 *
 * @param {object|null|undefined} field - 字段定义（fields[i]）或列表列（columns[i]）
 * @returns {{level?: string, mask?: string, reveal_permission?: string}|null}
 */
export function getPiiRule(field) {
  if (!field || typeof field !== 'object') return null
  const rule = field.semantics?.pii || field.pii
  return rule && typeof rule === 'object' ? rule : null
}

/**
 * 该字段的展示值是否被后端掩码（即需要「揭示」才能看到明文）
 *
 * 只认 `mask` 声明：未声明 mask 的 PII 字段不产生掩码值，揭示也拿不到额外信息。
 */
export function isMaskedPiiField(field) {
  const rule = getPiiRule(field)
  return Boolean(rule && rule.mask)
}

/**
 * 揭示该字段所需的权限码
 *
 * 字段级优先；缺省回落对象级 `semantics.pii.reveal_permission`；
 * 两者都没有时返回空串（调用方据此不展示揭示入口）。
 *
 * @param {object} field - 字段定义
 * @param {object} [objectMeta] - 对象级元数据（含 semantics.pii）
 */
export function resolveRevealPermission(field, objectMeta = null) {
  const rule = getPiiRule(field)
  const fieldPermission = (rule && rule.reveal_permission) || ''
  if (fieldPermission) return fieldPermission
  const objectPii = objectMeta?.semantics?.pii
  return (objectPii && objectPii.reveal_permission) || ''
}

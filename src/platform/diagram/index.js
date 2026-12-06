/**
 * 图表能力包门面（FE-L0 平台基础工具）
 *
 * 定位：服务图表 / 业务对象图表共用的渲染内核，后续作为技术平台基础工具能力模块。
 * 约束：
 *  - 包内不得 import views / stores / services / router（见 test_frontend_layering_guard）
 *  - 业务侧只允许通过 @/platform/diagram 消费，禁止直接引用深层路径
 *
 * P2 阶段：本文件为唯一对外入口；MermaidComponent 及其图表配置
 * （expandLevel / scaleGuard / diagramConfigStore）已物理迁入本目录。
 */
export { default as MermaidComponent } from './MermaidComponent.vue'
export { useDiagnostics } from '@/platform/diagram/mermaid/core/useDiagnostics.js'
export { CATEGORY_CONFIG } from '@/platform/diagram/mermaid/annotation/annotationConfig'
export { getArrowSyntax, sanitizeLabel } from '@/platform/diagram/mermaid/syntax/_shared/arrowHelper.js'
export { preloadEnums } from '@/platform/diagram/mermaid/tooltip/useTooltip.js'
// 分组模型（原 services/groupModel，P1 下沉）：业务侧统一从门面消费
export { GroupType, createGroupId } from './groupModel/types.js'
export {
  buildServiceModuleGroupsFromDomainProducts,
  extractGroupStates,
  applyGroupStates,
  groupStateKey,
} from './groupModel/layoutPanelAdapter.js'
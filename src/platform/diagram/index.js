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
export { useDiagnostics } from '@/composables/useMermaid/core/useDiagnostics.js'
export { CATEGORY_CONFIG } from '@/composables/useMermaid/annotation/annotationConfig'
export { getArrowSyntax, sanitizeLabel } from '@/composables/useMermaid/syntax/_shared/arrowHelper.js'
export { preloadEnums } from '@/composables/useMermaid/tooltip/useTooltip.js'
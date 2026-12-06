/**
 * 图表能力包 - 注解配置入口（纯 JS，无 Vue / 无渲染库依赖）
 *
 * 供对象页等轻量消费者使用，避免经 index.js 引入 MermaidComponent 与渲染库。
 * 约束同 index.js：不得 import views / stores / services / router。
 */
export {
  CATEGORY_CONFIG,
  getCategoryConfig,
  registerCategoryConfig,
  registerCategoryConfigs,
  DEFAULT_CATEGORY,
} from '@/platform/diagram/mermaid/annotation/annotationConfig'
<!--
  MetaListPagination - MetaListPage 分页器
  [2026-12-05 前端分层] 从 MetaListPage.vue 模板 648-662 行拆出。
  父组件仍保留 `<slot name="pagination">`，本组件只作为其默认内容。
-->
<template>
  <div v-if="showPagination" class="pagination-wrapper">
    <el-pagination
      v-model:current-page="pagination.current"
      v-model:page-size="pagination.pageSize"
      :page-sizes="paginationConfig.pageSizes"
      :total="pagination.total"
      :layout="effectivePaginationLayout"
      :pager-count="effectivePagerCount"
      :background="paginationConfig.background"
      @size-change="handlePageSizeChange"
      @current-change="handlePageChange"
    />
  </div>
</template>

<script setup>
defineOptions({ name: 'MetaListPagination' })

defineProps({
  showPagination: Boolean,
  pagination: { type: Object, default: () => ({}) },
  paginationConfig: { type: Object, default: () => ({}) },
  effectivePaginationLayout: String,
  effectivePagerCount: Number,
  handlePageSizeChange: Function,
  handlePageChange: Function,
})
</script>

<style scoped>
.pagination-wrapper {
  display: flex;
  justify-content: flex-end;
  padding: var(--spacing-md);
  background: transparent;
  border-top: 1px solid var(--color-border-light, #ebeef5);
  flex-shrink: 0;
  margin-top: auto;
}

/* ==========================================================================
   [2026-10-13 移动端] 分页器
   ========================================================================== */
@media screen and (max-width: 768px) {
  /* [FIX 2026-10-13] 分页器溢出到屏幕外。
     实测 374px 容器里分页器自身宽 561px，父级 nowrap + 居中导致整块
     溢出后 x=-195。改为窄屏换用更短的 layout(见 effectivePaginationLayout)，
     这里只需允许换行并居中，不再需要隐藏子块 —— 隐藏会把「共 N 条」
     也一起藏掉，用户就完全不知道总量了。 */
  .pagination-wrapper {
    flex-wrap: wrap;
    justify-content: center;
    gap: 8px;
  }

  /* [FIX 2026-10-24 窄屏分页器左侧被裁]
     实测 390 宽：el-pagination 实宽 362px（total 58 + prev 32/左距 16 + pager 216
     + next 32/左距 4），容器仅 358px；360 宽机型容器 328px ⇒ 居中溢出后
     左侧「共 282 条」被卡片裁成「2 条」。
     收紧按钮尺寸与间距（32→28、li 左右 2px→0、prev 左距 16→0、total 12px），
     实测 390 宽降到 306px、360 宽 296px（容器 328px），均可一行放下；
     320 宽再靠下面的 el-pagination 自身换行兜底。 */
  .pagination-wrapper :deep(.el-pagination) {
    /* ≤320 宽（容器 288px）时整条仍差 18px，允许自身换行并限宽，
       total 独占一行，页码组落到第二行，不再溢出到卡片外被裁。 */
    flex-wrap: wrap;
    justify-content: center;
    row-gap: 4px;
    max-width: 100%;
  }

  .pagination-wrapper :deep(.el-pagination__total) {
    font-size: 12px;
  }

  .pagination-wrapper :deep(.btn-prev) {
    margin-left: 0;
  }

  .pagination-wrapper :deep(.btn-prev),
  .pagination-wrapper :deep(.btn-next),
  .pagination-wrapper :deep(.el-pager li) {
    min-width: 28px;
    height: 28px;
    font-size: 12px;
  }

  .pagination-wrapper :deep(.el-pager li) {
    margin: 0;
  }
}
</style>
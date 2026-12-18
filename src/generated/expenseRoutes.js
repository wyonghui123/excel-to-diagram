// AUTO-GENERATED, DO NOT EDIT (source: meta/schemas/expense_*.yaml; tool: meta/tools/gen_expense_ui_config.py)
export default [
  {
    path: "/self-service/expenses",
    name: "self-service-expenses",
    component: () => import("@/views/self-service/ExpensesView.vue"),
    meta: { title: "我的报销", requiresAuth: true }
  },
  {
    path: "/finance/expenses",
    name: "expense-claims",
    component: () => import("@/views/expense/ExpenseClaimsView.vue"),
    meta: { title: "费用报销管理", requiresAuth: true }
  },
  {
    path: "/finance/expense-policies",
    name: "expense-policies",
    component: () => import("@/views/expense/ExpensePoliciesView.vue"),
    meta: { title: "费用政策", requiresAuth: true }
  },
  {
    path: "/finance/expense-payments",
    name: "expense-payments",
    component: () => import("@/views/expense/ExpenseClaimsView.vue"),
    meta: { title: "报销付款", requiresAuth: true }
  },
  {
    path: "/finance/expense-budgets",
    name: "expense-budgets",
    component: () => import("@/views/expense/ExpenseBudgetsView.vue"),
    meta: { title: "费用预算", requiresAuth: true }
  }
]

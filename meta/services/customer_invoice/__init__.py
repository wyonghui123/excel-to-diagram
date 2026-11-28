"""customer_invoice 子包：承载 CustomerInvoiceService 的方法拆分 Mixin 与共享叶子模块。"""

from meta.services.customer_invoice.creation_mixin import InvoiceCreationMixin
from meta.services.customer_invoice.consumption_mixin import ConsumptionSourceMixin
from meta.services.customer_invoice.schedule_mixin import ScheduleSourceMixin

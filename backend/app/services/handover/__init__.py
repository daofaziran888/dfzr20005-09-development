"""过滤停机交接限界上下文。

把过滤设备中断后的两段处置（过滤班停机交接、浓缩班接料领料）收敛到一个独立上下文中，
不与 18 个通用登记模块共用资源路由：这里需要重量守恒、按原桶分账、凭证幂等受理等
强领域规则，通用 CRUD 骨架无法表达。
"""
from app.services.handover.errors import HandoverError
from app.services.handover.handover import HandoverService
from app.services.handover.weights import Weight, to_weight, weight_float

__all__ = [
    "Weight",
    "to_weight",
    "weight_float",
    "HandoverService",
    "HandoverError",
]

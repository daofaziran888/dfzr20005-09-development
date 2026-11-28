"""停机交接上下文的共享单例：过滤班与浓缩班服务操作同一份内存账本。"""
from __future__ import annotations

from app.services.handover.concentrate import ConcentrateService
from app.services.handover.handover import HandoverService

# 全局唯一实例，保证两个班组看到的是同一批桶、同一套凭证与领料重量。
handover_service = HandoverService()
concentrate_service = ConcentrateService(handover_service)

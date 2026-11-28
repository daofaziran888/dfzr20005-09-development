"""业务路由汇总：通用模块共用一套资源路由，停机交接走专用路由，由各自领域服务分派。"""
from __future__ import annotations

from app.routers import handover, resource

# handover 为 /api/handover/* 固定前缀，resource 为 /api/{module} 动态路由，
# 固定前缀不会被动态路由抢占，二者可同时注册。
ROUTERS = [handover, resource]

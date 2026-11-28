"""过滤停机交接专用路由。

与通用 /api/{module} 资源路由并列，路径统一加 /api/handover 前缀；
领域规则全部在 handover 服务里，路由层只做协议翻译和异常转状态码。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.handover_schemas import (
    BackupFailIn,
    HandoverIn,
    HandoverResult,
    IdemIn,
    PickIn,
    SupplementIn,
)
from app.services.handover.errors import HandoverError
from app.services.handover.runtime import concentrate_service, handover_service

router = APIRouter(prefix="/api/handover", tags=["过滤停机交接"])


def _ok(message: str, data: dict) -> HandoverResult:
    return HandoverResult(ok=True, message=message, data=data)


def _run(action):
    """统一把领域异常翻译成 400，保留中文业务说明。"""
    try:
        return action()
    except HandoverError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------- 总览 / 查询 ----------------------------

@router.get("/overview", response_model=HandoverResult)
def overview() -> HandoverResult:
    data = {
        "handovers": handover_service.list_handovers(),
        "vouchers": handover_service.list_vouchers(),
        "applications": handover_service.list_applications(),
        "picks": handover_service.list_picks(),
    }
    return _ok("停机交接账本总览", data)


@router.get("/handovers/{handover_id}", response_model=HandoverResult)
def get_handover(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "停机交接单详情",
        {"handover": handover_service.get_handover(handover_id)},
    ))


@router.get("/handovers/{handover_id}/vouchers", response_model=HandoverResult)
def handover_vouchers(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "交接单接料凭证",
        {"vouchers": handover_service.list_vouchers(handover_id)},
    ))


@router.get("/handovers/{handover_id}/applications", response_model=HandoverResult)
def handover_applications(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "交接单接料申请",
        {"applications": handover_service.list_applications(handover_id)},
    ))


# ---------------------------- 过滤班：停机交接 ----------------------------

@router.post("/handovers", response_model=HandoverResult)
def register_handover(payload: HandoverIn) -> HandoverResult:
    def action():
        result = handover_service.register_handover(
            batch_no=payload.batch_no,
            buckets=[bucket.model_dump() for bucket in payload.buckets],
            reason=payload.reason or "",
            operator=payload.operator or "",
            idem_key=payload.idem_key or "",
        )
        # 登记后自动形成首次接料申请，浓缩班即可准备领料。
        application = handover_service.open_initial_application(result["id"])
        return _ok("停机交接已登记，已生成浓缩接料凭证与首次接料申请",
                   {"handover": result, "application": application})
    return _run(action)


@router.post("/handovers/{handover_id}/backup/restore", response_model=HandoverResult)
def restore_backup(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "备用过滤工位已恢复",
        {"handover": handover_service.restore_backup_station(handover_id)},
    ))


@router.post("/handovers/{handover_id}/backup/supplement", response_model=HandoverResult)
def supplement(handover_id: int, payload: SupplementIn) -> HandoverResult:
    return _run(lambda: _ok(
        "备用工位补过滤完成，已补开接料凭证",
        handover_service.supplement_filter(
            handover_id, payload.bucket_code, payload.amount,
            idem_key=payload.idem_key or "",
        ),
    ))


@router.post("/handovers/{handover_id}/backup/fail", response_model=HandoverResult)
def fail_backup(handover_id: int, payload: BackupFailIn) -> HandoverResult:
    return _run(lambda: _ok(
        "备用工位再次失败已登记，已接收重量继续有效",
        {"handover": handover_service.fail_backup_station(handover_id, payload.reason)},
    ))


@router.post("/handovers/{handover_id}/backup/reset", response_model=HandoverResult)
def reset_backup(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "备用工位已排查复位，可重新恢复并补处理留待重试的桶",
        {"handover": handover_service.reset_backup_station(handover_id)},
    ))


@router.post("/handovers/{handover_id}/reschedule", response_model=HandoverResult)
def reschedule(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "未过滤余量已重新安排",
        handover_service.reschedule_remaining(handover_id),
    ))


@router.post("/handovers/{handover_id}/applications/reissue", response_model=HandoverResult)
def reissue_application(handover_id: int, payload: IdemIn) -> HandoverResult:
    return _run(lambda: _ok(
        "接料申请已重发",
        {"application": handover_service.reissue_receipt_application(
            handover_id, idem_key=payload.idem_key or "")},
    ))


# ---------------------------- 浓缩班：受理 / 领料 / 核对 ----------------------------

@router.post("/vouchers/{voucher_id}/accept", response_model=HandoverResult)
def accept_voucher(voucher_id: int, payload: IdemIn) -> HandoverResult:
    return _run(lambda: _ok(
        "接料凭证已受理",
        {"voucher": concentrate_service.accept_voucher(
            voucher_id, idem_key=payload.idem_key or "")},
    ))


@router.post("/applications/{application_id}/accept", response_model=HandoverResult)
def accept_application(application_id: int, payload: IdemIn) -> HandoverResult:
    return _run(lambda: _ok(
        "接料申请已受理",
        {"application": concentrate_service.accept_application(
            application_id, idem_key=payload.idem_key or "")},
    ))


@router.post("/vouchers/{voucher_id}/pick", response_model=HandoverResult)
def pick_material(voucher_id: int, payload: PickIn) -> HandoverResult:
    return _run(lambda: _ok(
        "浓缩实领已关联凭证",
        concentrate_service.pick_material(
            voucher_id, payload.amount, idem_key=payload.idem_key),
    ))


@router.get("/handovers/{handover_id}/rework", response_model=HandoverResult)
def rework_reconciliation(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "返工/待处置核对结果",
        concentrate_service.rework_reconciliation(handover_id),
    ))


@router.get("/handovers/{handover_id}/reconciliation", response_model=HandoverResult)
def material_reconciliation(handover_id: int) -> HandoverResult:
    return _run(lambda: _ok(
        "全量重量对账结果",
        concentrate_service.material_reconciliation(handover_id),
    ))

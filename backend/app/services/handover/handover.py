"""过滤班停机交接服务。

职责边界（过滤班侧）：
- 班长登记停机交接，把同一批过滤分桶处置：已过滤 / 半过滤 / 未开工；
- 已通过完整过滤的重量开成「浓缩接料凭证」，未完整过滤的重量只能进返工/待处置；
- 备用过滤机恢复一个工位后补处理一部分，补出的合格重量再开凭证；
- 备用工位再次失败时，已接收重量继续有效，未开工桶登记原因后留待重试。

不变量（每次写操作后都会复核）：
1. 每个原桶：已过滤 + 返工 + 待处置 == 原桶重量，所有分账都能对回原桶；
2. 凭证只承接「已过滤」重量，未完整过滤的蜜不会以已过滤重量被浓缩接收；
3. 重复受理（同一幂等键）只回显原结果，绝不增大可接料重量。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.services.handover.errors import HandoverError
from app.services.handover.weights import ZERO, to_weight, weight_float

# 分段处置状态
SEG_DONE = "已过滤"        # 整桶已通过完整过滤
SEG_HALF = "半过滤"        # 做到一半，设备中断
SEG_IDLE = "未开工"        # 尚未开始过滤

# 桶内重量去向
DEST_FILTERED = "filtered"   # 已完整过滤，可开接料凭证
DEST_REWORK = "rework"       # 过滤失败，须交回过滤班返工
DEST_PENDING = "pending"     # 待处置/待重试，尚未形成结论

# 备用工位状态
BACKUP_IDLE = "未恢复"
BACKUP_RUNNING = "运行中"
BACKUP_FAILED = "再次失败"

# 申请单状态
APP_OPEN = "待受理"
APP_ACCEPTED = "已受理"
APP_REISSUED = "已重发"

# 凭证 / 领料状态
VOUCHER_OPEN = "可接料"
VOUCHER_CLOSED = "已结项"
PICK_DONE = "已领料"


def _kg(value: Any) -> Decimal:
    try:
        return to_weight(value if value is not None else 0)
    except ValueError as exc:
        raise HandoverError(str(exc)) from exc


class HandoverService:
    """停机交接聚合根：持有交接批、桶分账、凭证、申请与备用工位状态。"""

    def __init__(self) -> None:
        self._handovers: list[dict[str, Any]] = []
        self._vouchers: list[dict[str, Any]] = []
        self._applications: list[dict[str, Any]] = []
        self._picks: list[dict[str, Any]] = []
        self._idem: dict[str, dict[str, Any]] = {}
        self._seq_handover = 0
        self._seq_voucher = 0
        self._seq_application = 0
        self._seq_pick = 0

    # ============================ 查询 ============================

    def list_handovers(self) -> list[dict[str, Any]]:
        return [self._serialize_handover(item) for item in self._handovers]

    def get_handover(self, handover_id: int) -> dict[str, Any]:
        handover = self._find_handover(handover_id)
        return self._serialize_handover(handover)

    def get_bucket(self, handover_id: int, bucket_code: str) -> dict[str, Any]:
        bucket = self._find_bucket(handover_id, bucket_code)
        return self._serialize_bucket(bucket)

    def list_vouchers(self, handover_id: int | None = None) -> list[dict[str, Any]]:
        rows = self._vouchers
        if handover_id is not None:
            rows = [row for row in rows if row["handover_id"] == handover_id]
        return [self._serialize_voucher(row) for row in rows]

    def list_applications(self, handover_id: int | None = None) -> list[dict[str, Any]]:
        rows = self._applications
        if handover_id is not None:
            rows = [row for row in rows if row["handover_id"] == handover_id]
        return [self._serialize_application(row) for row in rows]

    def list_picks(self, handover_id: int | None = None) -> list[dict[str, Any]]:
        rows = self._picks
        if handover_id is not None:
            rows = [row for row in rows if row["handover_id"] == handover_id]
        return [self._serialize_pick(row) for row in rows]

    # ============================ 过滤班：登记停机交接 ============================

    def register_handover(
        self,
        batch_no: str,
        buckets: list[dict[str, Any]],
        *,
        reason: str = "",
        operator: str = "",
        idem_key: str = "",
    ) -> dict[str, Any]:
        """班长登记停机改流：按桶声明原重与已过滤重量，服务自动完成三段分账。"""
        key = f"register:{idem_key}" if idem_key else ""
        if key and key in self._idem:
            return self._idem[key]

        batch_no = str(batch_no or "").strip()
        if not batch_no:
            raise HandoverError("交接批次号不能为空")
        if any(item["batch_no"] == batch_no for item in self._handovers):
            raise HandoverError(f"交接批次 {batch_no} 已登记，不能重复登记")
        if not buckets:
            raise HandoverError("至少登记一个待过滤蜜桶")

        self._seq_handover += 1
        handover: dict[str, Any] = {
            "id": self._seq_handover,
            "batch_no": batch_no,
            "reason": reason or "过滤设备中断，停机改流",
            "operator": operator or "过滤班长",
            "backup_station": BACKUP_IDLE,
            "failure_reason": "",
            "buckets": [],
            "status": "已交接",
        }
        seen_codes: set[str] = set()
        for raw in buckets:
            code = str(raw.get("bucket_code") or "").strip()
            if not code:
                raise HandoverError("蜜桶编号不能为空")
            if code in seen_codes:
                raise HandoverError(f"蜜桶 {code} 在同一交接单内重复登记")
            seen_codes.add(code)

            original = _kg(raw.get("original_weight"))
            if original <= ZERO:
                raise HandoverError(f"蜜桶 {code} 原桶重量必须大于 0")
            filtered = _kg(raw.get("filtered_weight"))
            if filtered > original:
                raise HandoverError(
                    f"蜜桶 {code} 已过滤重量 {filtered}kg 超过原桶重量 {original}kg"
                )

            if filtered == original:
                segment, rework, pending = SEG_DONE, ZERO, ZERO
            elif filtered == ZERO:
                segment, rework, pending = SEG_IDLE, ZERO, original
            else:
                segment = SEG_HALF
                rework = original - filtered
                pending = ZERO

            bucket = {
                "bucket_code": code,
                "segment": segment,
                "original_weight": original,
                "filtered_weight": filtered,
                "rework_weight": rework,
                "pending_weight": pending,
                "history": [{
                    "action": "停机交接",
                    "segment": segment,
                    "filtered": weight_float(filtered),
                    "rework": weight_float(rework),
                    "pending": weight_float(pending),
                    "note": raw.get("note", ""),
                }],
            }
            handover["buckets"].append(bucket)
            self._assert_bucket_conservation(handover, bucket)

        # 登记即改流：每段已通过完整过滤的重量都开成浓缩接料凭证；
        # 返工/待处置重量不进凭证，确保未完整过滤的蜜不会被浓缩工序按已过滤接收。
        for bucket in handover["buckets"]:
            if bucket["filtered_weight"] > ZERO:
                self._open_voucher(handover, bucket, bucket["filtered_weight"],
                                   source="停机交接已过滤")
        self._handovers.append(handover)
        result = self._serialize_handover(handover)
        if key:
            self._idem[key] = result
        return result

    # ============================ 过滤班：备用工位恢复并补处理 ============================

    def restore_backup_station(self, handover_id: int) -> dict[str, Any]:
        """备用过滤机恢复一个工位，准备补处理返工/待处置余量。"""
        handover = self._find_handover(handover_id)
        if handover["backup_station"] == BACKUP_FAILED:
            raise HandoverError("备用工位已再次失败，须先排查复位后才能重新恢复")
        handover["backup_station"] = BACKUP_RUNNING
        handover["failure_reason"] = ""
        return self._serialize_handover(handover)

    def reset_backup_station(self, handover_id: int) -> dict[str, Any]:
        """排查复位：把再次失败的工位退回未恢复，清空故障原因，为留待重试的桶让出重试入口。"""
        handover = self._find_handover(handover_id)
        if handover["backup_station"] != BACKUP_FAILED:
            raise HandoverError("只有再次失败的备用工位才需要排查复位")
        handover["backup_station"] = BACKUP_IDLE
        handover["failure_reason"] = ""
        return self._serialize_handover(handover)

    def supplement_filter(
        self,
        handover_id: int,
        bucket_code: str,
        amount: Any,
        *,
        idem_key: str = "",
    ) -> dict[str, Any]:
        """备用工位对指定桶补过滤；补出的合格重量转入已过滤并新开接料凭证。"""
        key = f"supplement:{idem_key}" if idem_key else ""
        if key and key in self._idem:
            return self._idem[key]

        handover = self._find_handover(handover_id)
        bucket = self._find_bucket(handover_id, bucket_code)
        if handover["backup_station"] != BACKUP_RUNNING:
            raise HandoverError("备用过滤工位未处于运行中，无法补处理")

        amount_dec = _kg(amount)
        if amount_dec <= ZERO:
            raise HandoverError("补过滤重量必须大于 0")
        available = bucket["rework_weight"] + bucket["pending_weight"]
        if amount_dec > available:
            raise HandoverError(
                f"蜜桶 {bucket_code} 待补处理余量仅 {weight_float(available)}kg，"
                f"不能补过滤 {weight_float(amount_dec)}kg"
            )

        # 优先消化返工重量，再消化待处置重量；二者都来自「未完整过滤」部分。
        from_rework = min(amount_dec, bucket["rework_weight"])
        from_pending = amount_dec - from_rework
        bucket["rework_weight"] -= from_rework
        bucket["pending_weight"] -= from_pending
        bucket["filtered_weight"] += amount_dec
        if bucket["filtered_weight"] == bucket["original_weight"]:
            bucket["segment"] = SEG_DONE
        else:
            bucket["segment"] = SEG_HALF
        bucket["history"].append({
            "action": "备用工位补过滤",
            "segment": bucket["segment"],
            "filtered": weight_float(amount_dec),
            "rework": weight_float(-from_rework),
            "pending": weight_float(-from_pending),
            "note": f"返工转出 {weight_float(from_rework)}kg，待处置转出 {weight_float(from_pending)}kg",
        })
        self._assert_bucket_conservation(handover, bucket)

        voucher = self._open_voucher(handover, bucket, amount_dec, source="备用工位补过滤")
        result = {
            "handover": self._serialize_handover(handover),
            "voucher": self._serialize_voucher(voucher),
        }
        if key:
            self._idem[key] = result
        return result

    def fail_backup_station(self, handover_id: int, reason: str) -> dict[str, Any]:
        """备用工位再次失败：已接收重量继续有效，未开工桶登记原因留待重试。"""
        handover = self._find_handover(handover_id)
        if handover["backup_station"] != BACKUP_RUNNING:
            raise HandoverError("备用工位当前未运行，不存在再次失败")
        handover["backup_station"] = BACKUP_FAILED
        handover["failure_reason"] = reason or "备用工位再次故障"

        for bucket in handover["buckets"]:
            if bucket["segment"] == SEG_IDLE and bucket["pending_weight"] > ZERO:
                bucket["history"].append({
                    "action": "备用工位再次失败",
                    "segment": bucket["segment"],
                    "filtered": 0.0,
                    "rework": 0.0,
                    "pending": weight_float(bucket["pending_weight"]),
                    "note": handover["failure_reason"],
                })
        return self._serialize_handover(handover)

    def reschedule_remaining(self, handover_id: int) -> dict[str, Any]:
        """重新安排未过滤余量：返工余量回过滤班，待处置余量留待备用工位重试。"""
        handover = self._find_handover(handover_id)
        rework_rows: list[dict[str, Any]] = []
        retry_rows: list[dict[str, Any]] = []
        for bucket in handover["buckets"]:
            if bucket["rework_weight"] > ZERO:
                rework_rows.append({
                    "bucket_code": bucket["bucket_code"],
                    "rework_weight": weight_float(bucket["rework_weight"]),
                })
                bucket["history"].append({
                    "action": "余量重排-返工",
                    "segment": bucket["segment"],
                    "filtered": 0.0,
                    "rework": weight_float(bucket["rework_weight"]),
                    "pending": 0.0,
                    "note": "交回过滤班返工",
                })
            if bucket["pending_weight"] > ZERO:
                retry_rows.append({
                    "bucket_code": bucket["bucket_code"],
                    "pending_weight": weight_float(bucket["pending_weight"]),
                    "note": handover["failure_reason"] or "待备用工位恢复后重试",
                })
                bucket["history"].append({
                    "action": "余量重排-待重试",
                    "segment": bucket["segment"],
                    "filtered": 0.0,
                    "rework": 0.0,
                    "pending": weight_float(bucket["pending_weight"]),
                    "note": "留待重试",
                })
        return {
            "handover_id": handover_id,
            "return_to_filter": rework_rows,
            "wait_retry": retry_rows,
        }

    # ============================ 过滤班：重发接料申请 ============================

    def reissue_receipt_application(
        self,
        handover_id: int,
        *,
        idem_key: str = "",
    ) -> dict[str, Any]:
        """把当前全部可接料凭证重新汇总成一份接料申请，供浓缩班重新受理。

        重发只引用已开凭证，不会凭空增加可接料重量；同一幂等键重复调用回原申请。
        """
        key = f"reissue:{idem_key}" if idem_key else ""
        if key and key in self._idem:
            return self._idem[key]

        handover = self._find_handover(handover_id)
        open_vouchers = [
            row for row in self._vouchers
            if row["handover_id"] == handover_id and row["status"] == VOUCHER_OPEN
        ]
        if not open_vouchers:
            raise HandoverError("当前没有可接料凭证，无法重发接料申请")
        # 历史申请（无论待受理还是已受理）一律标记为已重发，保留受理痕迹但不再作为有效申请。
        for app in self._applications:
            if app["handover_id"] == handover_id and app["status"] != APP_REISSUED:
                app["status"] = APP_REISSUED

        application = self._build_application(handover, open_vouchers, kind="重发接料申请")
        result = self._serialize_application(application)
        if key:
            self._idem[key] = result
        return result

    # ============================ 内部装配 ============================

    def _open_voucher(
        self,
        handover: dict[str, Any],
        bucket: dict[str, Any],
        amount: Decimal,
        *,
        source: str,
    ) -> dict[str, Any]:
        self._seq_voucher += 1
        voucher = {
            "id": self._seq_voucher,
            "voucher_no": f"CCV-{handover['id']}-{self._seq_voucher:03d}",
            "handover_id": handover["id"],
            "batch_no": handover["batch_no"],
            "source": source,
            "status": VOUCHER_OPEN,
            "accepted": False,
            "received_weight": ZERO,       # 浓缩班已实领重量
            "lines": [{
                "bucket_code": bucket["bucket_code"],
                "filtered_weight": amount,  # 只承接已完整过滤重量
                "picked_weight": ZERO,
            }],
        }
        self._vouchers.append(voucher)
        return voucher

    def _build_application(
        self,
        handover: dict[str, Any],
        vouchers: list[dict[str, Any]],
        *,
        kind: str,
    ) -> dict[str, Any]:
        self._seq_application += 1
        total = ZERO
        lines: list[dict[str, Any]] = []
        for voucher in vouchers:
            for line in voucher["lines"]:
                remain = line["filtered_weight"] - line["picked_weight"]
                if remain <= ZERO:
                    continue
                total += remain
                lines.append({
                    "voucher_id": voucher["id"],
                    "voucher_no": voucher["voucher_no"],
                    "bucket_code": line["bucket_code"],
                    "available_weight": remain,
                })
        application = {
            "id": self._seq_application,
            "handover_id": handover["id"],
            "batch_no": handover["batch_no"],
            "kind": kind,
            "status": APP_OPEN,
            "total_weight": total,
            "lines": lines,
        }
        self._applications.append(application)
        return application

    def open_initial_application(self, handover_id: int) -> dict[str, Any]:
        """登记交接后，按已开凭证生成首次接料申请（浓缩班据此领料）。"""
        handover = self._find_handover(handover_id)
        vouchers = [
            row for row in self._vouchers
            if row["handover_id"] == handover_id and row["status"] == VOUCHER_OPEN
        ]
        if not vouchers:
            raise HandoverError("当前没有可接料凭证，无法生成接料申请")
        return self._serialize_application(
            self._build_application(handover, vouchers, kind="首次接料申请")
        )

    def _find_handover(self, handover_id: int) -> dict[str, Any]:
        for handover in self._handovers:
            if handover["id"] == handover_id:
                return handover
        raise HandoverError(f"停机交接单 {handover_id} 不存在")

    def _find_bucket(self, handover_id: int, bucket_code: str) -> dict[str, Any]:
        handover = self._find_handover(handover_id)
        for bucket in handover["buckets"]:
            if bucket["bucket_code"] == bucket_code:
                return bucket
        raise HandoverError(f"交接单 {handover_id} 下不存在蜜桶 {bucket_code}")

    def _assert_bucket_conservation(
        self, handover: dict[str, Any], bucket: dict[str, Any]
    ) -> None:
        total = (
            bucket["filtered_weight"] + bucket["rework_weight"] + bucket["pending_weight"]
        )
        if total != bucket["original_weight"]:
            raise HandoverError(
                f"蜜桶 {bucket['bucket_code']} 重量不守恒："
                f"已过滤 {bucket['filtered_weight']} + 返工 {bucket['rework_weight']} "
                f"+ 待处置 {bucket['pending_weight']} != 原桶 {bucket['original_weight']}"
            )

    # ============================ 序列化 ============================

    def _serialize_handover(self, item: dict[str, Any]) -> dict[str, Any]:
        buckets = [self._serialize_bucket(bucket) for bucket in item["buckets"]]
        return {
            "id": item["id"],
            "batch_no": item["batch_no"],
            "reason": item["reason"],
            "operator": item["operator"],
            "status": item["status"],
            "backup_station": item["backup_station"],
            "failure_reason": item["failure_reason"],
            "buckets": buckets,
            "summary": {
                "original_total": weight_float(
                    sum((b["original_weight"] for b in item["buckets"]), ZERO)
                ),
                "filtered_total": weight_float(
                    sum((b["filtered_weight"] for b in item["buckets"]), ZERO)
                ),
                "rework_total": weight_float(
                    sum((b["rework_weight"] for b in item["buckets"]), ZERO)
                ),
                "pending_total": weight_float(
                    sum((b["pending_weight"] for b in item["buckets"]), ZERO)
                ),
            },
        }

    def _serialize_bucket(self, bucket: dict[str, Any]) -> dict[str, Any]:
        return {
            "bucket_code": bucket["bucket_code"],
            "segment": bucket["segment"],
            "original_weight": weight_float(bucket["original_weight"]),
            "filtered_weight": weight_float(bucket["filtered_weight"]),
            "rework_weight": weight_float(bucket["rework_weight"]),
            "pending_weight": weight_float(bucket["pending_weight"]),
            "history": bucket["history"],
        }

    def _serialize_voucher(self, voucher: dict[str, Any]) -> dict[str, Any]:
        lines = [{
            "bucket_code": line["bucket_code"],
            "filtered_weight": weight_float(line["filtered_weight"]),
            "picked_weight": weight_float(line["picked_weight"]),
            "remaining_weight": weight_float(line["filtered_weight"] - line["picked_weight"]),
        } for line in voucher["lines"]]
        return {
            "id": voucher["id"],
            "voucher_no": voucher["voucher_no"],
            "handover_id": voucher["handover_id"],
            "batch_no": voucher["batch_no"],
            "source": voucher["source"],
            "status": voucher["status"],
            "received_weight": weight_float(voucher["received_weight"]),
            "total_weight": weight_float(
                sum((line["filtered_weight"] for line in voucher["lines"]), ZERO)
            ),
            "lines": lines,
        }

    def _serialize_application(self, app: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": app["id"],
            "handover_id": app["handover_id"],
            "batch_no": app["batch_no"],
            "kind": app["kind"],
            "status": app["status"],
            "total_weight": weight_float(app["total_weight"]),
            "lines": [{
                "voucher_id": line["voucher_id"],
                "voucher_no": line["voucher_no"],
                "bucket_code": line["bucket_code"],
                "available_weight": weight_float(line["available_weight"]),
            } for line in app["lines"]],
        }

    def _serialize_pick(self, pick: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": pick["id"],
            "pick_no": pick["pick_no"],
            "handover_id": pick["handover_id"],
            "voucher_id": pick["voucher_id"],
            "voucher_no": pick["voucher_no"],
            "idem_key": pick["idem_key"],
            "status": pick["status"],
            "actual_weight": weight_float(pick["actual_weight"]),
            "lines": [{
                "bucket_code": line["bucket_code"],
                "picked_weight": weight_float(line["picked_weight"]),
            } for line in pick["lines"]],
        }

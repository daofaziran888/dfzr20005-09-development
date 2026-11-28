"""浓缩工序接料/领料服务。

职责边界（浓缩班侧）：
- 受理过滤班开的「浓缩接料凭证」，只有可接料凭证能进入浓缩；
- 实领重量必须关联到具体凭证，且不能超过凭证内已过滤余量；
- 同一领料请求（幂等键）重复提交只回显原领料单，绝不增大可接料/已接收重量；
- 随时核对哪一部分仍须交回过滤班返工。

关键防线：浓缩只能消费凭证上的「已过滤」重量。未完整过滤的蜜停留在返工/待处置账上，
永远不会通过凭证进入浓缩，从数据结构上杜绝「以已过滤重量接收未过滤蜜」。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.services.handover.errors import HandoverError
from app.services.handover.handover import (
    APP_ACCEPTED,
    APP_OPEN,
    PICK_DONE,
    VOUCHER_CLOSED,
    VOUCHER_OPEN,
    HandoverService,
)
from app.services.handover.weights import ZERO, to_weight, weight_float


class ConcentrateService:
    def __init__(self, handover_service: HandoverService) -> None:
        self._handovers = handover_service

    # ============================ 凭证受理（幂等） ============================

    def accept_voucher(self, voucher_id: int, *, idem_key: str = "") -> dict[str, Any]:
        """浓缩班接收一张接料凭证；重复受理不改变任何重量。"""
        idem_key = (idem_key or f"voucher-{voucher_id}").strip()
        key = f"accept:{idem_key}"
        if key in self._handovers._idem:
            return self._handovers._idem[key]

        voucher = self._find_voucher(voucher_id)
        if voucher["status"] != VOUCHER_OPEN:
            # 已受理/已结项的凭证重复受理：幂等回显，不报错、不增量。
            result = self._handovers._serialize_voucher(voucher)
            self._handovers._idem[key] = result
            return result

        voucher["status"] = VOUCHER_OPEN  # 受理后仍可领料，状态保留「可接料」
        voucher["accepted"] = True
        # 关联的待受理申请一并置为已受理。
        for app in self._handovers._applications:
            if app["status"] == APP_OPEN and any(
                line["voucher_id"] == voucher_id for line in app["lines"]
            ):
                app["status"] = APP_ACCEPTED

        result = self._handovers._serialize_voucher(voucher)
        self._handovers._idem[key] = result
        return result

    def accept_application(self, application_id: int, *, idem_key: str = "") -> dict[str, Any]:
        """按接料申请一次性受理其全部凭证（浓缩班准备领料时确认）。"""
        application = self._find_application(application_id)
        idem_key = (idem_key or f"application-{application_id}").strip()
        key = f"accept-app:{idem_key}"
        if key in self._handovers._idem:
            return self._handovers._idem[key]

        voucher_ids = {line["voucher_id"] for line in application["lines"]}
        for voucher in self._handovers._vouchers:
            if voucher["id"] in voucher_ids and voucher["status"] == VOUCHER_OPEN:
                voucher["accepted"] = True
        application["status"] = APP_ACCEPTED
        result = self._handovers._serialize_application(application)
        self._handovers._idem[key] = result
        return result

    # ============================ 实领重量关联凭证（幂等） ============================

    def pick_material(
        self,
        voucher_id: int,
        amount: Any,
        *,
        idem_key: str,
    ) -> dict[str, Any]:
        """浓缩班实领：把实领重量挂到凭证上，逐桶扣减已过滤余量。

        - 实领重量不得超过凭证可接料余量；
        - 同一 idem_key 重复提交回显原领料单，已接收重量不重复增加；
        - 凭证余量领尽自动结项。
        """
        idem_key = str(idem_key or "").strip()
        if not idem_key:
            raise HandoverError("领料必须携带幂等键，防止重复受理增大接料重量")
        key = f"pick:{idem_key}"
        if key in self._handovers._idem:
            return self._handovers._idem[key]

        voucher = self._find_voucher(voucher_id)
        if voucher["status"] not in (VOUCHER_OPEN, VOUCHER_CLOSED):
            raise HandoverError(f"凭证 {voucher['voucher_no']} 当前状态不可领料")

        try:
            amount_dec = to_weight(amount)
        except ValueError as exc:
            raise HandoverError(str(exc)) from exc
        if amount_dec <= ZERO:
            raise HandoverError("实领重量必须大于 0")

        remaining = sum(
            (line["filtered_weight"] - line["picked_weight"] for line in voucher["lines"]),
            ZERO,
        )
        if amount_dec > remaining:
            raise HandoverError(
                f"实领 {weight_float(amount_dec)}kg 超过凭证 {voucher['voucher_no']} "
                f"可接料余量 {weight_float(remaining)}kg，未完整过滤的蜜不能按已过滤重量接收"
            )

        # 按凭证行（原桶）顺序扣减，保证实领重量能对回具体原桶。
        allocated = amount_dec
        pick_lines: list[dict[str, Any]] = []
        for line in voucher["lines"]:
            if allocated <= ZERO:
                break
            line_remain = line["filtered_weight"] - line["picked_weight"]
            take = min(allocated, line_remain)
            line["picked_weight"] += take
            voucher["received_weight"] += take
            allocated -= take
            pick_lines.append({
                "bucket_code": line["bucket_code"],
                "picked_weight": take,
            })

        if voucher["received_weight"] == sum(
            (line["filtered_weight"] for line in voucher["lines"]), ZERO
        ):
            voucher["status"] = VOUCHER_CLOSED

        self._handovers._seq_pick += 1
        pick = {
            "id": self._handovers._seq_pick,
            "pick_no": f"PICK-{voucher['handover_id']}-{self._handovers._seq_pick:03d}",
            "handover_id": voucher["handover_id"],
            "voucher_id": voucher_id,
            "voucher_no": voucher["voucher_no"],
            "idem_key": idem_key,
            "status": PICK_DONE,
            "actual_weight": amount_dec,
            "lines": pick_lines,
        }
        self._handovers._picks.append(pick)
        result = {
            "pick": self._handovers._serialize_pick(pick),
            "voucher": self._handovers._serialize_voucher(voucher),
        }
        self._handovers._idem[key] = result
        return result

    # ============================ 返工核对 / 对账 ============================

    def rework_reconciliation(self, handover_id: int) -> dict[str, Any]:
        """浓缩班核对：哪些重量仍须交回过滤班返工，哪些待处置重试。"""
        handover = self._handovers._find_handover(handover_id)
        return_to_filter: list[dict[str, Any]] = []
        wait_retry: list[dict[str, Any]] = []
        rework_sum = ZERO
        pending_sum = ZERO
        for bucket in handover["buckets"]:
            if bucket["rework_weight"] > ZERO:
                return_to_filter.append({
                    "bucket_code": bucket["bucket_code"],
                    "rework_weight": weight_float(bucket["rework_weight"]),
                })
                rework_sum += bucket["rework_weight"]
            if bucket["pending_weight"] > ZERO:
                wait_retry.append({
                    "bucket_code": bucket["bucket_code"],
                    "pending_weight": weight_float(bucket["pending_weight"]),
                })
                pending_sum += bucket["pending_weight"]
        return {
            "handover_id": handover_id,
            "batch_no": handover["batch_no"],
            "return_to_filter": return_to_filter,
            "wait_retry": wait_retry,
            "rework_total": weight_float(rework_sum),
            "pending_total": weight_float(pending_sum),
        }

    def material_reconciliation(self, handover_id: int) -> dict[str, Any]:
        """全量对账：原桶重量 == 浓缩已领 + 凭证在途 + 返工 + 待处置，逐桶可对回。"""
        handover = self._handovers._find_handover(handover_id)
        picked_by_bucket: dict[str, Decimal] = {}
        receivable_by_bucket: dict[str, Decimal] = {}
        for voucher in self._handovers._vouchers:
            if voucher["handover_id"] != handover_id:
                continue
            for line in voucher["lines"]:
                code = line["bucket_code"]
                picked_by_bucket[code] = picked_by_bucket.get(code, ZERO) + line["picked_weight"]
                receivable_by_bucket[code] = (
                    receivable_by_bucket.get(code, ZERO)
                    + line["filtered_weight"] - line["picked_weight"]
                )

        bucket_rows: list[dict[str, Any]] = []
        for bucket in handover["buckets"]:
            code = bucket["bucket_code"]
            picked = picked_by_bucket.get(code, ZERO)
            on_voucher = receivable_by_bucket.get(code, ZERO)
            accounted = picked + on_voucher + bucket["rework_weight"] + bucket["pending_weight"]
            bucket_rows.append({
                "bucket_code": code,
                "segment": bucket["segment"],
                "original_weight": weight_float(bucket["original_weight"]),
                "concentrate_picked": weight_float(picked),
                "voucher_remaining": weight_float(on_voucher),
                "rework_weight": weight_float(bucket["rework_weight"]),
                "pending_weight": weight_float(bucket["pending_weight"]),
                "balanced": accounted == bucket["original_weight"],
            })
        original_total = sum((b["original_weight"] for b in handover["buckets"]), ZERO)
        picked_total = sum(picked_by_bucket.values(), ZERO)
        voucher_total = sum(receivable_by_bucket.values(), ZERO)
        rework_total = sum((b["rework_weight"] for b in handover["buckets"]), ZERO)
        pending_total = sum((b["pending_weight"] for b in handover["buckets"]), ZERO)
        return {
            "handover_id": handover_id,
            "batch_no": handover["batch_no"],
            "buckets": bucket_rows,
            "totals": {
                "original": weight_float(original_total),
                "concentrate_picked": weight_float(picked_total),
                "voucher_remaining": weight_float(voucher_total),
                "rework": weight_float(rework_total),
                "pending": weight_float(pending_total),
            },
            "conservation_held": (
                picked_total + voucher_total + rework_total + pending_total == original_total
            ),
        }

    # ============================ 内部查找 ============================

    def _find_voucher(self, voucher_id: int) -> dict[str, Any]:
        for voucher in self._handovers._vouchers:
            if voucher["id"] == voucher_id:
                return voucher
        raise HandoverError(f"浓缩接料凭证 {voucher_id} 不存在")

    def _find_application(self, application_id: int) -> dict[str, Any]:
        for app in self._handovers._applications:
            if app["id"] == application_id:
                return app
        raise HandoverError(f"接料申请 {application_id} 不存在")

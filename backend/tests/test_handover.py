"""过滤停机交接限界上下文测试。

覆盖题目要求的全部不变量：
- 三段处置（已过滤/半过滤/未开工）与逐桶重量守恒；
- 未完整过滤的蜜不能以已过滤重量被浓缩接收；
- 分走、返工、待处置重量都能对回原桶；
- 重复受理（凭证/领料/补过滤/重发）不增大可接料重量；
- 备用工位再次失败时已接收重量继续有效，未开工桶留待重试；
- 浓缩实领关联凭证，并能核对返工去向；
- 10/8/6 三桶完整停机交接剧本。
"""
from __future__ import annotations

import pytest

from app.services.handover.errors import HandoverError
from app.services.handover.handover import HandoverService
from app.services.handover.concentrate import ConcentrateService


@pytest.fixture()
def services() -> tuple[HandoverService, ConcentrateService]:
    handover = HandoverService()
    concentrate = ConcentrateService(handover)
    return handover, concentrate


def _three_buckets(handover: HandoverService) -> int:
    result = handover.register_handover(
        batch_no="B-10-8-6",
        buckets=[
            {"bucket_code": "T-01", "original_weight": 10, "filtered_weight": 10},
            {"bucket_code": "T-02", "original_weight": 8, "filtered_weight": 4},
            {"bucket_code": "T-03", "original_weight": 6, "filtered_weight": 0},
        ],
        idem_key="seed",
    )
    return result["id"]


class TestHandoverRegistration:
    def test_three_segment_split_and_conservation(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        detail = handover.get_handover(hid)

        by_code = {b["bucket_code"]: b for b in detail["buckets"]}
        assert by_code["T-01"]["segment"] == "已过滤"
        assert by_code["T-02"]["segment"] == "半过滤"
        assert by_code["T-03"]["segment"] == "未开工"

        # 第二桶 8kg，登记 4kg 已过滤，剩余 4kg 必须进返工
        t02 = by_code["T-02"]
        assert t02["filtered_weight"] == 4.0
        assert t02["rework_weight"] == 4.0
        assert t02["pending_weight"] == 0.0

        # 第三桶未开工，整桶 6kg 进待处置
        t03 = by_code["T-03"]
        assert t03["pending_weight"] == 6.0

        # 全局：24 = 14 已过滤 + 4 返工 + 6 待处置
        summary = detail["summary"]
        assert summary["original_total"] == 24.0
        assert summary["filtered_total"] == 14.0
        assert summary["rework_total"] == 4.0
        assert summary["pending_total"] == 6.0

    def test_filtered_weight_cannot_exceed_original(self, services):
        handover, _ = services
        with pytest.raises(HandoverError, match="超过原桶重量"):
            handover.register_handover(
                batch_no="BAD",
                buckets=[{"bucket_code": "X", "original_weight": 5, "filtered_weight": 6}],
            )

    def test_duplicate_bucket_code_rejected(self, services):
        handover, _ = services
        with pytest.raises(HandoverError, match="重复登记"):
            handover.register_handover(
                batch_no="DUP",
                buckets=[
                    {"bucket_code": "X", "original_weight": 5, "filtered_weight": 1},
                    {"bucket_code": "X", "original_weight": 5, "filtered_weight": 1},
                ],
            )

    def test_duplicate_batch_registration_rejected(self, services):
        handover, _ = services
        _three_buckets(handover)
        with pytest.raises(HandoverError, match="不能重复登记"):
            handover.register_handover(
                batch_no="B-10-8-6",
                buckets=[{"bucket_code": "T-09", "original_weight": 1, "filtered_weight": 0}],
            )

    def test_register_idempotent_key_returns_same_handover(self, services):
        handover, _ = services
        first = handover.register_handover(
            batch_no="IDEM",
            buckets=[{"bucket_code": "T-01", "original_weight": 10, "filtered_weight": 10}],
            idem_key="k1",
        )
        second = handover.register_handover(
            batch_no="IDEM",
            buckets=[{"bucket_code": "T-01", "original_weight": 10, "filtered_weight": 10}],
            idem_key="k1",
        )
        assert first["id"] == second["id"]
        assert len(handover.list_handovers()) == 1


class TestVoucherGuards:
    def test_only_filtered_weight_opens_voucher(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        vouchers = handover.list_vouchers(hid)
        # 只有 T-01(10) 与 T-02(4) 开凭证，T-03 未过滤不开凭证
        total = sum(v["total_weight"] for v in vouchers)
        assert total == 14.0
        codes = {line["bucket_code"] for v in vouchers for line in v["lines"]}
        assert codes == {"T-01", "T-02"}

    def test_initial_application_excludes_unfiltered(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        app = handover.open_initial_application(hid)
        assert app["total_weight"] == 14.0
        assert all(line["bucket_code"] != "T-03" for line in app["lines"])


class TestConcentratePick:
    def test_pick_associates_with_voucher_and_closes_when_exhausted(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        app = handover.open_initial_application(hid)
        concentrate.accept_application(app["id"])
        voucher = next(
            v for v in handover.list_vouchers(hid)
            if any(line["bucket_code"] == "T-01" for line in v["lines"])
        )
        result = concentrate.pick_material(voucher["id"], 10, idem_key="p1")
        assert result["pick"]["actual_weight"] == 10.0
        assert result["pick"]["voucher_no"] == voucher["voucher_no"]
        assert result["voucher"]["status"] == "已结项"

    def test_duplicate_pick_does_not_increase_received(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        voucher = handover.list_vouchers(hid)[0]
        first = concentrate.pick_material(voucher["id"], 10, idem_key="same")
        second = concentrate.pick_material(voucher["id"], 10, idem_key="same")
        assert first["pick"]["id"] == second["pick"]["id"]
        assert second["voucher"]["received_weight"] == 10.0
        assert len(handover.list_picks(hid)) == 1

    def test_pick_requires_idem_key(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        voucher = handover.list_vouchers(hid)[0]
        with pytest.raises(HandoverError, match="幂等键"):
            concentrate.pick_material(voucher["id"], 1, idem_key="")

    def test_pick_cannot_exceed_voucher_remaining(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        # T-02 的凭证只有 4kg 可接料，试图领 5kg 必须被拒
        voucher = next(
            v for v in handover.list_vouchers(hid)
            if any(line["bucket_code"] == "T-02" for line in v["lines"])
        )
        with pytest.raises(HandoverError, match="不能按已过滤重量接收"):
            concentrate.pick_material(voucher["id"], 5, idem_key="over")

    def test_partial_pick_then_remaining_still_receivable(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        voucher = next(
            v for v in handover.list_vouchers(hid)
            if any(line["bucket_code"] == "T-02" for line in v["lines"])
        )
        concentrate.pick_material(voucher["id"], 3, idem_key="part-1")
        again = concentrate.pick_material(voucher["id"], 1, idem_key="part-2")
        assert again["voucher"]["status"] == "已结项"
        assert again["voucher"]["received_weight"] == 4.0

    def test_accept_voucher_is_idempotent(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        voucher = handover.list_vouchers(hid)[0]
        concentrate.accept_voucher(voucher["id"], idem_key="a1")
        concentrate.accept_voucher(voucher["id"], idem_key="a1")
        assert handover.list_vouchers(hid)[0]["received_weight"] == 0.0


class TestBackupStation:
    def test_supplement_moves_rework_to_filtered_and_opens_voucher(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        handover.restore_backup_station(hid)
        result = handover.supplement_filter(hid, "T-02", 3, idem_key="s1")
        bucket = handover.get_bucket(hid, "T-02")
        assert bucket["filtered_weight"] == 7.0
        assert bucket["rework_weight"] == 1.0
        assert result["voucher"]["total_weight"] == 3.0
        # 守恒仍然成立
        assert (bucket["filtered_weight"] + bucket["rework_weight"]
                + bucket["pending_weight"]) == bucket["original_weight"]

    def test_supplement_cannot_exceed_available(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        handover.restore_backup_station(hid)
        with pytest.raises(HandoverError, match="待补处理余量仅"):
            handover.supplement_filter(hid, "T-02", 5, idem_key="s2")

    def test_supplement_requires_running_station(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        with pytest.raises(HandoverError, match="未处于运行中"):
            handover.supplement_filter(hid, "T-02", 1, idem_key="s3")

    def test_supplement_idempotent(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        handover.restore_backup_station(hid)
        first = handover.supplement_filter(hid, "T-02", 2, idem_key="dup")
        second = handover.supplement_filter(hid, "T-02", 2, idem_key="dup")
        assert first["voucher"]["id"] == second["voucher"]["id"]
        bucket = handover.get_bucket(hid, "T-02")
        assert bucket["filtered_weight"] == 6.0  # 4 + 2，未被重复补

    def test_backup_failure_keeps_received_weight_and_holds_idle_bucket(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        # 浓缩先领走 T-01 的 10kg
        app = handover.open_initial_application(hid)
        concentrate.accept_application(app["id"])
        t01_voucher = next(
            v for v in handover.list_vouchers(hid)
            if any(line["bucket_code"] == "T-01" for line in v["lines"])
        )
        concentrate.pick_material(t01_voucher["id"], 10, idem_key="p10")

        handover.restore_backup_station(hid)
        handover.fail_backup_station(hid, "电机过载")

        # 已接收的 10kg 不回滚
        assert handover.list_vouchers(hid)[0]["received_weight"] == 10.0
        detail = handover.get_handover(hid)
        assert detail["backup_station"] == "再次失败"
        assert detail["failure_reason"] == "电机过载"
        # 未开工桶 T-03 仍保留 6kg 待处置，且记录了失败原因
        t03 = handover.get_bucket(hid, "T-03")
        assert t03["pending_weight"] == 6.0
        assert any("电机过载" in event["note"] for event in t03["history"])

    def test_cannot_restore_after_failure_without_reset(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        handover.restore_backup_station(hid)
        handover.fail_backup_station(hid, "x")
        with pytest.raises(HandoverError, match="须先排查复位"):
            handover.restore_backup_station(hid)

    def test_retry_closure_after_reset_processes_idle_bucket(self, services):
        """二次失败后经排查复位、重新恢复，留待重试的未开工桶可再补处理。"""
        handover, _ = services
        hid = _three_buckets(handover)
        handover.restore_backup_station(hid)
        handover.fail_backup_station(hid, "电机过载")

        # 复位 → 恢复 → 对未开工桶 T-03 补处理 6kg
        handover.reset_backup_station(hid)
        assert handover.get_handover(hid)["backup_station"] == "未恢复"
        handover.restore_backup_station(hid)
        result = handover.supplement_filter(hid, "T-03", 6, idem_key="retry-t03")

        t03 = handover.get_bucket(hid, "T-03")
        assert t03["segment"] == "已过滤"
        assert t03["filtered_weight"] == 6.0
        assert t03["pending_weight"] == 0.0
        assert result["voucher"]["total_weight"] == 6.0
        # 复位只对失败工位开放
        with pytest.raises(HandoverError, match="只有再次失败"):
            handover.reset_backup_station(hid)


class TestReissueAndReschedule:
    def test_reissue_covers_open_vouchers_only(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        app = handover.open_initial_application(hid)
        concentrate.accept_application(app["id"])
        # 领尽 T-01 凭证
        t01 = next(v for v in handover.list_vouchers(hid)
                   if any(line["bucket_code"] == "T-01" for line in v["lines"]))
        concentrate.pick_material(t01["id"], 10, idem_key="p")
        # 备用机补 T-02 3kg
        handover.restore_backup_station(hid)
        handover.supplement_filter(hid, "T-02", 3, idem_key="sup")

        reissued = handover.reissue_receipt_application(hid, idem_key="r1")
        # 在途可接料 = T-02 原 4kg + 补 3kg = 7kg
        assert reissued["total_weight"] == 7.0
        # 旧申请被标记为已重发
        assert handover.list_applications(hid)[0]["status"] == "已重发"

    def test_reissue_idempotent(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        handover.open_initial_application(hid)
        first = handover.reissue_receipt_application(hid, idem_key="r")
        second = handover.reissue_receipt_application(hid, idem_key="r")
        assert first["id"] == second["id"]

    def test_reschedule_splits_rework_and_pending(self, services):
        handover, _ = services
        hid = _three_buckets(handover)
        handover.restore_backup_station(hid)
        handover.supplement_filter(hid, "T-02", 3, idem_key="sup")
        plan = handover.reschedule_remaining(hid)
        rework_codes = {row["bucket_code"] for row in plan["return_to_filter"]}
        retry_codes = {row["bucket_code"] for row in plan["wait_retry"]}
        assert rework_codes == {"T-02"}   # 剩 1kg 返工
        assert retry_codes == {"T-03"}    # 6kg 待重试


class TestReconciliation:
    def test_full_scenario_conservation_and_rework(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)

        # 首次申请 + 领走 T-01 10kg
        app1 = handover.open_initial_application(hid)
        concentrate.accept_application(app1["id"])
        t01 = next(v for v in handover.list_vouchers(hid)
                   if any(line["bucket_code"] == "T-01" for line in v["lines"]))
        concentrate.pick_material(t01["id"], 10, idem_key="p1")

        # 备用机补 T-02 3kg，重发申请并领走
        handover.restore_backup_station(hid)
        supp = handover.supplement_filter(hid, "T-02", 3, idem_key="sup")
        app2 = handover.reissue_receipt_application(hid, idem_key="r")
        concentrate.accept_application(app2["id"])
        concentrate.pick_material(supp["voucher"]["id"], 3, idem_key="p2")

        # 备用机再次失败
        handover.fail_backup_station(hid, "二次故障")

        rework = concentrate.rework_reconciliation(hid)
        assert rework["rework_total"] == 1.0
        assert rework["pending_total"] == 6.0
        assert rework["return_to_filter"][0]["bucket_code"] == "T-02"

        recon = concentrate.material_reconciliation(hid)
        assert recon["conservation_held"] is True
        totals = recon["totals"]
        # 24 = 已领 13 + 在途 4 + 返工 1 + 待处置 6
        assert totals["original"] == 24.0
        assert totals["concentrate_picked"] == 13.0
        assert totals["voucher_remaining"] == 4.0
        assert totals["rework"] == 1.0
        assert totals["pending"] == 6.0
        assert all(row["balanced"] for row in recon["buckets"])

    def test_each_bucket_traces_back_to_original(self, services):
        handover, concentrate = services
        hid = _three_buckets(handover)
        recon = concentrate.material_reconciliation(hid)
        for row in recon["buckets"]:
            recomposed = (
                row["concentrate_picked"]
                + row["voucher_remaining"]
                + row["rework_weight"]
                + row["pending_weight"]
            )
            assert recomposed == row["original_weight"]

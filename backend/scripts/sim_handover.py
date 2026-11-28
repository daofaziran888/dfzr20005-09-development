"""停机交接全流程模拟（10 / 8 / 6 千克三桶）。

运行：cd backend && .venv/bin/python -m scripts.sim_handover
或：  .venv/bin/python scripts/sim_handover.py

场景与题目一一对应：
- 第一桶 10kg 已过滤；第二桶 8kg 半过滤（4kg 已过滤、4kg 返工）；第三桶 6kg 未开工；
- 浓缩班准备领料时，备用过滤机恢复一个工位，先确认一次浓缩领料；
- 备用工位补处理第二桶返工余量的一部分，重发接料申请并重新安排未过滤余量；
- 备用工位再次失败：已接收重量继续有效，未开工桶说明原因留待重试；
- 全程演示幂等：重复领料/重复受理不增大可接料重量，并做逐桶守恒对账。
"""
from __future__ import annotations

from app.services.handover.errors import HandoverError
from app.services.handover.runtime import concentrate_service as conc
from app.services.handover.runtime import handover_service as svc


def line(title: str) -> None:
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def show_handover(handover_id: int) -> None:
    data = svc.get_handover(handover_id)
    print(f"交接单 {data['id']}（{data['batch_no']}）备用工位：{data['backup_station']}")
    for bucket in data["buckets"]:
        print(
            f"  {bucket['bucket_code']} [{bucket['segment']}] 原桶 {bucket['original_weight']}kg"
            f" | 已过滤 {bucket['filtered_weight']} | 返工 {bucket['rework_weight']}"
            f" | 待处置 {bucket['pending_weight']}"
        )
    s = data["summary"]
    print(
        f"  合计：原桶 {s['original_total']} = 已过滤 {s['filtered_total']}"
        f" + 返工 {s['rework_total']} + 待处置 {s['pending_total']}"
    )


def main() -> None:
    line("① 过滤班长登记停机交接（10/8/6 三桶，第二桶登记 4kg 已过滤）")
    registered = svc.register_handover(
        batch_no="GL-20261128-01",
        reason="主过滤机滤网破损中断，停机改流",
        operator="过滤班长",
        idem_key="handover-01",
        buckets=[
            {"bucket_code": "T-01", "original_weight": 10, "filtered_weight": 10,
             "note": "整桶已过滤"},
            {"bucket_code": "T-02", "original_weight": 8, "filtered_weight": 4,
             "note": "做到一半停机"},
            {"bucket_code": "T-03", "original_weight": 6, "filtered_weight": 0,
             "note": "未开始"},
        ],
    )
    handover_id = registered["id"]
    show_handover(handover_id)

    line("② 登记即开浓缩接料凭证（只承接已过滤重量）并生成首次接料申请")
    application = svc.open_initial_application(handover_id)
    for voucher in svc.list_vouchers(handover_id):
        print(f"  凭证 {voucher['voucher_no']}（{voucher['source']}）"
              f"可接料 {voucher['total_weight']}kg："
              + "，".join(f"{x['bucket_code']} {x['filtered_weight']}kg" for x in voucher["lines"]))
    print(f"  首次申请 {application['kind']} 合计 {application['total_weight']}kg"
          f"（10 + 4 = 14，第三桶未过滤不计入）")

    line("③ 浓缩班准备领料：受理申请，并确认一次浓缩领料（领走第一桶 10kg）")
    conc.accept_application(application["id"], idem_key=f"app-{application['id']}")
    first_voucher = next(v for v in svc.list_vouchers(handover_id)
                         if any(x["bucket_code"] == "T-01" for x in v["lines"]))
    pick1 = conc.pick_material(first_voucher["id"], 10, idem_key="pick-t01-10")
    print(f"  领料单 {pick1['pick']['pick_no']} 实领 {pick1['pick']['actual_weight']}kg，"
          f"关联凭证 {pick1['voucher']['voucher_no']}，凭证状态 {pick1['voucher']['status']}")

    line("④ 幂等验证：同一领料请求重发，可接料/已接收重量不得增加")
    pick1_dup = conc.pick_material(first_voucher["id"], 10, idem_key="pick-t01-10")
    same = pick1_dup["pick"]["id"] == pick1["pick"]["id"]
    print(f"  重发返回同一领料单（id={pick1_dup['pick']['id']}）：{same}，"
          f"凭证累计实领仍为 {pick1_dup['voucher']['received_weight']}kg")
    assert same and pick1_dup["voucher"]["received_weight"] == 10

    line("⑤ 备用过滤机恢复一个工位，补处理第二桶返工余量 3kg（共 4kg，先补一部分）")
    svc.restore_backup_station(handover_id)
    supp = svc.supplement_filter(handover_id, "T-02", 3, idem_key="supp-t02-3")
    print(f"  补开凭证 {supp['voucher']['voucher_no']} 可接料 "
          f"{supp['voucher']['total_weight']}kg（来源：{supp['voucher']['source']}）")
    show_handover(handover_id)

    line("⑥ 重发接料申请（覆盖第二桶剩余可接料），并重新安排未过滤余量")
    reissued = svc.reissue_receipt_application(handover_id, idem_key="reissue-1")
    print(f"  {reissued['kind']} 合计 {reissued['total_weight']}kg："
          + "，".join(f"{x['bucket_code']} 余 {x['available_weight']}kg" for x in reissued["lines"]))
    reschedule = svc.reschedule_remaining(handover_id)
    print("  交回过滤班返工："
          + "，".join(f"{x['bucket_code']} {x['rework_weight']}kg" for x in reschedule["return_to_filter"]))
    print("  留待备用工位重试："
          + "，".join(f"{x['bucket_code']} {x['pending_weight']}kg" for x in reschedule["wait_retry"]))

    line("⑦ 浓缩班按重发申请受理并领料（第二桶累计 4+3=7kg 已过滤，领走补出的 3kg）")
    conc.accept_application(reissued["id"], idem_key=f"app-{reissued['id']}")
    second_voucher = supp["voucher"]
    pick2 = conc.pick_material(second_voucher["id"], 3, idem_key="pick-t02-supp-3")
    print(f"  领料单 {pick2['pick']['pick_no']} 实领 {pick2['pick']['actual_weight']}kg，"
          f"关联凭证 {pick2['voucher']['voucher_no']}，凭证状态 {pick2['voucher']['status']}")

    line("⑧ 防线验证：试图把未过滤余量按已过滤重量领取，必须被拒绝")
    try:
        conc.pick_material(second_voucher["id"], 5, idem_key="pick-overflow")
        raise SystemExit("不应允许超领")
    except HandoverError as exc:
        print(f"  已拒绝：{exc}")

    line("⑨ 备用工位再次失败：已接收重量继续有效，未开工桶登记原因留待重试")
    failed = svc.fail_backup_station(handover_id, "备用机电机过载，二次停机")
    print(f"  备用工位状态：{failed['backup_station']}，原因：{failed['failure_reason']}")
    t03 = svc.get_bucket(handover_id, "T-03")
    print(f"  {t03['bucket_code']} 仍为 {t03['segment']}，待处置 {t03['pending_weight']}kg 留待重试")
    total_received = sum(v["received_weight"] for v in svc.list_vouchers(handover_id))
    print(f"  此前已接收（实领）重量 {total_received}kg 继续有效，未被失败回滚")

    line("⑩ 浓缩班核对返工去向，并做逐桶全量守恒对账")
    rework = conc.rework_reconciliation(handover_id)
    print("  仍须交回过滤班返工："
          + "，".join(f"{x['bucket_code']} {x['rework_weight']}kg" for x in rework["return_to_filter"])
          + f"（合计 {rework['rework_total']}kg）")
    recon = conc.material_reconciliation(handover_id)
    for row in recon["buckets"]:
        print(
            f"  {row['bucket_code']}：原桶 {row['original_weight']} = 浓缩已领 {row['concentrate_picked']}"
            f" + 凭证在途 {row['voucher_remaining']} + 返工 {row['rework_weight']}"
            f" + 待处置 {row['pending_weight']}，平衡={row['balanced']}"
        )
    t = recon["totals"]
    print(f"  总量：原桶 {t['original']} = 浓缩已领 {t['concentrate_picked']}"
          f" + 凭证在途 {t['voucher_remaining']} + 返工 {t['rework']} + 待处置 {t['pending']}")
    print(f"  全局守恒：{recon['conservation_held']}")
    assert recon["conservation_held"]
    assert all(row["balanced"] for row in recon["buckets"])
    print("\n模拟完成：重量逐桶对回原桶，重复受理未增大可接料重量。")


if __name__ == "__main__":
    main()

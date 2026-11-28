/** 过滤停机交接专用接口：与通用资源接口并列，全部落在 /api/handover 前缀下。 */
import { request } from './client'

const BASE = '/api/handover'

export type HandoverResult<T = unknown> = {
  ok: boolean
  message: string
  data: T
}

async function call<T = unknown>(
  path: string,
  method: 'GET' | 'POST' = 'GET',
  body?: Record<string, unknown>,
): Promise<HandoverResult<T>> {
  const response = await request(`${BASE}${path}`, {
    method,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const payload = (await response.json()) as HandoverResult<T>
  if (!response.ok) {
    // FastAPI 的 400 业务错误放在 detail 里。
    const detail = (payload as unknown as { detail?: string }).detail
    throw new Error(detail || payload.message || '操作未被受理')
  }
  return payload
}

export type BucketInput = {
  bucket_code: string
  original_weight: number
  filtered_weight: number
  note?: string | null
}

export const handoverApi = {
  overview: () => call<HandoverOverview>('/overview'),
  getHandover: (id: number) =>
    call<{ handover: HandoverDetail }>(`/handovers/${id}`),
  register: (body: {
    batch_no: string
    reason?: string
    operator?: string
    idem_key?: string
    buckets: BucketInput[]
  }) => call<{ handover: HandoverDetail; application: Application }>('/handovers', 'POST', body),
  restoreBackup: (id: number) =>
    call<{ handover: HandoverDetail }>(`/handovers/${id}/backup/restore`, 'POST'),
  supplement: (id: number, body: { bucket_code: string; amount: number; idem_key?: string }) =>
    call<{ handover: HandoverDetail; voucher: Voucher }>(
      `/handovers/${id}/backup/supplement`, 'POST', body,
    ),
  failBackup: (id: number, reason: string) =>
    call<{ handover: HandoverDetail }>(`/handovers/${id}/backup/fail`, 'POST', { reason }),
  resetBackup: (id: number) =>
    call<{ handover: HandoverDetail }>(`/handovers/${id}/backup/reset`, 'POST'),
  reschedule: (id: number) =>
    call<ReschedulePlan>(`/handovers/${id}/reschedule`, 'POST'),
  reissue: (id: number, idemKey?: string) =>
    call<{ application: Application }>(
      `/handovers/${id}/applications/reissue`, 'POST', { idem_key: idemKey },
    ),
  acceptVoucher: (voucherId: number, idemKey?: string) =>
    call<{ voucher: Voucher }>(`/vouchers/${voucherId}/accept`, 'POST', { idem_key: idemKey }),
  acceptApplication: (applicationId: number, idemKey?: string) =>
    call<{ application: Application }>(
      `/applications/${applicationId}/accept`, 'POST', { idem_key: idemKey },
    ),
  pick: (voucherId: number, amount: number, idemKey: string) =>
    call<{ pick: PickOrder; voucher: Voucher }>(
      `/vouchers/${voucherId}/pick`, 'POST', { amount, idem_key: idemKey },
    ),
  rework: (id: number) => call<ReworkReport>(`/handovers/${id}/rework`),
  reconciliation: (id: number) => call<Reconciliation>(`/handovers/${id}/reconciliation`),
}

export type Bucket = {
  bucket_code: string
  segment: string
  original_weight: number
  filtered_weight: number
  rework_weight: number
  pending_weight: number
  history: { action: string; segment: string; filtered: number; rework: number; pending: number; note?: string | null }[]
}

export type HandoverDetail = {
  id: number
  batch_no: string
  reason: string
  operator: string
  status: string
  backup_station: string
  failure_reason: string
  buckets: Bucket[]
  summary: {
    original_total: number
    filtered_total: number
    rework_total: number
    pending_total: number
  }
}

export type VoucherLine = {
  bucket_code: string
  filtered_weight: number
  picked_weight: number
  remaining_weight: number
}

export type Voucher = {
  id: number
  voucher_no: string
  handover_id: number
  batch_no: string
  source: string
  status: string
  received_weight: number
  total_weight: number
  lines: VoucherLine[]
}

export type ApplicationLine = {
  voucher_id: number
  voucher_no: string
  bucket_code: string
  available_weight: number
}

export type Application = {
  id: number
  handover_id: number
  batch_no: string
  kind: string
  status: string
  total_weight: number
  lines: ApplicationLine[]
}

export type PickOrder = {
  id: number
  pick_no: string
  handover_id: number
  voucher_id: number
  voucher_no: string
  idem_key: string
  status: string
  actual_weight: number
  lines: { bucket_code: string; picked_weight: number }[]
}

export type HandoverOverview = {
  handovers: HandoverDetail[]
  vouchers: Voucher[]
  applications: Application[]
  picks: PickOrder[]
}

export type ReschedulePlan = {
  handover_id: number
  return_to_filter: { bucket_code: string; rework_weight: number }[]
  wait_retry: { bucket_code: string; pending_weight: number; note?: string }[]
}

export type ReworkReport = {
  handover_id: number
  batch_no: string
  return_to_filter: { bucket_code: string; rework_weight: number }[]
  wait_retry: { bucket_code: string; pending_weight: number }[]
  rework_total: number
  pending_total: number
}

export type Reconciliation = {
  handover_id: number
  batch_no: string
  buckets: {
    bucket_code: string
    segment: string
    original_weight: number
    concentrate_picked: number
    voucher_remaining: number
    rework_weight: number
    pending_weight: number
    balanced: boolean
  }[]
  totals: {
    original: number
    concentrate_picked: number
    voucher_remaining: number
    rework: number
    pending: number
  }
  conservation_held: boolean
}

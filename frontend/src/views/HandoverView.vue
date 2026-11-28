<template>
  <section class="page" data-module="filter_handover">
    <header class="page-head">
      <div>
        <h2>过滤停机交接</h2>
        <p class="page-desc">
          过滤设备中断后，班长按桶登记停机改流：已过滤重量开浓缩接料凭证，未完整过滤部分进返工/待处置；
          浓缩班实领关联凭证，重复受理不增大可接料重量。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-register" type="button" @click="openRegister">
          登记停机交接
        </button>
        <button class="btn" type="button" @click="reload">刷新账本</button>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">交接批次数</span>
        <strong class="stat-value">{{ overview.handovers.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">接料凭证数</span>
        <strong class="stat-value">{{ overview.vouchers.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">浓缩已实领(kg)</span>
        <strong class="stat-value">{{ totalPicked }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待返工(kg)</span>
        <strong class="stat-value">{{ totalRework }}</strong>
      </article>
    </div>

    <p v-if="message" class="page-desc" :class="{ 'error-text': hasError }">{{ message }}</p>

    <!-- 交接批次列表 -->
    <h3>停机交接批次</h3>
    <table class="data-table" data-testid="handover-table">
      <thead>
        <tr>
          <th>批次号</th><th>停机原因</th><th>备用工位</th><th>原桶(kg)</th>
          <th>已过滤(kg)</th><th>返工(kg)</th><th>待处置(kg)</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in overview.handovers" :key="item.id" :data-testid="`handover-${item.id}`">
          <td>{{ item.batch_no }}</td>
          <td>{{ item.reason }}</td>
          <td>
            <span :class="['seg-tag', backupClass(item.backup_station)]">{{ item.backup_station }}</span>
            <small v-if="item.failure_reason">：{{ item.failure_reason }}</small>
          </td>
          <td>{{ item.summary.original_total }}</td>
          <td>{{ item.summary.filtered_total }}</td>
          <td>{{ item.summary.rework_total }}</td>
          <td>{{ item.summary.pending_total }}</td>
          <td class="row-actions">
            <button class="link" type="button" @click="selectHandover(item.id)">查看账本</button>
          </td>
        </tr>
        <tr v-if="!overview.handovers.length">
          <td colspan="8" class="empty-state">暂无停机交接，点击右上角登记</td>
        </tr>
      </tbody>
    </table>

    <template v-if="current">
      <!-- 桶分账 -->
      <h3>原桶分账（逐桶守恒）</h3>
      <table class="data-table" data-testid="bucket-table">
        <thead>
          <tr>
            <th>蜜桶</th><th>分段</th><th>原桶(kg)</th><th>已过滤(kg)</th>
            <th>返工(kg)</th><th>待处置(kg)</th><th>守恒</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="bucket in current.buckets" :key="bucket.bucket_code"
              :data-testid="`bucket-${bucket.bucket_code}`">
            <td>{{ bucket.bucket_code }}</td>
            <td><span :class="['seg-tag', segmentClass(bucket.segment)]">{{ bucket.segment }}</span></td>
            <td>{{ bucket.original_weight }}</td>
            <td>{{ bucket.filtered_weight }}</td>
            <td>{{ bucket.rework_weight }}</td>
            <td>{{ bucket.pending_weight }}</td>
            <td>{{ bucketBalanced(bucket) ? '✓ 对回原桶' : '✗ 失衡' }}</td>
          </tr>
        </tbody>
      </table>

      <!-- 过滤班动作 -->
      <h3>过滤班：备用工位与余量</h3>
      <div class="filter-bar">
        <button class="btn" type="button" :disabled="current.backup_station === '运行中'"
                @click="onRestore">恢复备用工位</button>
        <button class="btn" type="button" @click="openSupplement">备用工位补过滤</button>
        <button class="btn" type="button" @click="openFail">登记备用工位再次失败</button>
        <button class="btn" type="button" :disabled="current.backup_station !== '再次失败'"
                @click="onReset">排查复位</button>
        <button class="btn" type="button" @click="onReschedule">重新安排未过滤余量</button>
        <button class="btn primary" type="button" @click="onReissue">重发接料申请</button>
      </div>

      <!-- 凭证 -->
      <h3>浓缩接料凭证（仅承接已过滤重量）</h3>
      <table class="data-table" data-testid="voucher-table">
        <thead>
          <tr>
            <th>凭证号</th><th>来源</th><th>桶明细</th><th>可接料(kg)</th>
            <th>已实领(kg)</th><th>状态</th><th>浓缩班操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="voucher in currentVouchers" :key="voucher.id"
              :data-testid="`voucher-${voucher.id}`">
            <td>{{ voucher.voucher_no }}</td>
            <td>{{ voucher.source }}</td>
            <td>
              <span v-for="line in voucher.lines" :key="line.bucket_code" class="line-chip">
                {{ line.bucket_code }}：{{ line.filtered_weight }}kg
              </span>
            </td>
            <td>{{ voucher.total_weight }}</td>
            <td>{{ voucher.received_weight }}</td>
            <td>{{ voucher.status }}</td>
            <td class="row-actions">
              <button class="link" type="button" @click="onAcceptVoucher(voucher)">受理凭证</button>
              <button class="link" type="button" :disabled="voucher.status === '已结项'"
                      @click="openPick(voucher)">浓缩领料</button>
            </td>
          </tr>
          <tr v-if="!currentVouchers.length">
            <td colspan="7" class="empty-state">暂无凭证（未完整过滤的重量不会开凭证）</td>
          </tr>
        </tbody>
      </table>

      <!-- 接料申请 -->
      <h3>接料申请</h3>
      <table class="data-table" data-testid="application-table">
        <thead>
          <tr><th>申请</th><th>类型</th><th>合计(kg)</th><th>状态</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="app in currentApplications" :key="app.id"
              :data-testid="`application-${app.id}`">
            <td>#{{ app.id }}</td>
            <td>{{ app.kind }}</td>
            <td>{{ app.total_weight }}</td>
            <td>{{ app.status }}</td>
            <td class="row-actions">
              <button class="link" type="button" :disabled="app.status !== '待受理'"
                      @click="onAcceptApplication(app)">受理申请</button>
            </td>
          </tr>
        </tbody>
      </table>

      <!-- 领料记录 -->
      <h3>浓缩实领记录（关联凭证）</h3>
      <table class="data-table" data-testid="pick-table">
        <thead>
          <tr><th>领料单号</th><th>关联凭证</th><th>实领(kg)</th><th>幂等键</th><th>桶明细</th></tr>
        </thead>
        <tbody>
          <tr v-for="pick in currentPicks" :key="pick.id" :data-testid="`pick-${pick.id}`">
            <td>{{ pick.pick_no }}</td>
            <td>{{ pick.voucher_no }}</td>
            <td>{{ pick.actual_weight }}</td>
            <td>{{ pick.idem_key }}</td>
            <td>
              <span v-for="line in pick.lines" :key="line.bucket_code" class="line-chip">
                {{ line.bucket_code }}：{{ line.picked_weight }}kg
              </span>
            </td>
          </tr>
          <tr v-if="!currentPicks.length">
            <td colspan="5" class="empty-state">浓缩班尚未领料</td>
          </tr>
        </tbody>
      </table>

      <!-- 对账 -->
      <h3>返工核对与全量守恒对账</h3>
      <div class="filter-bar">
        <button class="btn" type="button" @click="loadRework">核对返工去向</button>
        <button class="btn primary" type="button" @click="loadReconciliation">全量重量对账</button>
      </div>
      <table v-if="reconciliation" class="data-table" data-testid="reconciliation-table">
        <thead>
          <tr>
            <th>蜜桶</th><th>原桶</th><th>浓缩已领</th><th>凭证在途</th>
            <th>返工</th><th>待处置</th><th>平衡</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in reconciliation.buckets" :key="row.bucket_code">
            <td>{{ row.bucket_code }}</td>
            <td>{{ row.original_weight }}</td>
            <td>{{ row.concentrate_picked }}</td>
            <td>{{ row.voucher_remaining }}</td>
            <td>{{ row.rework_weight }}</td>
            <td>{{ row.pending_weight }}</td>
            <td>{{ row.balanced ? '✓' : '✗' }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="reconciliation" class="page-desc">
        全局守恒：{{ reconciliation.conservation_held ? '成立' : '不成立' }}
        （原桶 {{ reconciliation.totals.original }} = 已领
        {{ reconciliation.totals.concentrate_picked }} + 在途
        {{ reconciliation.totals.voucher_remaining }} + 返工
        {{ reconciliation.totals.rework }} + 待处置 {{ reconciliation.totals.pending }}）
      </p>
      <ul v-if="reworkReport" class="rework-list" data-testid="rework-report">
        <li>
          仍须交回过滤班返工：
          <b>{{ reworkReport.rework_total }}kg</b>
          （<span v-for="r in reworkReport.return_to_filter" :key="r.bucket_code">
            {{ r.bucket_code }} {{ r.rework_weight }}kg；
          </span>）
        </li>
        <li>
          留待备用工位重试：
          <b>{{ reworkReport.pending_total }}kg</b>
          （<span v-for="r in reworkReport.wait_retry" :key="r.bucket_code">
            {{ r.bucket_code }} {{ r.pending_weight }}kg；
          </span>）
        </li>
      </ul>
    </template>

    <!-- 登记弹窗 -->
    <div v-if="showRegister" class="modal-backdrop" data-testid="register-modal">
      <form class="modal" @submit.prevent="submitRegister">
        <h3>登记停机交接</h3>
        <label class="create-field"><span>交接批次号</span>
          <input v-model="registerForm.batch_no" data-testid="reg-batch" required />
        </label>
        <label class="create-field"><span>停机原因</span>
          <input v-model="registerForm.reason" placeholder="过滤设备中断，停机改流" />
        </label>
        <label class="create-field"><span>幂等键（防重复登记）</span>
          <input v-model="registerForm.idem_key" placeholder="可选，同键重发不新增" />
        </label>
        <div v-for="(row, index) in registerForm.buckets" :key="index" class="bucket-row">
          <input v-model="row.bucket_code" placeholder="桶号" required />
          <input v-model.number="row.original_weight" type="number" min="0" step="0.1"
                 placeholder="原桶重量kg" required />
          <input v-model.number="row.filtered_weight" type="number" min="0" step="0.1"
                 placeholder="已过滤kg" />
          <button class="btn ghost" type="button" @click="removeBucket(index)">删除</button>
        </div>
        <button class="btn" type="button" @click="addBucket">加一桶</button>
        <div class="page-actions">
          <button class="btn" type="button" @click="showRegister = false">取消</button>
          <button class="btn primary" data-testid="submit-register" type="submit">确认登记</button>
        </div>
      </form>
    </div>

    <!-- 补过滤弹窗 -->
    <div v-if="showSupplement" class="modal-backdrop" data-testid="supplement-modal">
      <form class="modal" @submit.prevent="submitSupplement">
        <h3>备用工位补过滤</h3>
        <label class="create-field"><span>蜜桶编号</span>
          <select v-model="supplementForm.bucket_code" data-testid="supp-bucket">
            <option v-for="b in current?.buckets" :key="b.bucket_code" :value="b.bucket_code">
              {{ b.bucket_code }}（待补 {{ b.rework_weight + b.pending_weight }}kg）
            </option>
          </select>
        </label>
        <label class="create-field"><span>本次补过滤重量(kg)</span>
          <input v-model.number="supplementForm.amount" type="number" min="0" step="0.1" required />
        </label>
        <label class="create-field"><span>幂等键</span>
          <input v-model="supplementForm.idem_key" placeholder="同键重发不重复补处理" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showSupplement = false">取消</button>
          <button class="btn primary" type="submit">确认补过滤</button>
        </div>
      </form>
    </div>

    <!-- 二次失败弹窗 -->
    <div v-if="showFail" class="modal-backdrop" data-testid="fail-modal">
      <form class="modal" @submit.prevent="submitFail">
        <h3>登记备用工位再次失败</h3>
        <label class="create-field"><span>失败原因（未开工桶将留待重试）</span>
          <textarea v-model="failReason" rows="3" data-testid="fail-reason" required></textarea>
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showFail = false">取消</button>
          <button class="btn primary" type="submit">确认失败登记</button>
        </div>
      </form>
    </div>

    <!-- 领料弹窗 -->
    <div v-if="pickTarget" class="modal-backdrop" data-testid="pick-modal">
      <form class="modal" @submit.prevent="submitPick">
        <h3>浓缩领料 · {{ pickTarget.voucher_no }}</h3>
        <p class="page-desc">凭证可接料余量 {{ pickTarget.total_weight - pickTarget.received_weight }}kg</p>
        <label class="create-field"><span>实领重量(kg)</span>
          <input v-model.number="pickForm.amount" type="number" min="0" step="0.1" required />
        </label>
        <label class="create-field"><span>幂等键（必填，防重复受理）</span>
          <input v-model="pickForm.idem_key" data-testid="pick-idem" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pickTarget = null">取消</button>
          <button class="btn primary" type="submit">确认实领</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>过滤班与浓缩班共用同一账本，重量以千克(kg)记账</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  handoverApi,
  type Application,
  type Bucket,
  type HandoverDetail,
  type HandoverOverview,
  type PickOrder,
  type Reconciliation,
  type ReworkReport,
  type Voucher,
} from '@/api/handover-service'

const emptyOverview = (): HandoverOverview => ({ handovers: [], vouchers: [], applications: [], picks: [] })

const overview = ref<HandoverOverview>(emptyOverview())
const currentId = ref<number | null>(null)
const current = ref<HandoverDetail | null>(null)
const message = ref('')
const hasError = ref(false)
const reconciliation = ref<Reconciliation | null>(null)
const reworkReport = ref<ReworkReport | null>(null)

const showRegister = ref(false)
const showSupplement = ref(false)
const showFail = ref(false)
const pickTarget = ref<Voucher | null>(null)
const failReason = ref('')

const registerForm = ref({
  batch_no: '',
  reason: '',
  idem_key: '',
  buckets: [
    { bucket_code: 'T-01', original_weight: 10, filtered_weight: 10 },
    { bucket_code: 'T-02', original_weight: 8, filtered_weight: 4 },
    { bucket_code: 'T-03', original_weight: 6, filtered_weight: 0 },
  ],
})
const supplementForm = ref({ bucket_code: '', amount: 0, idem_key: '' })
const pickForm = ref({ amount: 0, idem_key: '' })

const currentVouchers = computed<Voucher[]>(() =>
  currentId.value === null
    ? []
    : overview.value.vouchers.filter((v) => v.handover_id === currentId.value),
)
const currentApplications = computed<Application[]>(() =>
  currentId.value === null
    ? []
    : overview.value.applications.filter((a) => a.handover_id === currentId.value),
)
const currentPicks = computed<PickOrder[]>(() =>
  currentId.value === null
    ? []
    : overview.value.picks.filter((p) => p.handover_id === currentId.value),
)
const totalPicked = computed(() =>
  overview.value.picks.reduce((sum, pick) => sum + pick.actual_weight, 0),
)
const totalRework = computed(() =>
  overview.value.handovers.reduce((sum, item) => sum + item.summary.rework_total, 0),
)

function notify(text: string, error = false) {
  message.value = text
  hasError.value = error
}

function bucketBalanced(bucket: Bucket): boolean {
  return (
    bucket.filtered_weight + bucket.rework_weight + bucket.pending_weight
    === bucket.original_weight
  )
}

function segmentClass(segment: string): string {
  if (segment === '已过滤') return 'seg-done'
  if (segment === '半过滤') return 'seg-half'
  return 'seg-idle'
}

function backupClass(status: string): string {
  if (status === '运行中') return 'seg-done'
  if (status === '再次失败') return 'seg-fail'
  return 'seg-idle'
}

async function reload() {
  try {
    const result = await handoverApi.overview()
    overview.value = result.data
    if (currentId.value !== null) {
      const detail = await handoverApi.getHandover(currentId.value)
      current.value = detail.data.handover
    }
  } catch (error) {
    notify(error instanceof Error ? error.message : '账本读取失败', true)
  }
}

async function selectHandover(id: number) {
  currentId.value = id
  reconciliation.value = null
  reworkReport.value = null
  const detail = await handoverApi.getHandover(id)
  current.value = detail.data.handover
}

function openRegister() {
  registerForm.value = {
    batch_no: '',
    reason: '',
    idem_key: '',
    buckets: [
      { bucket_code: 'T-01', original_weight: 10, filtered_weight: 10 },
      { bucket_code: 'T-02', original_weight: 8, filtered_weight: 4 },
      { bucket_code: 'T-03', original_weight: 6, filtered_weight: 0 },
    ],
  }
  showRegister.value = true
}

function addBucket() {
  registerForm.value.buckets.push({ bucket_code: '', original_weight: 0, filtered_weight: 0 })
}

function removeBucket(index: number) {
  registerForm.value.buckets.splice(index, 1)
}

async function submitRegister() {
  try {
    const result = await handoverApi.register({
      batch_no: registerForm.value.batch_no,
      reason: registerForm.value.reason,
      idem_key: registerForm.value.idem_key || undefined,
      buckets: registerForm.value.buckets.map((b) => ({
        bucket_code: b.bucket_code,
        original_weight: Number(b.original_weight),
        filtered_weight: Number(b.filtered_weight || 0),
      })),
    })
    showRegister.value = false
    await reload()
    await selectHandover(result.data.handover.id)
    notify(`已登记 ${result.data.handover.batch_no}，并生成 ${result.data.application.kind}`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '登记失败', true)
  }
}

async function onRestore() {
  if (currentId.value === null) return
  try {
    await handoverApi.restoreBackup(currentId.value)
    await reload()
    notify('备用过滤工位已恢复，可补处理返工/待处置余量')
  } catch (error) {
    notify(error instanceof Error ? error.message : '恢复失败', true)
  }
}

function openSupplement() {
  supplementForm.value = {
    bucket_code: current.value?.buckets[0]?.bucket_code ?? '',
    amount: 0,
    idem_key: '',
  }
  showSupplement.value = true
}

async function submitSupplement() {
  if (currentId.value === null) return
  try {
    const result = await handoverApi.supplement(currentId.value, {
      bucket_code: supplementForm.value.bucket_code,
      amount: Number(supplementForm.value.amount),
      idem_key: supplementForm.value.idem_key || undefined,
    })
    showSupplement.value = false
    await reload()
    notify(`补过滤完成，新开凭证 ${result.data.voucher.voucher_no}`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '补过滤失败', true)
  }
}

function openFail() {
  failReason.value = ''
  showFail.value = true
}

async function onReset() {
  if (currentId.value === null) return
  try {
    await handoverApi.resetBackup(currentId.value)
    await reload()
    notify('备用工位已排查复位，可重新恢复并补处理留待重试的桶')
  } catch (error) {
    notify(error instanceof Error ? error.message : '复位失败', true)
  }
}

async function submitFail() {
  if (currentId.value === null) return
  try {
    await handoverApi.failBackup(currentId.value, failReason.value)
    showFail.value = false
    await reload()
    notify('已登记备用工位再次失败，已接收重量继续有效，未开工桶留待重试')
  } catch (error) {
    notify(error instanceof Error ? error.message : '失败登记失败', true)
  }
}

async function onReschedule() {
  if (currentId.value === null) return
  try {
    const result = await handoverApi.reschedule(currentId.value)
    await reload()
    const rework = result.data.return_to_filter.map((r) => `${r.bucket_code} ${r.rework_weight}kg`).join('，') || '无'
    const retry = result.data.wait_retry.map((r) => `${r.bucket_code} ${r.pending_weight}kg`).join('，') || '无'
    notify(`余量已重排：返工 [${rework}]；待重试 [${retry}]`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '重排失败', true)
  }
}

async function onReissue() {
  if (currentId.value === null) return
  try {
    const result = await handoverApi.reissue(currentId.value, `reissue-${Date.now()}`)
    await reload()
    notify(`接料申请已重发，合计可接料 ${result.data.application.total_weight}kg`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '重发失败', true)
  }
}

async function onAcceptVoucher(voucher: Voucher) {
  try {
    await handoverApi.acceptVoucher(voucher.id, `accept-v-${voucher.id}`)
    await reload()
    notify(`凭证 ${voucher.voucher_no} 已受理`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '受理失败', true)
  }
}

async function onAcceptApplication(app: Application) {
  try {
    await handoverApi.acceptApplication(app.id, `accept-a-${app.id}`)
    await reload()
    notify(`申请 #${app.id} 已受理`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '受理失败', true)
  }
}

function openPick(voucher: Voucher) {
  pickTarget.value = voucher
  pickForm.value = { amount: voucher.total_weight - voucher.received_weight, idem_key: '' }
}

async function submitPick() {
  if (pickTarget.value === null) return
  try {
    const result = await handoverApi.pick(
      pickTarget.value.id,
      Number(pickForm.value.amount),
      pickForm.value.idem_key,
    )
    pickTarget.value = null
    await reload()
    notify(`实领 ${result.data.pick.actual_weight}kg 已关联凭证 ${result.data.voucher.voucher_no}`)
  } catch (error) {
    notify(error instanceof Error ? error.message : '领料失败', true)
  }
}

async function loadRework() {
  if (currentId.value === null) return
  try {
    const result = await handoverApi.rework(currentId.value)
    reworkReport.value = result.data
  } catch (error) {
    notify(error instanceof Error ? error.message : '返工核对失败', true)
  }
}

async function loadReconciliation() {
  if (currentId.value === null) return
  try {
    const result = await handoverApi.reconciliation(currentId.value)
    reconciliation.value = result.data
  } catch (error) {
    notify(error instanceof Error ? error.message : '对账失败', true)
  }
}

onMounted(reload)
</script>

<style scoped>
.seg-tag {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 12px;
  border: 1px solid var(--border);
}
.seg-done { background: #e7f6ec; color: #1a7f37; border-color: #b6e0c2; }
.seg-half { background: #fff4e0; color: #b25e09; border-color: #f3d4a0; }
.seg-idle { background: #eef1f5; color: #57606a; border-color: #d0d7de; }
.seg-fail { background: #fde8e8; color: #b42318; border-color: #f3b6b6; }
.line-chip {
  display: inline-block;
  margin: 1px 4px 1px 0;
  padding: 1px 6px;
  background: #f3f6fa;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 12px;
}
.row-actions .link { margin-right: 8px; }
.bucket-row { display: flex; gap: 8px; margin-bottom: 8px; }
.bucket-row input { flex: 1; }
.rework-list { margin-top: 8px; font-size: 13px; line-height: 1.8; }
h3 { margin: 18px 0 8px; font-size: 15px; }
</style>

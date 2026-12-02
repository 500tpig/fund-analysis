<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { fetchJournal, removeJournal, saveJournal, searchFunds } from '@/api/client'
import type { JournalEntry, JournalFacts } from '@/api/types'
import Button from './ui/Button.vue'
import Drawer from './ui/Drawer.vue'
import WorkbenchPageHeader from './WorkbenchPageHeader.vue'
import JournalHistory from './JournalHistory.vue'

const empty = (): JournalFacts => ({
  code: '', name: '', side: 'buy', applied_on: null, nav_date: null, nav_date_evidence: null,
  confirmed_on: null, received_on: null, paid_amount: null, received_amount: null, shares: null,
  reason: null, tags: [],
})
const rows = ref<JournalEntry[]>([])
const query = ref('')
const visible = computed(() => rows.value.filter(row => (row.code + row.name).includes(query.value.trim())))
const screen = ref<'detail' | 'edit' | 'delete' | null>(null)
const original = ref<JournalEntry | null>(null)
const form = ref(empty())
const tagText = ref('')
const checked = ref(false)
const busy = ref(false)
const listError = ref('')
const error = ref('')
const loading = ref(true)
const history = ref(false)
const hits = ref<{code: string; name: string}[]>([])
let searchVersion = 0
const dateFields = [
  ['applied_on', '申请日'], ['nav_date', '净值归属日'], ['confirmed_on', '确认日'], ['received_on', '到账日'],
] as const
const direction = (side: string) => side === 'buy' ? '买入' : '卖出'
function cashText(entry: JournalEntry) {
  const amount = entry.side === 'buy' ? entry.paid_amount : entry.received_amount
  return amount === null ? '金额待补' : amount + ' 元'
}
const message = (e: unknown) => e instanceof Error ? e.message : '请求失败'

async function load() {
  try {
    rows.value = (await fetchJournal()).items
    listError.value = ''
  } catch (e) { listError.value = message(e) }
  finally { loading.value = false }
}
onMounted(load)
const selectedNav = ref('')
function detail(row: JournalEntry, nav = '') {
  selectedNav.value = nav
  original.value = row
  history.value = false
  error.value = ''
  screen.value = 'detail'
}
function edit(row: JournalEntry | null) {
  searchVersion++
  original.value = row
  form.value = row ? { ...row } : empty()
  tagText.value = row?.tags.join('，') ?? ''
  hits.value = []
  checked.value = false
  error.value = ''
  screen.value = 'edit'
}
async function search() {
  const version = ++searchVersion
  const key = form.value.code.trim() || form.value.name.trim()
  hits.value = []
  if (!key) return
  try {
    const result = await searchFunds(key)
    if (version !== searchVersion) return
    hits.value = result.items
    error.value = result.items.length ? '' : '未查到基金，可按凭证填写代码和名称'
  } catch (e) { if (version === searchVersion) error.value = message(e) }
}
function selectFund(hit: { code: string; name: string }) {
  if (form.value.code !== hit.code) form.value.nav_date_evidence = null
  Object.assign(form.value, hit)
  hits.value = []
}
function close() {
  if (!busy.value) {
    screen.value = null
    searchVersion++
  }
}
async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (screen.value === 'delete' && original.value) await removeJournal(original.value)
    else {
      const f = form.value
      await saveJournal({
        code: f.code, name: f.name, side: f.side,
        applied_on: f.applied_on || null, confirmed_on: f.confirmed_on || null,
        nav_date: f.nav_date || null, nav_date_evidence: f.nav_date_evidence || null,
        paid_amount: f.side === 'buy' ? f.paid_amount : null,
        received_on: f.side === 'sell' ? f.received_on || null : null,
        received_amount: f.side === 'sell' ? f.received_amount || null : null,
        shares: f.shares || null, reason: f.reason || null,
        tags: tagText.value.split(/[,，]/).map(tag => tag.trim()).filter(Boolean),
      }, checked.value, original.value)
    }
    screen.value = null
    await load()
  } catch (e) {
    error.value = message(e)
    await load()
  } finally { busy.value = false }
}
</script>
<template>
  <section class="journal workbench-container flex flex-col gap-4">
    <WorkbenchPageHeader
      title="操作日记"
      description="按交易凭证记录已确认的买入与卖出"
    />
    <slot />
    <div class="min-h-0 space-y-4 overflow-y-auto">
      <div class="flex items-center gap-2">
        <input
          v-model="query"
          type="search"
          aria-label="搜索日记"
          placeholder="搜索基金代码或名称"
          class="min-w-0 flex-1"
        >
        <Button
          variant="primary"
          @click="edit(null)"
        >
          新增日记
        </Button>
      </div>
      <p
        v-if="listError"
        role="alert"
      >
        {{ listError }} <button @click="load">
          重新读取
        </button>
      </p>
      <p v-else-if="loading">
        读取中…
      </p>
      <p v-else-if="!visible.length">
        {{ query ? '没有匹配的操作日记' : '暂无操作日记' }}
      </p>
      <button
        v-for="row in visible"
        :key="row.id"
        class="entry"
        @click="detail(row)"
      >
        <span><strong>{{ row.name }}</strong> · {{ row.code }}</span>
        <span>{{ direction(row.side) }} · {{ cashText(row) }}</span>
        <small>确认日 {{ row.confirmed_on || '待补' }} · {{ row.reason || '未填理由' }}</small>
      </button>
    </div>
    <Drawer
      :show="screen !== null"
      :title="screen === 'edit' ? (original ? '修正日记' : '新增日记') : screen === 'delete' ? '删除日记' : '操作详情'"
      @close="close"
    >
      <div class="journal space-y-4">
        <p
          v-if="error"
          role="alert"
        >
          {{ error }}
        </p>
        <form
          v-if="screen === 'edit'"
          class="journal-form"
          @submit.prevent="submit"
        >
          <label>基金代码<input
            v-model="form.code"
            required
            pattern="[0-9]{6}"
            inputmode="numeric"
            maxlength="6"
            @input="form.nav_date_evidence = null; hits = []; searchVersion++"
          ></label>
          <label>基金名称（含份额类别）<input
            v-model.trim="form.name"
            required
            @input="hits = []; searchVersion++"
          ></label>
          <Button
            type="button"
            variant="ghost"
            @click="search"
          >
            查找基金
          </Button>
          <button
            v-for="hit in hits"
            :key="hit.code"
            type="button"
            @click="selectFund(hit)"
          >
            {{ hit.name }} · {{ hit.code }}
          </button>
          <label>操作方向<select v-model="form.side"><option value="buy">买入</option><option value="sell">卖出</option></select></label>
          <label v-if="form.side === 'buy'">含费实付额（元）<input
            v-model="form.paid_amount"
            required
            inputmode="decimal"
          ></label>
          <label v-else>实际净到账额（元）<input
            v-model="form.received_amount"
            inputmode="decimal"
          ></label>
          <label>确认份额<input
            v-model="form.shares"
            inputmode="decimal"
          ></label>
          <template
            v-for="[key, label] in dateFields"
            :key="key"
          >
            <label v-if="key !== 'received_on' || form.side === 'sell'">{{ label }}
              <input
                v-model="form[key]"
                type="date"
                @input="key === 'nav_date' && (form.nav_date_evidence = null)"
              >
            </label>
            <label v-if="key === 'nav_date' && form.nav_date">净值归属日凭证摘录<input
              v-model.trim="form.nav_date_evidence"
              required
              placeholder="摘录注明归属日的文字，省略个人信息"
            ></label>
          </template>
          <label>理由<textarea
            v-model="form.reason"
            rows="2"
          /></label>
          <label>标签<input
            v-model="tagText"
            placeholder="多个标签用逗号分隔"
          ></label>
          <label class="check"><input
            v-model="checked"
            type="checkbox"
            required
          >我已核对渠道确认成功的凭证</label>
          <Button
            type="submit"
            variant="primary"
            :disabled="busy"
          >
            保存日记
          </Button>
        </form>
        <template v-else-if="original">
          <h3 class="font-medium">
            {{ original.name }} · {{ original.code }} · {{ direction(original.side) }}
          </h3>
          <p v-if="screen === 'delete'">
            永久删除这笔{{ direction(original.side) }}日记？确认日 {{ original.confirmed_on || '未知' }}，记录于 {{ new Date(original.created_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}。
          </p>
          <template v-else>
            <dl>
              <template
                v-for="[key, label] in dateFields"
                :key="key"
              >
                <template v-if="key !== 'received_on' || original.side === 'sell'">
                  <dt>{{ label }}</dt><dd>{{ original[key] || '待补' }}</dd>
                </template>
              </template>
              <template v-if="selectedNav">
                <dt>官方单位净值</dt><dd>{{ selectedNav }}</dd>
              </template>
              <dt>凭证摘录</dt><dd>{{ original.nav_date_evidence || '—' }}</dd>
              <dt>{{ original.side === 'buy' ? '含费实付额' : '实际净到账额' }}</dt><dd>{{ cashText(original) }}</dd>
              <dt>确认份额</dt><dd>{{ original.shares || '待补' }}</dd>
              <dt>理由</dt><dd>{{ original.reason || '—' }}</dd>
              <dt>标签</dt><dd>{{ original.tags.join('、') || '—' }}</dd>
              <dt>创建 / 更新</dt><dd>{{ new Date(original.created_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) }} / {{ new Date(original.updated_at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}</dd>
            </dl>
            <JournalHistory
              v-if="history"
              :entry="original"
              :entries="rows"
              @select="detail"
            />
            <Button
              v-else
              @click="history = true"
            >
              历史单位净值
            </Button>
          </template>
          <div class="flex flex-wrap gap-2">
            <template v-if="screen === 'delete'">
              <Button
                :disabled="busy"
                @click="screen = 'detail'"
              >
                取消
              </Button>
              <Button
                variant="danger"
                :disabled="busy"
                @click="submit"
              >
                确认删除
              </Button>
            </template>
            <template v-else>
              <Button @click="edit(original)">
                修正
              </Button>
              <Button
                variant="ghost"
                @click="screen = 'delete'"
              >
                删除日记
              </Button>
            </template>
          </div>
        </template>
      </div>
    </Drawer>
  </section>
</template>
<style scoped>
.journal-form { display: grid; gap: 14px; }
.journal-form label { display: grid; gap: 4px; font-size: 14px; }
.journal input:not([type=checkbox]), .journal textarea, .journal select {
  width: 100%; min-width: 0; min-height: 44px; padding: 8px 12px; border: 1px solid var(--border-subtle);
  border-radius: 8px; background: var(--bg-elevated); color: var(--text-primary); font-size: 16px;
}
.journal-form .check { display: flex; align-items: center; gap: 8px; min-height: 44px; }
.entry { display: grid; width: 100%; gap: 5px; text-align: left; padding: 14px; border: 1px solid var(--border-subtle); border-radius: 10px; background: var(--bg-elevated); }
.entry small, dt { color: var(--text-secondary); }
dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 7px 16px; font-size: 14px; }
dd, .entry { overflow-wrap: anywhere; }
</style>

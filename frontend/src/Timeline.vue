<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { duration, type Result } from './api'

const props = defineProps<{ result: Result; ordinary: boolean }>()
const metrics = props.result.metrics
const labels = {retrieve:'检索', decide:'模型决策', observe:'工具', finalize:'终结'}
interface Stage {
  seq:number; stage:keyof typeof labels; elapsedMs?:number; status?:string; tool?:string
}
const stages = ref<Stage[]>([])
const pending = ref(false)
const error = ref('')
let active: AbortController | undefined

function cancel() {
  active?.abort()
  active = undefined
  pending.value = false
}
onUnmounted(cancel)
function toggle(event: Event) {
  if (!(event.target as HTMLDetailsElement).open) cancel()
  else if (props.ordinary && !stages.value.length) load()
}
async function load() {
  if (pending.value) return
  const id = props.result.requestId
  const controller = new AbortController()
  active = controller
  error.value = ''
  pending.value = true
  const timeout = AbortSignal.timeout(4000)
  try {
    const res = await fetch('/api/traces/'+encodeURIComponent(id), {
      cache:'no-store', signal:AbortSignal.any([controller.signal, timeout]),
    })
    if (res.status === 404) {
      if (active === controller) error.value = '轨迹未启用或已过期'
      return
    }
    if (!res.ok) throw new Error()
    const body = await res.json()
    const rows:Stage[] = body.data?.steps
    if (body.requestId !== id || body.code !== 'OK' || !Array.isArray(rows) || !rows.length ||
        rows.sort((a,b)=>a.seq-b.seq).some((r,i)=>r.seq!==i+1 || !Object.hasOwn(labels,r.stage)))
      throw new Error()
    if (active === controller) stages.value = rows
  } catch {
    if (active === controller) error.value = timeout.aborted ? '轨迹查询超时' : '轨迹缺失或查询失败'
  } finally {
    if (active === controller) cancel()
  }
}
</script>

<template>
  <details class="meter" @toggle="toggle">
    <summary>阶段与请求用量 · 首事件 {{ duration(metrics?.firstEventMs) }} · 总耗时 {{ duration(metrics?.elapsedMs) }}</summary>
    <template v-if="ordinary">
      <p v-if="pending" role="status">正在读取已保存轨迹…</p>
      <p v-else-if="error" role="status">{{ error }} <button @click="load">重试查询</button></p>
      <template v-else>
        <p>已保存轨迹 · 按执行顺序</p>
        <ol>
          <li v-for="s in stages" :key="s.seq" :data-stage="s.stage">
            <span>{{ s.seq }} · {{ labels[s.stage] }} {{ s.tool }} {{ s.stage==='observe' ? s.status ?? '未知' : '' }}</span>
            <b>{{ duration(s.elapsedMs) }}</b>
          </li>
        </ol>
      </template>
    </template>
    <p v-else>离线回放 · 仅显示本次事件与用量</p>
    <!-- 步骤中的模型次数是累计值，计量直接使用 SSE 终态。 -->
    <template v-if="metrics">
      <p>最慢阶段 {{ metrics.slowest?.stage ?? '未知' }} {{ duration(metrics.slowest?.elapsedMs) }}</p>
      <p v-for="(c,key) in metrics.calls" :key="key">{{ key }} · {{ c.attempts }} 次 · 成功 {{ c.success }} · 失败 {{ c.failed }} · 取消 {{ c.cancelled }} · {{ duration(c.elapsedMs) }}</p>
      <p>命中缓存 · BM25 {{ metrics.cacheHits?.bm25 ?? '未知' }} · 工具 {{ metrics.cacheHits?.tool ?? '未知' }}</p>
      <p v-for="(v,k) in metrics.tokens" :key="k">{{ k }} Token · {{ v.known ?? '未知' }}（已报告 {{ v.reported }}/{{ v.expected }}）</p>
      <p>费用 {{ metrics.amount == null || !metrics.currency || metrics.gaps?.length ? '未知' : metrics.amount+' '+metrics.currency }}</p>
      <p v-if="metrics.gaps?.length">缺少计量项 · {{ metrics.gaps.join('、') }}</p>
    </template>
    <p v-else>请求用量与费用未知</p>
    <code>{{ result.requestId }}</code>
  </details>
</template>

<style scoped>
.meter {margin-top:16px;padding:14px 16px;border:1px solid var(--line);border-radius:12px;color:var(--muted);font-size:14px;overflow-wrap:anywhere}
summary {color:var(--blue);cursor:pointer;font-weight:600}
p {margin:8px 0}
ol {padding:0}
li {display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-bottom:1px solid var(--line)}
b {font-variant-numeric:tabular-nums;white-space:nowrap}
</style>

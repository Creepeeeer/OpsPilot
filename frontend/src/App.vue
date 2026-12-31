<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  Activity, AlertCircle, ArrowRight, Boxes, ChevronDown, CircleCheck, Clock3, FlaskConical,
  History, ListChecks, Play, RotateCcw, Settings2, SquareTerminal, Timer, Unplug,
  Pin, Columns2, X, Square, Check,
} from '@lucide/vue'
import { capabilities, diagnose, duration, tokens, type Result, type Scenario, type Step } from './api'
import Evidence from './Evidence.vue'
import Comparison from './Comparison.vue'
import Manual from './Manual.vue'
import Library from './Library.vue'
import Explore from './Explore.vue'
import type { KnowledgeMode } from './api'

const manual = ref(false)
const explore = ref(false)
const knowledge = ref<KnowledgeMode>()

const scenarios = ref<Scenario[]>([])
const logWindows = ref<number[]>([])
const connection = ref<'checking' | 'offline' | 'ready'>('checking')
const caseId = ref('R01')
const question = ref('')
const minutes = ref(5)
const result = ref<Result>()
const report = computed(() => result.value?.data)
const busy = ref(false)
const error = ref('')
const steps = ref<Step[]>([])
const stopped = ref(false)
const pinned = ref<Result>()
const comparing = ref(false)
let active: AbortController | undefined

async function connect() {
  connection.value = 'checking'
  try {
    const demo = await capabilities()
    knowledge.value = demo.mode === 'KNOWLEDGE' ? demo : undefined
    manual.value = !!knowledge.value
    explore.value = false
    scenarios.value = demo.cases
    logWindows.value = demo.logWindows ?? []
    connection.value = 'ready'
    reset()
  } catch {
    connection.value = 'offline'
  }
}
onMounted(connect)
onUnmounted(() => active?.abort())
// v-show 不卸载诊断页。离开时只终止在途请求，已完成的报告仍可用于对比。
watch(manual, hidden => { if (hidden && busy.value) stop() }, {flush:'sync'})

function clear() {
  active?.abort()
  active = undefined
  busy.value = false
  error.value = ''
  result.value = undefined
  steps.value = []
  stopped.value = comparing.value = false
}
function stop() {
  clear()
  stopped.value = true
}
function selectCase() {
  clear()
  question.value = scenarios.value.find(s => s.caseId === caseId.value)?.question ?? ''
}
function reset() {
  pinned.value = undefined
  caseId.value = 'R01'
  minutes.value = 5
  selectCase()
}
async function start() {
  if (busy.value || !question.value.trim() || connection.value !== 'ready') return
  clear()
  const input = { caseId: caseId.value, question: question.value.trim(), windowMinutes: minutes.value }
  const controller = new AbortController()
  active = controller
  busy.value = true
  try {
    const reply = await diagnose(input, controller.signal, step => {
      if (active === controller) steps.value.push(step)
    })
    if (active === controller) result.value = reply
  } catch (e) {
    if (active === controller) error.value = e instanceof Error ? e.message : '无法连接诊断服务'
  } finally {
    if (active === controller) busy.value = false
  }
}
</script>

<template>
  <header>
    <div class="wrap bar">
      <div class="brand"><img src="/mark.svg" alt="">OpsPilot</div>
      <span class="connection" :class="connection"><i/>{{ { ready: '服务已连接', offline: '未连接', checking: '连接中' }[connection] }}</span>
      <span class="mode"><FlaskConical/>{{ knowledge ? '本地知识库 · 回放观测' : '模型替身 · 回放观测' }}</span>
    </div>
  </header>
  <main class="wrap">
    <nav aria-label="工作台">
      <button :aria-pressed="!manual" :disabled="knowledge && !knowledge.replay" @click="manual = explore = false"><Activity/>故障诊断</button>
      <button :aria-pressed="manual && !explore" @click="manual = true; explore = false"><ListChecks/>{{ knowledge ? '知识库' : '手册检索' }}</button>
      <button v-if="knowledge" :disabled="!knowledge.readable" :aria-pressed="explore" @click="manual = explore = true">检索与问答</button>
    </nav>
    <div v-if="knowledge" v-show="manual && !explore"><Library :mode="knowledge"/></div>
    <Manual v-else-if="manual && connection === 'ready'"/>
    <div v-if="knowledge && explore"><Explore :mode="knowledge"/></div>
    <div v-show="!manual">
    <div class="heading">
      <h1>故障诊断</h1>
      <span class="target"><Boxes/>creepOJ</span>
      <div class="pins">
        <button v-if="pinned" @click="pinned = undefined; comparing = false"><Pin/>已固定 {{ pinned.input.caseId }}<X/></button>
        <button v-else-if="result" @click="pinned = result"><Pin/>固定本次结果</button>
        <button class="primary" v-if="result && pinned && result.requestId !== pinned.requestId"
                @click="comparing = !comparing"><Columns2/>{{ comparing ? '关闭对比' : '与当前结果对比' }}</button>
      </div>
    </div>
    </div>
    <div v-if="connection === 'offline'" role="alert" class="error">
      <Unplug/>未检测到演示服务。请在 backend 运行 <code>uv run python -m evals.demo</code> 并检查代理端口。
      <button @click="connect">重新连接</button>
    </div>
    <Comparison v-if="!manual && pinned && result && comparing" :left="pinned" :right="result"/>
    <div v-show="!manual && !comparing" class="grid">
      <section>
        <form class="panel" @submit.prevent="start">
          <h2><Settings2/>诊断请求</h2>
          <div class="controls">
            <label>回放案例
              <span class="select"><History/>
                <select v-model="caseId" :disabled="connection !== 'ready'" @change="selectCase">
                  <option v-for="s in scenarios" :key="s.caseId">{{ s.caseId }}</option>
                </select><ChevronDown/>
              </span>
            </label>
            <label>观测窗口
              <span class="select"><Clock3/>
                <select v-model="minutes" :disabled="busy" @change="clear">
                  <option v-for="n in 15" :key="n" :value="n">{{ n }} 分钟</option>
                </select><ChevronDown/>
              </span>
            </label>
          </div>
          <p v-if="logWindows.length && !logWindows.includes(minutes)" class="hint" role="status">
            样例日志仅提供 {{ logWindows.join('、') }} 分钟汇总，其他窗口可能缺少证据
          </p>
          <label>故障描述
            <span class="textarea">
              <textarea v-model="question" :disabled="busy" maxlength="1000" placeholder="输入排队、沙箱或日志相关问题" @input="clear" @keydown.ctrl.enter.prevent="start"/>
              <span>{{ question.length }} / 1000</span>
            </span>
          </label>
          <div class="actions">
            <button class="primary" :disabled="busy || !question.trim() || connection !== 'ready'">
              <Play fill="currentColor"/>{{ busy ? '诊断中…' : '开始诊断' }}
            </button>
            <button v-if="busy" type="button" @click="stop"><Square/>停止</button>
            <button v-else type="button" @click="reset"><RotateCcw/>重置</button>
            <span class="shortcut"><kbd>Ctrl</kbd> + <kbd>Enter</kbd></span>
          </div>
        </form>
        <article class="panel report" aria-live="polite">
          <h2><Activity/>诊断报告
            <small v-if="report" :class="report.status === 'SUPPORTED' ? 'ok' : 'warn'">
              <CircleCheck v-if="report.status === 'SUPPORTED'"/><AlertCircle v-else/>
              {{ report.status === 'SUPPORTED' ? '有证据支持' : '证据不足' }}
            </small>
          </h2>
          <ol v-if="steps.length" class="timeline">
            <li v-for="(step,i) in steps" :key="i">
              <Check/>
              <template v-if="'stage' in step">检索 {{ step.count }} 段</template>
              <template v-else>{{ step.id }} · {{ step.status }} · {{ duration(step.elapsedMs) }}</template>
            </li>
            <li v-if="report"><Check/>核验完成</li>
          </ol>
          <div v-if="error" role="alert" class="error"><AlertCircle/>执行失败 · {{ error }}</div>
          <div v-else-if="stopped" class="waiting"><Square/>已停止，可重新发起诊断</div>
          <template v-else-if="report">
            <p class="conclusion">{{ report.conclusion }}</p>
            <div class="finding"><AlertCircle/><strong>信息缺口</strong><span>{{ report.unknowns.join(' ') }}</span></div>
            <div class="finding"><ArrowRight/><strong>下一步</strong><span>{{ report.nextChecks.join(' ') }}</span></div>
            <footer>
              <span><Timer/>{{ duration(report.usage.elapsedMs) }}</span>
              <span>模型 {{ report.usage.modelCalls }} 次</span>
              <span>工具 {{ report.usage.toolAttempts }} 次</span>
              <span>Token 入 / 出 {{ tokens(report.usage) }}</span>
              <code>{{ report.stopReason }}</code>
            </footer>
            <details v-if="result?.metrics" class="meter">
              <summary>请求用量 · 首事件 {{ duration(result.metrics.firstEventMs) }} · 总耗时 {{ duration(result.metrics.elapsedMs) }}</summary>
              <p>最慢阶段 {{ result.metrics.slowest?.stage }} {{ duration(result.metrics.slowest?.elapsedMs ?? null) }}</p>
              <p v-for="(c,key) in result.metrics.calls" :key="key">{{ key }} · {{ c.attempts }} 次 · 成功 {{ c.success }} · 失败 {{ c.failed }} · 取消 {{ c.cancelled }} · {{ duration(c.elapsedMs) }}</p>
              <p>命中缓存 · BM25 {{ result.metrics.cacheHits.bm25 }} · 工具 {{ result.metrics.cacheHits.tool }}</p>
              <p v-for="(v,k) in result.metrics.tokens" :key="k">{{ k }} Token · {{ v.known ?? '未知' }}（已报告 {{ v.reported }}/{{ v.expected }}）</p>
              <p>费用 {{ result.metrics.amount===null ? '未知' : result.metrics.amount+' '+result.metrics.currency }}</p>
              <p v-if="result.metrics.gaps.length">缺少计量项 · {{ result.metrics.gaps.join('、') }}</p>
              <code>{{ result.requestId }}</code>
            </details>
          </template>
          <div v-else class="waiting">
            <SquareTerminal/><div><strong>{{ busy ? '正在核验现场证据…' : '等待发起诊断' }}</strong>
            <p>运行后将在此展示结论、信息缺口和后续检查建议。</p></div>
          </div>
        </article>
      </section>
      <Evidence :key="result?.requestId" :report="report"/>
    </div>
    <div class="note"><ListChecks/>{{ knowledge ? '普通模式 · 文档修改会保存至配置的知识库，现场观测仍使用回放。' : '本地回放环境，仅使用模拟观测，不会对真实服务执行操作。' }}</div>
  </main>
</template>

<style scoped>
.meter {margin-top:16px;padding:14px 16px;border:1px solid var(--line);border-radius:12px;color:var(--muted);font-size:14px;overflow-wrap:anywhere}
.meter summary {color:var(--blue);cursor:pointer;font-weight:600}
.meter p {margin:8px 0}
</style>

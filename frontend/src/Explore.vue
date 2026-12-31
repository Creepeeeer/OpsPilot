<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { Search, Columns2, MessageSquare, BookOpen } from '@lucide/vue'
import Evidence from './Evidence.vue'
import type { KnowledgeMode, Citation } from './api'
import { api, identity, mixedVersions, message, type Hit } from './kb'

const props = defineProps<{mode:KnowledgeMode}>()
const strategies = ['BM25','VECTOR','HYBRID']
const selected = ref('BM25')
const strategy = ref(props.mode.embedding ? 'HYBRID' : 'BM25')
const allowFallback = ref(false)
const query = ref('')
const columns = ref<{name:string; hits:Hit[]; error?:string; degraded?:boolean}[]>([])
interface Answer { answer:string; status:string; citations:(Citation & {documentId:string; chunkId:string})[] }
const answered = ref<Answer>()
const problem = ref('')
const busy = ref(false)
const searched = ref('')
const history = ref<string[]>([])
const asked = ref('')
const hits = computed(()=>columns.value.flatMap(c=>c.hits))
const mixed = computed(()=>mixedVersions([...hits.value, ...(answered.value?.citations ?? [])]))
const keys = computed(()=>[...new Set(hits.value.map(identity))])
let current:AbortController|undefined

function cancel() {
  current?.abort()
  current = undefined
  busy.value = false
}
onUnmounted(cancel)
function clearTopic() {
  cancel()
  history.value = []
  answered.value = undefined
  columns.value = []
  query.value = problem.value = asked.value = searched.value = ''
}
function submit(action:'search'|'compare'|'ask'|'follow') {
  const text = query.value.trim()
  if (!text || busy.value) return
  const controller = current = new AbortController()
  busy.value = true
  problem.value = ''
  const post = <T,>(path:string, body:object)=>api<T>(path,{
    method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(body),signal:controller.signal,
  })
  // 只有主动提问才生成回答。保留独立的问题和快照，后续检索不覆盖已有引用。
  async function execute() {
    if (action === 'ask' || action === 'follow') {
      const previous = action==='follow' ? history.value : []
      if ([...previous,text].join(' ').length > 1000) {
        problem.value = '问题合计超过 1000 字符，请精简问题或清空上下文。'
        return
      }
      const reply = await post<Answer>('answers',previous.length ? {question:text,history:previous} : {question:text})
      if (controller === current) {
        history.value = [...previous,text].slice(-2)
        answered.value = reply
        asked.value = text
      }
      return
    }
    columns.value = []
    const results = await Promise.all((action==='compare' ? strategies : [strategy.value]).map(async name=>{
      try {
        const allow = action==='search' && allowFallback.value && name!=='BM25'
        const result = await post<{hits:Hit[]; strategy:string; warnings:string[]}>('retrieval/search',
          {query:text,strategy:name,...(allow && {allowKeywordFallback:true})})
        const degraded = allow && result.strategy==='BM25' && result.warnings.includes('VECTOR_TEMPORARILY_UNAVAILABLE')
        if (result.strategy !== name && !degraded) throw Error()
        return {name:result.strategy,hits:result.hits,degraded}
      } catch(e) { return {name,hits:[],error:message(e)} }
    }))
    if (controller===current) {
      selected.value = results[0].name
      columns.value = results
      searched.value = text
    }
  }
  execute().catch(e=>{ if (controller===current) problem.value=message(e) })
    .finally(()=>{ if (controller===current) busy.value=false })
}
</script>

<template>
  <div class="heading"><h1>检索与问答</h1><span class="target">文档证据</span></div>
  <section>
    <form class="panel" @submit.prevent="submit('search')">
      <label>输入问题或关键词
        <textarea v-model="query" maxlength="1000" @input="cancel" placeholder="例如，校准周期是多少？"/>
      </label>
      <div class="actions">
        <select aria-label="检索策略" v-model="strategy" :disabled="busy">
          <option v-for="s in strategies" :key="s" :disabled="s!=='BM25' && !mode.embedding">{{ s }}</option>
        </select>
        <button :disabled="!query.trim() || busy"><Search/>检索</button>
        <button type="button" @click="submit('compare')" :disabled="!query.trim() || busy || !mode.embedding"><Columns2/>三路对比</button>
        <button type="button" class="primary" @click="submit('ask')" :disabled="!query.trim() || busy || !mode.chat"><MessageSquare/>提问</button>
        <button v-if="history.length" type="button" @click="submit('follow')" :disabled="busy || !query.trim()">追问</button>
        <button v-if="history.length || busy" type="button" @click="clearTopic">清空上下文</button>
        <button v-if="busy" type="button" @click="cancel">取消</button>
      </div>
      <label v-if="mode.embedding && strategy!=='BM25'" class="fallback">
        <input type="checkbox" v-model="allowFallback" :disabled="busy">单路检索遇到向量服务临时故障时允许仅查关键词
      </label>
      <div v-if="history.length" class="topic">
        <strong>追问上下文 · 最近 {{ history.length }} 个问题</strong>
        <ol><li v-for="(q,i) in history" :key="i">{{ q }}</li></ol>
        追问会重新检索，不沿用旧答案。「提问」开始新话题。
      </div>
      <p v-if="busy" class="hint" role="status">正在请求文档服务…</p>
      <p class="hint">{{ mode.embedding ? '对比会分别请求三路，可能调用两次查询向量。仅按名次比较。' : '向量服务未启用，仅可用 BM25。' }}
        {{ !mode.chat ? '聊天服务未配置。' : '提问仅使用文档，不查询现场工具。' }}</p>
    </form>
    <p class="error" role="alert" v-if="problem">{{ problem }}</p>
    <div v-if="answered" class="grid">
      <article class="panel"><h2><MessageSquare/>{{ answered.status==='SUPPORTED' ? '文档回答' : '证据不足' }}</h2>
        <p class="hint">{{ asked }}</p><small v-if="answered.status==='SUPPORTED'">原文摘录 · 适用条件请核对引用</small><p class="answer">{{ answered.answer }}</p>
      </article>
      <Evidence v-if="answered.citations.length" documents-only :report="{citations:answered.citations,observations:[]}"/>
    </div>
    <template v-if="columns.length">
      <h2 class="query"><BookOpen/>检索结果 · {{ searched }}</h2>
      <p v-if="mixed" class="warn" role="alert">同一文档出现不同版本，不能直接比较。请重新检索。</p>
      <div v-if="columns.length>1" class="switcher" role="group" aria-label="查看策略">
        <button v-for="c in columns" :key="c.name" :aria-pressed="selected===c.name" @click="selected=c.name">
          {{ c.name }} · {{ c.error?'失败':c.hits.length }}
        </button>
      </div>
      <div class="columns">
        <article class="panel" v-for="column in columns" :key="column.name" :class="{other:column.name!==selected}">
          <h2>{{ column.name }} <small v-if="!column.error">{{ column.hits.length }} 个片段</small></h2>
          <p v-if="column.degraded" class="warn" role="alert">向量服务暂时不可用，仅展示 BM25 关键词匹配，可能漏掉同义表达。</p>
          <p v-if="column.error" role="alert" class="error">{{ column.error }}</p>
          <p v-else-if="!column.hits.length" class="hint">未找到匹配片段</p>
          <div v-for="(h,rank) in column.hits" :key="identity(h)" class="hit">
            <b class="rank">#{{ rank+1 }}</b> <code>{{ column.name }} / {{ h.id }} · 片段 {{ keys.indexOf(identity(h))+1 }} · v{{ h.revision }}</code>
            <strong>{{ h.sectionPath }}</strong><small>{{ h.title }} · {{ h.sourceKey }}</small>
            <p>{{ h.excerpt }}</p>
            <small>关键词名次 {{ h.keywordRank ?? '未知' }} · 向量名次 {{ h.vectorRank ?? '未知' }}</small>
          </div>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.fallback {display:flex;align-items:center;gap:8px;margin-top:14px;font-size:14px}
.fallback input {width:16px;height:16px}
textarea {margin-top:9px;min-height:76px;height:76px;padding:12px}
.actions {flex-wrap:wrap;margin-top:12px}
select {width:auto;appearance:auto;padding:0 12px}
.columns {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr));gap:16px}
.hit {border-top:1px solid var(--line);padding:18px 0;margin-top:16px}
.hit code {color:var(--blue);font-weight:600}
.hit strong {display:block;margin:12px 0 6px}
.hit p,.answer {white-space:pre-wrap;line-height:1.8}
.query {overflow-wrap:anywhere}
.topic {margin-top:14px;border-radius:10px;background:#f1f6ff;padding:12px 16px;font-size:14px;line-height:1.6;color:#385279}
.topic ol {margin:5px 0;padding-left:22px;color:#17253c}
.rank {background:#e8f0ff;color:#224da9;padding:4px 7px;border-radius:6px;font-size:13px}
.hit small {padding-left:0}
.hit p,.answer {margin:10px 0}
.switcher {display:none}
@media(max-width:1050px){
  .switcher {display:flex;padding:4px;background:#e5ebf6;border-radius:12px}
  .switcher button {flex:1;padding:0 3px;background:none;border:none;color:#52647e;font-size:13px}
  .switcher button[aria-pressed=true] {background:white;box-shadow:0 2px 5px #1231;color:var(--blue)}
  .columns {grid-template-columns:minmax(0,1fr)}
  .other {display:none}
}
@media(max-width:580px){
  .actions {gap:8px}
  .actions>* {padding:0 10px;font-size:13px;flex:auto}
  .fallback input {flex:none}
}
:deep(.evidence) {min-height:0}
small {font-size:13px;color:var(--muted)}
</style>

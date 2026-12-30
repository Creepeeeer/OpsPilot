<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { Search, BookOpen, ChevronDown } from '@lucide/vue'
import { searchManual, type ManualResults } from './api'

const query = ref('')
const data = ref<ManualResults>()
const busy = ref(false)
const failed = ref(false)
let active: AbortController | undefined

function clear() {
  active?.abort()
  active = undefined
  busy.value = failed.value = false
  data.value = undefined
}
onUnmounted(clear)

async function submit() {
  if (!query.value.trim() || busy.value) return
  clear()
  const current = active = new AbortController()
  busy.value = true
  try {
    const result = await searchManual(query.value.trim(), current.signal)
    if (current === active) data.value = result
  } catch {
    if (current === active) failed.value = true
  } finally {
    if (current === active) busy.value = false
  }
}
</script>

<template>
  <section class="manual">
    <div class="heading"><h1>手册检索</h1><span class="target"><BookOpen/>排队排障 · BM25</span></div>
    <form class="panel" @submit.prevent="submit">
      <div class="search-line">
        <input v-model="query" type="search" maxlength="500" aria-label="查询手册"
          placeholder="输入标识或症状，例如 judge_task、消费者为零" @input="clear">
        <button class="primary" :disabled="!query.trim() || busy"><Search/>{{ busy ? '检索中' : '检索' }}</button>
      </div>
      <p class="hint">仅检索演示手册，分数只用于本次检索的相对排序。检索编号与诊断证据独立。</p>
      <div v-if="data" class="terms" role="status">
        {{ data.results.length }} 个匹配章节 · 去重分词
        <code v-for="term in data.terms" :key="term">{{ term }}</code>
      </div>
    </form>
    <p v-if="failed" class="error" role="alert">手册检索暂不可用，请检查演示服务后重试。</p>
    <p v-else-if="data && !data.results.length" class="waiting" role="status">未找到匹配章节，试试更具体的术语。</p>
    <article v-for="hit in data?.results" :key="hit.chunkId" class="panel">
      <h2><b>{{ hit.id }}</b>{{ hit.sectionPath }}<code>{{ hit.score.toFixed(3) }}</code></h2>
      <p class="excerpt">{{ hit.excerpt }}</p>
      <details>
        <summary>分数明细 · 片段 {{ hit.chunkId }} · v{{ hit.revision }}<ChevronDown/></summary>
        <div class="scores" tabindex="0">
          <table>
            <thead><tr><th>命中词</th><th>词频 tf</th><th>文档数 df</th><th>idf</th><th>长度归一项</th><th>贡献</th></tr></thead>
            <tbody><tr v-for="p in hit.parts" :key="p.term">
              <td>{{ p.term }}</td><td>{{ p.tf }}</td><td>{{ p.df }}</td>
              <td>{{ p.idf.toFixed(3) }}</td><td>{{ p.norm.toFixed(3) }}</td><td>{{ p.score.toFixed(3) }}</td>
            </tr></tbody>
          </table>
        </div>
      </details>
    </article>
  </section>
</template>

<style scoped>
.manual {max-width:920px;margin:auto;overflow-wrap:anywhere}
.search-line,.terms {display:flex;align-items:center;gap:10px}
input {font:inherit;min-width:0;flex:1;height:44px;border:1px solid #ccd6e5;border-radius:9px;padding:0 12px}
.terms {flex-wrap:wrap;font-size:13px;color:var(--muted)}
.terms code,h2 b {color:#244eb4;background:#edf3ff;padding:4px 7px;border-radius:6px}
article {margin-top:16px}
h2 {flex-wrap:wrap}
h2 code {margin-left:auto;color:var(--blue);font-size:16px}
.excerpt {white-space:pre-wrap;line-height:1.85;color:#354866}
summary {color:var(--blue);font-size:14px}
.scores {overflow:auto}
table {width:100%;font-variant-numeric:tabular-nums;font-size:13px;border-collapse:collapse;text-align:right}
td,th {padding:10px;white-space:nowrap;border-bottom:1px solid var(--line)}
th {background:#f5f8fc;color:#465976}
td:first-child,th:first-child {text-align:left}
td:last-child {color:var(--blue);font-weight:600}
</style>

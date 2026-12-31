<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Files, UploadCloud, Trash2, RefreshCw, FileText } from '@lucide/vue'
import { api, ApiError, checkFile, message, type DocumentRow } from './kb'
import type { KnowledgeMode } from './api'

const props = defineProps<{mode: KnowledgeMode}>()
const rows = ref<DocumentRow[]>()
const busy = ref(false)
const problem = ref('')
const notice = ref('')
const file = ref<File>()
const key = ref('')
const title = ref('')
const page = ref(1)
const total = ref(0)
const size = 5
const pending = ref<DocumentRow>()
const target = computed(()=>rows.value?.find(row=>row.sourceKey===key.value))
const dialog = ref<HTMLDialogElement>()

async function load(n:number) {
  const data = await api<{records:DocumentRow[],total:number}>(`documents?page=${n}&pageSize=${size}`)
  if (n>1 && !data.records.length) return load(Math.max(1,Math.ceil(data.total/size)))
  rows.value = data.records
  total.value = data.total
  page.value = n
}
async function perform(task:()=>Promise<void>) {
  if (busy.value) return
  busy.value = true
  problem.value = notice.value = ''
  try { await task() }
  catch(e) {
    problem.value = message(e)
    if (e instanceof ApiError && [409,404].includes(e.status)) {
      try { await load(page.value) } catch { rows.value = undefined }
    }
  } finally { busy.value = false }
}
const refresh = (n:number) => perform(()=>load(n))
onMounted(()=>{ if (props.mode.readable) refresh(1) })

function choose(event:Event) {
  file.value = (event.target as HTMLInputElement).files?.[0]
  problem.value = file.value ? checkFile(file.value) : ''
  notice.value = ''
}
async function upload() {
  if (!file.value || checkFile(file.value)) return
  const form = new FormData()
  const seen = target.value
  if (seen) {
    if (!window.confirm(`确认按「${seen.title}」v${seen.revision} 导入？内容不同将替换该版本。`)) return
    form.set('documentId',seen.id)
    form.set('expectedRevision',String(seen.revision))
  }
  form.set('file',file.value,file.value.name)
  form.set('sourceKey',key.value)
  form.set('title',title.value)
  const result = await api<{action:'CREATED'|'UNCHANGED'|'REPLACED',revision:number,chunkCount:number}>(
    'documents',{method:'POST',body:form})
  const label = {CREATED:'已新增', UNCHANGED:'未变化', REPLACED:'已替换'}[result.action]
  notice.value = `${label} · v${result.revision} · ${result.chunkCount} 个片段`
  await load(1)
}
function confirm(row:DocumentRow) {
  pending.value = row
  dialog.value?.showModal()
}
async function remove() {
  const row = pending.value
  dialog.value?.close()
  pending.value = undefined
  if (!row) return
  await api(`documents/${row.id}?revision=${row.revision}`,{method:'DELETE'})
  notice.value = `已删除「${row.title}」`
  await load(page.value)
}
</script>

<template>
  <div class="heading"><h1>知识库</h1><span class="target">本地文档</span></div>
  <div v-if="!mode.readable" class="error" role="alert">知识库未配置。请配置专属数据库并重启普通服务。</div>
  <div v-else class="library">
    <form class="panel importer" @submit.prevent="perform(upload)">
      <h2><UploadCloud/>导入文档</h2>
      <p class="hint">覆盖前请翻到原文档所在页，确认所见版本。内容、标题和处理规则未变时跳过向量生成。</p>
      <fieldset :disabled="busy || !mode.embedding">
        <label>逻辑名 · sourceKey<input required pattern="[a-z0-9][a-z0-9._\-]{0,127}" v-model.trim="key" placeholder="queue-guide"></label>
        <p v-if="key" class="revision" aria-live="polite">
          <strong>{{ key }}</strong>
          <template v-if="target">当前 v{{ target.revision }} · 变更将替换旧版及其片段，需再次确认。</template>
          <template v-else>本页未匹配 · 仅尝试新增，不覆盖其他页的同名文档。</template>
        </p>
        <label>标题<input required maxlength="200" v-model.trim="title" placeholder="排队排障手册"></label>
        <label class="pick">选择文件<input type="file" accept=".md,.txt" required @change="choose">
          <span>{{ file ? file.name+' · '+file.size+' 字节' : 'Markdown / TXT · UTF-8 · 最大 1 MiB' }}</span>
        </label>
        <button class="primary" :disabled="!file || !!checkFile(file) || !key || !title"><UploadCloud/>导入文档</button>
      </fieldset>
      <p v-if="!mode.embedding" class="hint">未启用向量服务，无法导入或覆盖。</p>
    </form>
    <section class="panel docs">
      <h2><Files/>文档列表 <small v-if="rows">{{ total }} 篇</small>
        <button :disabled="busy" @click="refresh(page)"><RefreshCw/>刷新</button></h2>
      <div v-if="problem" role="alert" class="error">{{ problem }}</div>
      <p v-if="notice" class="ok" role="status">{{ notice }}</p>
      <p v-if="busy" role="status">正在处理…</p>
      <p class="waiting" v-else-if="rows && !rows.length">还没有文档，导入后可检索和引用。</p>
      <div v-for="row in rows" :key="row.id" class="docrow">
        <FileText/><div><strong>{{ row.title }}</strong> <b>v{{ row.revision }}</b>
          <p>{{ row.sourceKey }} · {{ row.chunkCount }} 个片段 · {{ new Date(row.updatedAt).toLocaleString() }}</p></div>
        <button :disabled="busy" @click="confirm(row)" :aria-label="'删除 '+row.title"><Trash2/>删除</button>
      </div>
      <div class="paging" v-if="rows && total>size">
        <button :disabled="busy || page===1" @click="refresh(page-1)">上一页</button>
        {{ page }} / {{ Math.ceil(total/size) }}
        <button :disabled="busy || page*size>=total" @click="refresh(page+1)">下一页</button>
      </div>
    </section>
    <dialog ref="dialog" aria-label="删除确认">
      <h2>确认删除「{{ pending?.title }}」v{{ pending?.revision }}？</h2>
      <p>文档及其全部片段将被删除。</p>
      <div class="paging"><button autofocus @click="dialog?.close()">取消</button>
        <button class="danger" @click="perform(remove)">确认删除</button></div>
    </dialog>
  </div>
</template>

<style scoped>
.library {display:grid;grid-template-columns:minmax(280px,1fr) minmax(0,2fr);gap:22px;align-items:start;overflow-wrap:anywhere}
fieldset {border:0;padding:0;margin:20px 0 0;min-width:0;display:grid;gap:18px}
input {display:block;width:100%;font:inherit;font-weight:400;border-radius:8px;border:1px solid #ccd6e5;padding:11px;margin-top:6px}
.pick {border:1px dashed #9fb4dd;background:#f4f8ff;border-radius:10px;padding:16px}
.revision {margin-top:-6px;background:#eef4ff;border-left:3px solid var(--blue);padding:10px 12px;color:#385279;font-size:13px;line-height:1.65}
.revision strong {display:block}
fieldset {grid-template-columns:minmax(0,1fr)}
.pick input {border:none;padding:8px 0}
.pick span,.docrow p {font-size:13px;color:var(--muted);font-weight:400;line-height:1.6}
.docs {display:block}
.docs h2 button,.docrow button {margin-left:auto;flex:none;font-size:13px;padding:0 12px}
.docrow,.paging {display:flex;align-items:center;gap:12px;border-top:1px solid var(--line);padding:18px 0}
.docrow:first-of-type {margin-top:16px}
.docrow p {margin:6px 0 0}
.docrow b {color:var(--blue);font-size:12px}
.docrow>svg {color:var(--blue);height:24px;width:24px}
.paging {justify-content:flex-end;padding-bottom:0;color:var(--muted)}
dialog {border:0;border-radius:16px;max-width:min(460px,92vw);padding:26px;color:inherit}
dialog::backdrop {background:#13213c66}
.danger {color:white;background:#b52f29}
@media(max-width:820px){.library{grid-template-columns:minmax(0,1fr)}}
</style>

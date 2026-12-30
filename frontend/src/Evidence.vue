<script setup lang="ts">
import { BookOpen, ChevronDown, FileText, Layers, Radio } from '@lucide/vue'
import { observationTime, type Report } from './api'

defineProps<{ report?: Pick<Report,'observations'|'citations'>; documentsOnly?: boolean }>()
</script>

<template>
  <aside class="panel evidence">
    <h2><Layers/>证据面板 <span class="count">{{ (report?.citations.length ?? 0) + (report?.observations.length ?? 0) }}</span></h2>
    <div v-if="!report?.observations.length && !report?.citations.length" class="empty">
      <svg viewBox="0 0 220 150" aria-hidden="true">
        <defs>
          <pattern id="grid" width="12" height="12" patternUnits="userSpaceOnUse">
            <circle cx="2" cy="2" r="1" fill="#cfddf8"/>
          </pattern>
        </defs>
        <rect width="220" height="150" fill="url(#grid)"/>
        <g stroke="#a5bdeb" stroke-width="1.5" stroke-linejoin="round">
          <path d="M30 65h30l15 15M144 65l19-25h30" stroke-dasharray="4 4" fill="none"/>
          <circle cx="26" cy="65" r="4" fill="white"/><circle cx="194" cy="40" r="4" fill="#81a4f3"/>
          <path d="M52 103l58-28 58 28-58 29z" fill="#deeaff"/>
          <path d="M52 92l58-28 58 28-58 29z" fill="#eff5ff"/>
          <path d="M52 81l58-28 58 28-58 29z" fill="white"/>
          <path d="M85 21h38l14 14v48H85z" fill="#f7fbff" stroke="#779cfa"/>
          <path d="M123 21v14h14M95 44h30M95 54h25M95 64h17" fill="none" stroke="#84a8fa" stroke-width="3"/>
        </g>
        <g stroke="#376aec" stroke-width="5" stroke-linecap="round">
          <circle cx="133" cy="73" r="15" fill="#e0edff" fill-opacity=".9"/><path d="M144 85l13 13"/>
        </g>
      </svg>
      <strong>{{ report ? '没有可展示的证据' : '等待采集证据' }}</strong>
      <p>诊断时可在这里查看工具观测与手册引用</p>
    </div>
    <template v-else-if="report">
      <h3 v-if="!documentsOnly"><Radio/>工具观测 · {{ report.observations.length }}</h3>
      <details v-for="o in report.observations" :key="o.id">
        <summary><b>{{ o.id }}</b><code>{{ o.tool }}</code><small :class="o.status === 'OK' ? 'ok' : 'warn'">{{ o.status }}</small><ChevronDown/></summary>
        <div class="detail"><p>{{ o.summary }}</p><time>{{ observationTime(o) }}</time></div>
      </details>
      <h3><BookOpen/>手册引用 · {{ report.citations.length }}</h3>
      <p v-if="!report.citations.length" class="hint">本次报告未引用手册</p>
      <details v-for="d in report.citations" :key="d.id">
        <summary><b class="doc">{{ d.id }}</b><span>{{ d.sectionPath }}</span><ChevronDown/></summary>
        <div class="detail"><time><FileText/>{{ d.title }} {{ d.sourceKey }} · 版本 {{ d.revision }}</time><p>{{ d.excerpt }}</p></div>
      </details>
    </template>
  </aside>
</template>

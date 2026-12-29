<script setup lang="ts">
import { computed } from 'vue'
import { Columns2 } from '@lucide/vue'
import { duration, observationTime, type Result, type Reading } from './api'

const props = defineProps<{ left: Result; right: Result }>()
const runs = computed(() => [props.left, props.right])
const same = computed(() => props.left.input.question === props.right.input.question &&
                            props.left.input.windowMinutes === props.right.input.windowMinutes)
function signature(o: Reading) {
  const args = Object.entries(o.arguments).sort().map(([key, value]) => key + '=' + value)
  return o.tool + '(' + args.join(', ') + ')'
}
// 跨请求按工具和参数对齐。同名 T1 只在所属报告中解析。
const tools = computed(() => [...new Set(runs.value.flatMap(r => r.readings.map(signature)))])
function values(run: Result, key: string) {
  return run.readings.filter(o => signature(o) === key)
}
</script>

<template>
  <section class="panel comparison">
    <h2><Columns2/>回放对比</h2>
    <p v-if="!same" class="warn">问题或观测窗口不同，比较时请注意条件差异。</p>
    <div class="pair">
      <div v-for="(r, i) in runs" :key="r.requestId">
        <h2>{{ r.input.caseId }} <small :class="r.data.status === 'SUPPORTED' ? 'ok' : 'warn'">
          {{ r.data.status === 'SUPPORTED' ? '有证据支持' : '证据不足' }}</small></h2>
        <code>{{ i ? '当前' : '固定' }} · {{ r.requestId.slice(0, 8) }} · {{ r.input.windowMinutes }} 分钟</code>
        <p>{{ r.input.question }}</p>
      </div>
    </div>
    <div class="pair conclusions">
      <strong v-for="r in runs" :key="r.requestId">{{ r.data.conclusion }}</strong>
    </div>
    <div v-for="key in tools" :key="key" class="tool-row">
      <code>{{ key }}</code>
      <div class="pair">
        <div v-for="r in runs" :key="r.requestId">
          <div v-for="o in values(r,key)" :key="r.requestId + o.id">
            <b>{{ r.input.caseId }} / {{ o.id }}</b> · {{ o.status }} · {{ duration(o.elapsedMs) }}
            <p>{{ o.summary }}</p>
            <time>{{ observationTime(o) }}</time>
          </div>
          <span v-if="!values(r,key).length" class="hint">未查询</span>
        </div>
      </div>
    </div>
    <div class="pair">
      <div v-for="r in runs" :key="r.requestId">
        <strong>信息缺口</strong><p>{{ r.data.unknowns.join(' ') }}</p>
        <strong>下一步</strong><p>{{ r.data.nextChecks.join(' ') }}</p>
        <details v-for="doc in r.data.citations" :key="doc.id">
          <summary>{{ r.input.caseId }} / {{ doc.id }} · {{ doc.sectionPath }} · v{{ doc.revision }}</summary>
          <div class="detail">{{ doc.excerpt }}</div>
        </details>
      </div>
    </div>
  </section>
</template>

export interface Scenario { caseId: string; question: string }
export interface Input extends Scenario { windowMinutes: number }
export interface Observation {
  timeBasis?: 'SOURCE' | 'LOCAL_READ'
  id: string; tool: string; status: string; observedAt: string | null; summary: string
}
export interface Citation {
  title?: string
  id: string; sectionPath: string; revision: number; excerpt: string; sourceKey: string
}
export interface ManualResults {
  terms: string[]
  results: (Citation & { chunkId: string; score: number; parts: {
    term: string; tf: number; df: number; idf: number; norm: number; score: number
  }[] })[]
}

export async function searchManual(query: string, signal: AbortSignal): Promise<ManualResults> {
  const res = await fetch('/api/demo/retrieval', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query, topK: 6 }),
  })
  const body = await res.json()
  if (!res.ok || body.code !== 'OK' || !Array.isArray(body.data?.results)) throw new Error('检索失败')
  return body.data
}
export interface Report {
  caseId: string
  status: 'SUPPORTED' | 'INSUFFICIENT'
  stopReason: string
  conclusion: string
  unknowns: string[]
  nextChecks: string[]
  observations: Observation[]
  citations: Citation[]
  usage: { modelCalls: number; toolAttempts: number; elapsedMs: number | null; inputTokens: number | null; outputTokens: number | null }
}
export interface Reading extends Observation {
  arguments: Record<string, string | number>
  elapsedMs: number | null
}
export type Step = { stage: 'RETRIEVED'; count: number } | Reading
export interface Metrics {
  firstEventMs:number|null; elapsedMs:number; slowest:{stage:string;elapsedMs:number}|null
  calls:Record<string,{attempts:number;success:number;failed:number;cancelled:number;elapsedMs:number}>
  cacheHits:{bm25:number;tool:number}
  tokens:Record<string,{known:number|null;reported:number;expected:number}>
  amount:string|null;currency:string|null;gaps:string[]
}
export interface Result { metrics?:Metrics; requestId: string; data: Report; input: Input; readings: Reading[] }

export function observationTime(o: Observation) {
  if (!o.observedAt) return '时间未知'
  const label = o.timeBasis === 'LOCAL_READ' ? '本机读取' : o.timeBasis === 'SOURCE' ? '来源采样' : '观测时间'
  return label + ' ' + o.observedAt
}

export interface KnowledgeMode {
  cases: Scenario[]; logWindows: number[]
  mode: 'KNOWLEDGE'; readable: boolean; embedding: boolean; chat: boolean; replay: boolean
}
export async function capabilities(): Promise<KnowledgeMode | { mode:'REPLAY'; cases: Scenario[]; logWindows?: number[] }> {
  const res = await fetch('/api/demo', { cache: 'no-store', signal: AbortSignal.timeout(5000) })
  if (res.status === 404) {
    const ordinary = await fetch('/api/capabilities', {cache:'no-store',signal:AbortSignal.timeout(5000)})
    const body = await ordinary.json()
    if (!ordinary.ok || body.code !== 'OK' || body.data?.mode !== 'KNOWLEDGE' ||
        !Array.isArray(body.data.cases) || !body.data.cases.length || !Array.isArray(body.data.logWindows) ||
        !['readable','embedding','chat','replay'].every(k => typeof body.data[k] === 'boolean'))
      throw new Error('未识别知识库服务')
    return body.data
  }
  const { data } = await res.json()
  if (!res.ok || data?.mode !== 'REPLAY' || data?.model !== 'OFFLINE_STUB' ||
      !Array.isArray(data.cases) || !data.cases.length ||
      !data.cases.every((item: Scenario) => /^R\d\d$/.test(item.caseId) && typeof item.question === 'string'))
    throw new Error('未识别演示服务')
  return data
}

export async function* frames(stream: ReadableStream<Uint8Array>) {
  const reader = stream.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let buffer = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      buffer += decoder.decode(value, { stream: !done })
      // 半个 UTF-8 字符由解码器保留，未结束的事件留到下一块。
      let boundary
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const lines = buffer.slice(0, boundary.index).split(/\r?\n/)
        buffer = buffer.slice(boundary.index + boundary[0].length)
        const data = lines.filter(l => l.startsWith('data:')).map(l => l.slice(5).replace(/^ /, ''))
        if (data.length) yield {
          name: lines.find(l => l.startsWith('event:'))?.slice(6).trim(),
          payload: JSON.parse(data.join('\n')),
        }
      }
      if (done) return
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}

export async function diagnose(input: Input, signal: AbortSignal, onStep: (s: Step) => void): Promise<Result> {
  const response = await fetch('/api/diagnoses/stream', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...input, target: 'creepoj', mode: 'REPLAY' }),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    throw new Error(error?.message || '演示服务不可用，请检查连接')
  }
  if (!response.body || !response.headers.get('content-type')?.startsWith('text/event-stream'))
    throw new Error('服务没有返回诊断事件流')
  let id = ''
  const readings: Reading[] = []
  for await (const { name, payload } of frames(response.body)) {
    signal.throwIfAborted()
    id ||= payload.requestId
    if (!id || payload.requestId !== id) throw new Error('诊断请求编号不一致')
    if (name === 'error') throw new Error(payload.message || '诊断失败')
    if (name === 'progress') onStep(payload)
    if (name === 'observation') {
      readings.push(payload)
      onStep(payload)
    }
    if (name === 'final') {
      if (payload.code !== 'OK' || payload.data?.caseId !== input.caseId ||
          !['SUPPORTED', 'INSUFFICIENT'].includes(payload.data.status))
        throw new Error('诊断报告无效')
      return { input, requestId: id, data: payload.data, readings, metrics:payload.metrics }
    }
  }
  throw new Error('连接提前结束，未收到最终报告')
}

export function duration(ms?: number | null) {
  return ms == null ? '未知' : ms + ' ms'
}

export function tokens(usage: Report['usage']) {
  return [usage.inputTokens, usage.outputTokens].map(n => n ?? '未知').join(' / ')
}

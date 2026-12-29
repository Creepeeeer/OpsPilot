export interface Scenario { caseId: string; question: string }
export interface Input extends Scenario { windowMinutes: number }
export interface Observation {
  id: string; tool: string; status: string; observedAt: string | null; summary: string
}
export interface Citation {
  id: string; sectionPath: string; revision: number; excerpt: string; sourceKey: string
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
export interface Result { requestId: string; data: Report; input: Input }

export async function capabilities(): Promise<Scenario[]> {
  const res = await fetch('/api/demo', { cache: 'no-store', signal: AbortSignal.timeout(5000) })
  const { data } = await res.json()
  if (!res.ok || data?.mode !== 'REPLAY' || data?.model !== 'OFFLINE_STUB' ||
      !Array.isArray(data.cases) || !data.cases.length ||
      !data.cases.every((item: Scenario) => /^R\d\d$/.test(item.caseId) && typeof item.question === 'string'))
    throw new Error('未识别演示服务')
  return data.cases
}

export async function diagnose(input: Input, signal: AbortSignal): Promise<Result> {
  const response = await fetch('/api/diagnoses', {
    method: 'POST', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...input, target: 'creepoj', mode: 'REPLAY' }),
  })
  const payload = await response.json()
  if (!response.ok || payload.code !== 'OK') throw new Error(payload.message || '诊断请求失败')
  return { input, requestId: payload.requestId, data: payload.data }
}

export function duration(ms?: number | null) {
  return ms == null ? '未知' : ms + ' ms'
}

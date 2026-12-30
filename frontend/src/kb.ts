export interface DocumentRow {
  id:string; title:string; sourceKey:string; revision:number; chunkCount:number; updatedAt:string
}
export const hints:Record<number,string> = {
  400:'检查逻辑名、标题和 UTF-8 编码。', 404:'文档不存在，请刷新列表。',
  409:'版本已变化，请刷新后重新确认。', 413:'文件不能超过 1 MiB。',
  415:'请选择 .md 或 .txt 文件。', 503:'服务暂不可用，请检查数据库或模型配置。',
}
export class ApiError extends Error {
  constructor(public status:number, code?:string) {
    super(code === 'INVALID_EVIDENCE' ? '回答引用无效，已拒绝展示。' :
          code === 'MODEL_MISMATCH' ? '模型与知识库不匹配，请核对配置。' :
          hints[status] ?? '服务响应异常，请稍后重试。')
  }
}
export async function api<T>(path:string, init?:RequestInit): Promise<T> {
  const res = await fetch('/api/'+path, {cache:'no-store', ...init})
  const body = await res.json().catch(()=>null)
  if (!res.ok || body?.code !== 'OK' || body.data == null) throw new ApiError(res.status,body?.code)
  return body.data
}
export function message(e:unknown) {
  return e instanceof ApiError ? e.message : '无法连接知识库，请检查服务后重试。'
}
export function checkFile(file:File) {
  if (!/\.(md|txt)$/i.test(file.name)) return hints[415]
  if (file.size > 1048576) return hints[413]
  return file.size ? '' : '文件不能为空。'
}

export interface Hit extends Pick<DocumentRow,'id'|'sourceKey'|'title'|'revision'> {
  documentId:string; chunkId:string; excerpt:string; sectionPath:string
  vectorRank:number|null; keywordRank:number|null
}
export function identity(h: Pick<Hit,'documentId'|'revision'|'chunkId'>) {
  return [h.documentId,h.revision,h.chunkId].join('/')
}
export function mixedVersions(hits: Pick<Hit,'documentId'|'revision'>[]) {
  const seen = new Map<string, number>()
  return hits.some(h => {
    if (seen.has(h.documentId)) return seen.get(h.documentId) !== h.revision
    seen.set(h.documentId,h.revision)
    return false
  })
}

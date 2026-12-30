import { expect, test } from 'vitest'
import { ApiError, checkFile, identity, mixedVersions } from './kb'

test('同一文档不同版本不能按请求内 D 编号对齐',()=>{
  const a = { documentId:'7', revision:1, chunkId:'18' }
  const b = {...a,revision:2}
  expect(identity(a)).not.toBe(identity(b))
  expect(mixedVersions([a,b])).toBe(true)
  expect(mixedVersions([a,{...b,documentId:'8'}])).toBe(false)
})

test('文件上限和错误提示',()=>{
  expect(checkFile({name:'x.md',size:1048576} as File)).toBe('')
  expect(checkFile({name:'x.txt',size:1048577} as File)).toContain('1 MiB')
  expect(checkFile({name:'x.zip',size:3} as File)).toContain('.md')
  for (const status of [400,404,409,413,415,503]) expect(new ApiError(status).message).not.toContain('响应异常')
})

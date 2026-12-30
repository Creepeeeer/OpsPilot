import { expect, test } from 'vitest'
import { ApiError, checkFile } from './kb'

test('文件上限和错误提示',()=>{
  expect(checkFile({name:'x.md',size:1048576} as File)).toBe('')
  expect(checkFile({name:'x.txt',size:1048577} as File)).toContain('1 MiB')
  expect(checkFile({name:'x.zip',size:3} as File)).toContain('.md')
  for (const status of [400,404,409,413,415,503]) expect(new ApiError(status).message).not.toContain('响应异常')
})

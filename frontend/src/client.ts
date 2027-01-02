import { api } from './api'
import { apiRoot } from './apiPaths'
import type { paths } from './api-schema'

type Endpoint = keyof paths
type Verb = 'get' | 'post' | 'patch' | 'put' | 'delete'
type Json<T> = T extends { content: { 'application/json': infer Data } } ? Data : never
type Result<T> = T extends { responses: { 200: infer Success } } ? Json<Success> : never
type Options<T> = (T extends { parameters: infer Params } ? Params : never)
  & (T extends { requestBody: infer Body } ? { body: Json<Body> }
    : T extends { requestBody?: infer Body } ? { body?: Json<Body> } : { body?: never })
  & { signal?: AbortSignal; timeout?: number }

// Infer method, required path/query parameters, input and result from OpenAPI.
export function request<P extends Endpoint, M extends Verb & keyof paths[P]>(
  method: M,
  endpoint: P & (paths[P][M] extends undefined ? never : unknown),
  ...args: {} extends Options<paths[P][M]> ? [Options<paths[P][M]>?] : [Options<paths[P][M]>]
): Promise<Result<paths[P][M]>>
export function request(method: Verb, endpoint: string, options: {
  path?: Record<string, unknown>
  query?: Record<string, unknown>
  body?: unknown
  signal?: AbortSignal
  timeout?: number
} = {}): Promise<unknown> {
  const path = endpoint.slice(apiRoot.length).replace(/\{(\w+)\}/g, (_, key) => {
    const value = options.path?.[key]
    if (value == null) throw new Error('缺少路径参数 ' + key)
    return encodeURIComponent(String(value))
  })
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value != null) query.set(key, String(value))
  }
  return api(path + (query.size ? '?' + query : ''), {
    method: method.toUpperCase(), body: options.body, signal: options.signal, timeout: options.timeout,
  })
}

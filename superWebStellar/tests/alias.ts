/**
 * `@/…` import alias for the `node --test` suites.
 *
 * `tsc` resolves the `paths` mapping from `tsconfig.json` at compile time but
 * does not rewrite the emitted specifier, so the compiled `.test-dist/src`
 * modules still `require("@/store")`. Node has no idea what `@/` means, so this
 * hook maps it to `src/` before any application module is loaded:
 *
 *   import './alias'
 *   import UserServices from '../src/services/UserServices'
 *
 * Webpack (serve/build) has its own alias and is unaffected.
 */
/* eslint-disable @typescript-eslint/no-var-requires, @typescript-eslint/no-explicit-any */
const path = require('path') as typeof import('path')
const Module = require('module') as any

const srcRoot = path.join(__dirname, '..', 'src')
const previousResolve = Module._resolveFilename

Module._resolveFilename = function (request: string, ...rest: any[]) {
  if (typeof request === 'string' && request.startsWith('@/')) {
    return previousResolve.call(this, path.join(srcRoot, request.slice(2)), ...rest)
  }
  return previousResolve.call(this, request, ...rest)
}

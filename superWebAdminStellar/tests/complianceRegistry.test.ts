/**
 * Compliance registry rendering tests.
 *
 * `get_compliance_registry()` returns `Option<Address>`. `None` is not "no
 * restrictions": the token denies every transfer, `transfer_from` and mint
 * while no registry is configured, so the console must say "movement disabled"
 * and never imply the token is unrestricted. A failed read is a third state and
 * must not be collapsed into either verdict.
 *
 * The component is rendered with Vue's SSR renderer from its real `<template>`
 * block, the same way the investor-data views are tested, so no browser is
 * needed.
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, it } from 'node:test'

import { compile } from '@vue/compiler-dom'
import { parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'

const APP_ROOT = path.resolve(__dirname, '..', '..')
const STATUS_COMPONENT = 'src/components/ComplianceRegistryStatus.vue'
const GOVERNANCE_COMPONENT = 'src/components/LunarxyAdminGovernance.vue'
const ADMIN_SERVICE = 'src/services/stellar/LunarxyAdminService.ts'

function readSource(relativePath: string): string {
  return readFileSync(path.join(APP_ROOT, relativePath), 'utf8')
}

function renderComponent(relativePath: string, data: Record<string, unknown>): Promise<string> {
  const { descriptor, errors } = parse(readSource(relativePath), { filename: relativePath })
  assert.deepEqual(errors, [], `${relativePath} has SFC parse errors`)
  assert.ok(descriptor.template, `${relativePath} has no template block`)

  const { code } = compile(descriptor.template.content, { mode: 'function' })
  const render = new Function('Vue', code)(Vue)
  const app = Vue.createSSRApp({ render, data: () => data })
  return renderToString(app)
}

const REGISTRY = 'CAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAD2KM'

/** Phrasings that would turn "no registry" into "unrestricted". */
const IMPLIES_UNRESTRICTED =
  /(no restrictions?|unrestricted|without restrictions?|not restricted|sin restricciones|sin restricci[oó]n)/i

describe('compliance registry status', () => {
  it('shows a missing registry as movement disabled, never as unrestricted', async () => {
    const html = await renderComponent(STATUS_COMPONENT, { registry: { status: 'none' } })

    assert.match(html, /MOVEMENT DISABLED/)
    assert.match(html, /get_compliance_registry\(\)/)
    assert.match(html, /denies every/)
    assert.match(html, /transfer_from/)
    assert.match(html, /mint/)
    assert.doesNotMatch(html, IMPLIES_UNRESTRICTED)
    assert.doesNotMatch(html, /ENFORCED/)
  })

  it('shows a configured registry with its address', async () => {
    const html = await renderComponent(STATUS_COMPONENT, {
      registry: { status: 'configured', address: REGISTRY },
    })

    assert.match(html, /ENFORCED/)
    assert.ok(html.includes(REGISTRY), 'the registry address is displayed')
    assert.doesNotMatch(html, /MOVEMENT DISABLED/)
    assert.doesNotMatch(html, IMPLIES_UNRESTRICTED)
  })

  it('reports an unreadable registry as unknown instead of guessing either way', async () => {
    const html = await renderComponent(STATUS_COMPONENT, { registry: { status: 'unavailable' } })

    assert.match(html, /STATUS UNKNOWN/)
    assert.doesNotMatch(html, /MOVEMENT DISABLED/)
    assert.doesNotMatch(html, /ENFORCED/)
    assert.doesNotMatch(html, IMPLIES_UNRESTRICTED)
  })

  it('never describes a missing registry as unrestricted in the source', () => {
    for (const file of [STATUS_COMPONENT, GOVERNANCE_COMPONENT]) {
      assert.doesNotMatch(readSource(file), IMPLIES_UNRESTRICTED, `${file} implies unrestricted movement`)
    }
  })

  it('renders the registry state inside the governance console', () => {
    const source = readSource(GOVERNANCE_COMPONENT)

    // The console must show the tri-state read, not a boolean "has registry".
    assert.match(source, /<ComplianceRegistryStatus\s+:registry="contractState\.complianceRegistry"/)
    // And it must offer the propose/approve/execute/cancel calls of the new ABI.
    assert.match(source, /complianceProposal/)
    assert.match(source, /reviews\.compliance_registry/)
  })

  it('executes a registry change through the digest-checked execution path', () => {
    const component = readSource(GOVERNANCE_COMPONENT)
    const service = readSource(ADMIN_SERVICE)

    // The execute button exists and is gated by the shared readiness check.
    assert.match(component, /@click="handleExecuteComplianceRegistry"/)
    assert.match(component, /canExecute\(reviews\.compliance_registry/)
    // Execution goes through the same re-read + digest guard as an approval,
    // instead of signing from the displayed state.
    assert.match(component, /signProposalExecution\('compliance_registry'/)
    assert.match(component, /lunarxyAdminService\.executeComplianceRegistry/)
    // The service calls the new contract entry point with caller + digest.
    assert.match(service, /execute_compliance_registry/)
    assert.match(service, /executeComplianceRegistry/)
  })

  it('no longer describes registry changes as immediate at threshold', () => {
    const component = readSource(GOVERNANCE_COMPONENT)

    assert.doesNotMatch(component, /no separate execute step/i)
    assert.doesNotMatch(component, /applied on-chain as soon as/i)
    assert.doesNotMatch(component, /Immediate on approval/i)
    assert.match(component, /execute the change inside/i)
  })
})

/**
 * Explorer links for deployed contracts.
 *
 * The address is validated before it reaches the URL, and the explorer host is
 * chosen by network: a testnet contract must not be linked on a mainnet
 * explorer. Unknown networks and malformed addresses must produce `null` so the
 * view hides the link instead of emitting a broken href.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  contractExplorerUrl,
  isValidContractAddress,
} from '../src/services/stellar/contractExplorer'

const TESTNET = 'Test SDF Network ; September 2015'
const MAINNET = 'Public Global Stellar Network ; September 2015'
// Shape-valid sample (56 chars, C + base32). Not a real deployed contract.
const CONTRACT = `C${'A'.repeat(55)}`

describe('isValidContractAddress', () => {
  it('accepts a StrKey-shaped contract address', () => {
    assert.equal(isValidContractAddress(CONTRACT), true)
    assert.equal(isValidContractAddress('  CDFCJLKJR3COU3AP4MY6HOBDEMWSO7CU2MYCK6HBWJUS3HKDDK65AA33  '), true)
  })

  it('refuses account addresses, wrong lengths and non-base32 characters', () => {
    for (const value of [
      `G${'A'.repeat(55)}`,
      `C${'A'.repeat(54)}`,
      `C${'A'.repeat(56)}`,
      `C${'1'.repeat(55)}`,
      `C${'a'.repeat(55)}`,
      'CDFCJLKJR3COU3AP4MY6HOBDEMWSO7CU2MYCK6HBWJUS3HKDDK65AA3/..',
      '',
      '   ',
      null,
      undefined,
      42,
    ]) {
      assert.equal(isValidContractAddress(value), false, `accepted ${String(value)}`)
    }
  })
})

describe('contractExplorerUrl', () => {
  it('links testnet contracts on the testnet explorer', () => {
    assert.equal(
      contractExplorerUrl('CDFCJLKJR3COU3AP4MY6HOBDEMWSO7CU2MYCK6HBWJUS3HKDDK65AA33', TESTNET),
      'https://stellarchain-explorer-testnet.stellarchain.workers.dev/contracts/CDFCJLKJR3COU3AP4MY6HOBDEMWSO7CU2MYCK6HBWJUS3HKDDK65AA33',
    )
  })

  it('links mainnet contracts on the mainnet explorer', () => {
    assert.equal(
      contractExplorerUrl(CONTRACT, MAINNET),
      `https://stellar.expert/explorer/public/contract/${CONTRACT}`,
    )
  })

  it('trims surrounding whitespace before building the URL', () => {
    assert.equal(contractExplorerUrl(`  ${CONTRACT}  `, TESTNET)?.endsWith(`/${CONTRACT}`), true)
  })

  it('returns null for networks without a known explorer', () => {
    for (const passphrase of [
      '',
      'Test SDF Future Network ; October 2022',
      'Some Private Network ; 2026',
    ]) {
      assert.equal(contractExplorerUrl(CONTRACT, passphrase), null, `linked ${passphrase}`)
    }
  })

  it('returns null when the address is missing or invalid', () => {
    for (const address of ['', '   ', null, undefined, 'not-a-contract', `G${'A'.repeat(55)}`]) {
      assert.equal(contractExplorerUrl(address, TESTNET), null, `linked ${String(address)}`)
    }
  })
})

/**
 * SNC-07 — the wallet network is verified before anything is signed.
 *
 * The guard is pure: `assertWalletNetwork` takes the reader as an argument, so
 * these tests exercise the real decision logic without Freighter or a browser.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  assertWalletNetwork,
  describeNetwork,
  WalletNetworkError,
  type WalletNetworkProbe,
} from '../src/services/stellar/walletNetwork'

const TESTNET = 'Test SDF Network ; September 2015'
const MAINNET = 'Public Global Stellar Network ; September 2015'

function reader(probe: Partial<WalletNetworkProbe>) {
  return async (): Promise<WalletNetworkProbe> => ({
    network: '',
    networkPassphrase: '',
    ...probe,
  })
}

async function rejectWith(promise: Promise<unknown>, code: string) {
  await assert.rejects(promise, (error: unknown) => {
    assert.ok(error instanceof WalletNetworkError, 'expected a WalletNetworkError')
    assert.equal(error.code, code)
    return true
  })
}

describe('wallet network guard', () => {
  it('accepts a wallet on the expected network', async () => {
    const probe = await assertWalletNetwork(TESTNET, reader({ network: 'TESTNET', networkPassphrase: TESTNET }))
    assert.equal(probe.networkPassphrase, TESTNET)
  })

  it('refuses a wallet on another network and names both', async () => {
    await assert.rejects(
      assertWalletNetwork(TESTNET, reader({ network: 'PUBLIC', networkPassphrase: MAINNET })),
      (error: unknown) => {
        assert.ok(error instanceof WalletNetworkError)
        assert.equal(error.code, 'network-mismatch')
        assert.match(error.message, /Stellar mainnet/)
        assert.match(error.message, /Stellar testnet/)
        assert.match(error.message, /Nothing was signed/)
        return true
      },
    )
  })

  it('treats an unreadable network as a refusal, not as a pass', async () => {
    await rejectWith(
      assertWalletNetwork(TESTNET, reader({ error: { message: 'extension locked' } })),
      'network-unknown',
    )
    await rejectWith(assertWalletNetwork(TESTNET, reader({})), 'network-unknown')
    await rejectWith(
      assertWalletNetwork(TESTNET, async () => {
        throw new Error('no freighter')
      }),
      'network-unknown',
    )
  })

  it('does not leak the passphrase of a network it cannot read', async () => {
    await assert.rejects(
      assertWalletNetwork(TESTNET, reader({ error: { message: 'locked' } })),
      (error: unknown) => {
        assert.ok(error instanceof WalletNetworkError)
        assert.doesNotMatch(error.message, /Test SDF/)
        return true
      },
    )
  })

  it('names the networks Stellar ships and falls back to the raw passphrase', () => {
    assert.equal(describeNetwork(TESTNET), 'Stellar testnet (Test SDF Network ; September 2015)')
    assert.equal(describeNetwork('Custom ; 2030'), 'Custom ; 2030')
    assert.equal(describeNetwork(''), 'unknown network')
  })
})

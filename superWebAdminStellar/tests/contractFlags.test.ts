/**
 * The pause flag is read through `is_paused()`, not off the ledger.
 *
 * Regression: the console used to read the `Paused` ledger entry with a guessed
 * `scvSymbol('Paused')` key. `DataKey::Paused` is a `#[contracttype]` enum
 * variant, so that key never matched and the read silently answered "not
 * paused" — the panel showed ACTIVE while transfers were halted. These tests pin
 * both directions of the ABI read and the getter it goes through.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { nativeToScVal, xdr } from '@stellar/stellar-sdk'

import { PAUSED_VIEW, readPausedFlag } from '../src/services/stellar/contractFlags'

/** Reader that records what was asked and answers with a fixed ScVal. */
function reader(answer: xdr.ScVal | null) {
  const calls: string[] = []
  const read = async (functionName: string): Promise<xdr.ScVal | null> => {
    calls.push(functionName)
    return answer
  }
  return { calls, read }
}

describe('pause flag', () => {
  it('reports paused when is_paused() returns true', async () => {
    const { calls, read } = reader(nativeToScVal(true))

    assert.equal(await readPausedFlag(read), true)
    assert.deepEqual(calls, [PAUSED_VIEW])
  })

  it('reports not paused when is_paused() returns false', async () => {
    const { calls, read } = reader(nativeToScVal(false))

    assert.equal(await readPausedFlag(read), false)
    assert.deepEqual(calls, [PAUSED_VIEW])
  })

  it('asks the ABI getter, not a guessed storage key', async () => {
    const { calls, read } = reader(nativeToScVal(true))
    await readPausedFlag(read)

    assert.equal(PAUSED_VIEW, 'is_paused')
    assert.deepEqual(calls, ['is_paused'])
  })

  it('reports not paused when the view cannot be read', async () => {
    const { read } = reader(null)
    assert.equal(await readPausedFlag(read), false)

    const failing = async (): Promise<xdr.ScVal | null> => {
      throw new Error('simulation error')
    }
    assert.equal(await readPausedFlag(failing), false)
  })

  it('does not treat a non-boolean return value as paused', async () => {
    const { read } = reader(nativeToScVal(1, { type: 'u32' }))
    assert.equal(await readPausedFlag(read), false)
  })
})

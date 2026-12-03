/**
 * A submitted transaction is not a purchase.
 *
 * `completePurchase` must wait for on-chain SUCCESS, then ask the backend to
 * confirm, then poll until the receipt is credited. These tests pin that order
 * and the failure paths (no confirmation when the chain failed, a failed
 * receipt, and a visible timeout).
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  PurchaseFailedError,
  PurchaseTimeoutError,
  completePurchase,
  type PurchaseOrderState,
} from '../src/services/purchaseConfirmation'

function harness(options: {
  wait?: () => Promise<void>
  orders?: PurchaseOrderState[]
  timeoutMs?: number
  intervalMs?: number
}) {
  const calls: string[] = []
  let pollIndex = 0
  let clock = 0
  const orders = options.orders || []

  return {
    calls,
    deps: {
      waitForSuccess: async () => {
        calls.push('wait')
        if (options.wait) {
          await options.wait()
        }
      },
      confirm: async (orderId: string, txHash: string) => {
        calls.push(`confirm:${orderId}:${txHash}`)
        return { order_id: orderId, status: 'submitted', receipt_status: 'processing', tx_hash: txHash }
      },
      fetchOrder: async (orderId: string) => {
        calls.push(`fetch:${orderId}`)
        const order = orders[Math.min(pollIndex, orders.length - 1)]
        pollIndex += 1
        return order
      },
      sleep: async (milliseconds: number) => {
        calls.push('sleep')
        clock += milliseconds
      },
      now: () => clock,
      timeoutMs: options.timeoutMs === undefined ? 10_000 : options.timeoutMs,
      intervalMs: options.intervalMs === undefined ? 1_000 : options.intervalMs,
    },
  }
}

describe('purchase confirmation', () => {
  it('never confirms when the transaction did not reach SUCCESS', async () => {
    const test = harness({
      wait: async () => {
        throw new Error('Transaction failed (user_mint_with_token): status=FAILED')
      },
    })

    await assert.rejects(completePurchase('42', 'ab'.repeat(32), test.deps), /Transaction failed/)

    assert.deepEqual(test.calls, ['wait'])
    assert.equal(test.calls.some((call) => call.startsWith('confirm:')), false)
    assert.equal(test.calls.some((call) => call.startsWith('fetch:')), false)
  })

  it('confirms after SUCCESS and polls until the receipt is credited', async () => {
    const test = harness({
      orders: [
        { order_id: 42, status: 'submitted', receipt_status: 'processing', credited: false },
        { order_id: 42, status: 'confirmed', receipt_status: 'paid', credited: true },
      ],
    })

    const order = await completePurchase('42', 'ab'.repeat(32), test.deps)

    assert.equal(order.credited, true)
    assert.deepEqual(test.calls, [
      'wait',
      `confirm:42:${'ab'.repeat(32)}`,
      'fetch:42',
      'sleep',
      'fetch:42',
    ])
  })

  it('keeps polling while the receipt exists but is not credited', async () => {
    const test = harness({
      orders: [
        { order_id: 42, status: 'confirmed', receipt_status: 'processing', credited: false },
        { order_id: 42, status: 'confirmed', receipt_status: 'paid', credited: true },
      ],
    })

    await completePurchase('42', 'ab'.repeat(32), test.deps)
    assert.deepEqual(test.calls.slice(2), ['fetch:42', 'sleep', 'fetch:42'])
  })

  it('fails visibly when the backend reports a failed receipt', async () => {
    const test = harness({
      orders: [{ order_id: 42, status: 'submitted', receipt_status: 'failed', credited: false }],
    })

    await assert.rejects(completePurchase('42', 'ab'.repeat(32), test.deps), (error: unknown) => {
      assert.ok(error instanceof PurchaseFailedError)
      assert.equal(error.receiptStatus, 'receipt')
      return true
    })
    assert.equal(test.calls.some((call) => call.startsWith('confirm:')), true)
  })

  it('times out instead of reporting a pending order as confirmed', async () => {
    const test = harness({
      orders: [{ order_id: 42, status: 'submitted', receipt_status: 'processing', credited: false }],
      timeoutMs: 3_000,
      intervalMs: 1_000,
    })

    await assert.rejects(completePurchase('42', 'ab'.repeat(32), test.deps), (error: unknown) => {
      assert.ok(error instanceof PurchaseTimeoutError)
      assert.equal(error.orderId, '42')
      return true
    })
    assert.equal(test.calls.filter((call) => call === 'fetch:42').length, 4)
  })
})

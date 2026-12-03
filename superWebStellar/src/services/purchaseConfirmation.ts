/**
 * Confirmation and polling for a crypto order.
 *
 * Submitting a transaction is not a purchase. The backend is the only party that
 * can parse the invocation, compare it field by field with the stored order and
 * credit the position, so the client:
 *
 *   1. waits for the mint transaction to reach on-chain `SUCCESS`;
 *   2. posts the hash to `POST /buy_tokens/{order_id}/confirm`;
 *   3. polls `GET /buy_tokens/{order_id}` until `credited` is true.
 *
 * This module is dependency-free (no axios, no SDK) so each step can be tested
 * with fakes, including the guarantee that `confirm` is never called when the
 * transaction did not succeed.
 */

export type OrderStatus = 'created' | 'submitted' | 'confirmed' | 'failed' | string

export interface PurchaseOrderState {
  order_id: number | string
  status: OrderStatus
  receipt_status?: string | null
  credited?: boolean
  tx_hash?: string | null
}

export interface ConfirmAcknowledgement {
  order_id: number | string
  status: OrderStatus
  receipt_status?: string | null
  tx_hash: string
}

export interface PurchaseConfirmationDeps {
  /** Resolve only when the transaction reached on-chain `SUCCESS`. */
  waitForSuccess: (txHash: string) => Promise<void>
  /** `POST /buy_tokens/{order_id}/confirm`. */
  confirm: (orderId: string, txHash: string) => Promise<ConfirmAcknowledgement>
  /** `GET /buy_tokens/{order_id}`. */
  fetchOrder: (orderId: string) => Promise<PurchaseOrderState>
  sleep?: (milliseconds: number) => Promise<void>
  now?: () => number
  /** Total time allowed from the confirm call to a credited receipt. */
  timeoutMs?: number
  /** Delay between polls. */
  intervalMs?: number
}

export const DEFAULT_CONFIRMATION_TIMEOUT_MS = 120_000
export const DEFAULT_CONFIRMATION_INTERVAL_MS = 3_000

export class PurchaseTimeoutError extends Error {
  readonly orderId: string

  constructor(orderId: string, timeoutMs: number) {
    super(
      `The order is still pending after ${Math.round(timeoutMs / 1000)}s. ` +
        'The transaction was submitted; check the order status again before buying again.',
    )
    this.name = 'PurchaseTimeoutError'
    this.orderId = orderId
  }
}

export class PurchaseFailedError extends Error {
  readonly orderId: string
  readonly receiptStatus: string

  constructor(orderId: string, receiptStatus: string) {
    super(
      receiptStatus === 'receipt'
        ? 'The backend rejected the transaction receipt; nothing was credited.'
        : 'The order failed on chain; nothing was credited.',
    )
    this.name = 'PurchaseFailedError'
    this.orderId = orderId
    this.receiptStatus = receiptStatus
  }
}

function defaultSleep(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds))
}

/**
 * Wait for on-chain success, ask the backend to confirm, then poll until the
 * receipt is credited. Returns the credited order; throws on failure or timeout.
 */
export async function completePurchase(
  orderId: string | number,
  txHash: string,
  deps: PurchaseConfirmationDeps,
): Promise<PurchaseOrderState> {
  const id = String(orderId)
  const timeoutMs = deps.timeoutMs === undefined ? DEFAULT_CONFIRMATION_TIMEOUT_MS : deps.timeoutMs
  const intervalMs = deps.intervalMs === undefined ? DEFAULT_CONFIRMATION_INTERVAL_MS : deps.intervalMs
  const sleep = deps.sleep || defaultSleep
  const now = deps.now || Date.now

  // Nothing may be sent to the backend before the chain says SUCCESS: a failed
  // or unknown transaction would otherwise be reported as pending forever.
  await deps.waitForSuccess(txHash)

  await deps.confirm(id, txHash)

  const deadline = now() + timeoutMs
  for (;;) {
    const order = await deps.fetchOrder(id)

    if (order.credited === true) {
      return order
    }
    if (order.status === 'failed') {
      throw new PurchaseFailedError(id, 'order')
    }
    if (order.receipt_status === 'failed') {
      throw new PurchaseFailedError(id, 'receipt')
    }
    if (now() >= deadline) {
      throw new PurchaseTimeoutError(id, timeoutMs)
    }

    await sleep(intervalMs)
  }
}

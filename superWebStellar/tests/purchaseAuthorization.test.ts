/**
 * Binding of a signed mint authorization to the order and the purchase form.
 *
 * The contract entry point has nine positional arguments; getting the order
 * wrong shifts them all and the on-chain signature cannot verify. These tests
 * pin the order against the Rust contract and prove a substituted order is
 * refused before Freighter is asked to sign.
 */
import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  MintAuthorizationError,
  USER_MINT_WITH_TOKEN_ARGUMENTS,
  assertSignatureMatchesOrder,
  buildUserMintArguments,
  networkNameFromPassphrase,
  type LocalPurchaseOrder,
  type PurchaseExpectation,
} from '../src/services/stellar/purchaseAuthorization'
import type { StellarSignatureResponse } from '../src/services/stellar/StellarTypes'

const CALLER = 'G' + 'A'.repeat(55)
const TREASURY = 'G' + 'B'.repeat(55)
const CONTRACT = 'C' + 'A'.repeat(55)
const PAYMENT_TOKEN = 'C' + 'B'.repeat(55)

function signature(overrides: Partial<StellarSignatureResponse> = {}): StellarSignatureResponse {
  return {
    order_id: 42,
    quote_id: 'ab'.repeat(16),
    amount: 10,
    payment_amount: 1000,
    total_payment: 1000,
    nonce: 5,
    expires_at: 2_000_000_000,
    uid: 7,
    signature: 'cd'.repeat(64),
    signer_public_key: 'ef'.repeat(32),
    payment_token: PAYMENT_TOKEN,
    treasury: TREASURY,
    contract: CONTRACT,
    caller: CALLER,
    network: 'testnet',
    network_id: '12'.repeat(32),
    function: 'user_mint_with_token',
    ...overrides,
  }
}

function order(overrides: Partial<LocalPurchaseOrder> = {}): LocalPurchaseOrder {
  return {
    order_id: 42,
    amount: 10,
    total_payment: 1000,
    payment_token: 'native',
    treasury: TREASURY,
    network: 'testnet',
    wallet: CALLER,
    ...overrides,
  }
}

function expectation(overrides: Partial<PurchaseExpectation> = {}): PurchaseExpectation {
  return {
    contract: CONTRACT,
    wallet: CALLER,
    amount: 10,
    network: 'testnet',
    nowMs: 1_000_000_000_000,
    ...overrides,
  }
}

function rejects(field: string) {
  return (error: unknown) => {
    assert.ok(error instanceof MintAuthorizationError, 'expected a MintAuthorizationError')
    assert.equal(error.field, field)
    return true
  }
}

describe('user_mint_with_token argument order', () => {
  it('matches the Rust contract exactly', () => {
    assert.deepEqual(USER_MINT_WITH_TOKEN_ARGUMENTS, [
      'caller',
      'amount',
      'payment_token',
      'treasury',
      'total_payment',
      'quote_id',
      'nonce',
      'expires_at',
      'signature',
    ])
  })

  it('builds the nine arguments in that order with the signed values', () => {
    const args = buildUserMintArguments(signature())

    assert.deepEqual(
      args.map((argument) => argument.name),
      USER_MINT_WITH_TOKEN_ARGUMENTS,
    )
    assert.deepEqual(
      args.map((argument) => argument.value),
      [
        CALLER,
        '10',
        PAYMENT_TOKEN,
        TREASURY,
        '1000',
        'ab'.repeat(16),
        '5',
        '2000000000',
        'cd'.repeat(64),
      ],
    )
  })

  it('refuses a malformed quote id or signature before any signing', () => {
    assert.throws(() => buildUserMintArguments(signature({ quote_id: 'ab' })), rejects('quote_id'))
    assert.throws(() => buildUserMintArguments(signature({ signature: 'cd' })), rejects('signature'))
    assert.throws(() => buildUserMintArguments(signature({ treasury: 'S' + 'B'.repeat(55) })), rejects('treasury'))
  })

  it('derives the expected backend network name from the build passphrase', () => {
    assert.equal(networkNameFromPassphrase('Test SDF Network ; September 2015'), 'testnet')
    assert.equal(networkNameFromPassphrase('Public Global Stellar Network ; September 2015'), 'mainnet')
    assert.equal(networkNameFromPassphrase('Custom ; 2030'), null)
  })
})

describe('signature is bound to the displayed order', () => {
  it('accepts a signature that matches the order and the form', () => {
    assert.doesNotThrow(() => assertSignatureMatchesOrder(signature(), order(), expectation()))
  })

  it('refuses a substituted contract', () => {
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order(), expectation({ contract: 'C' + 'C'.repeat(55) })),
      rejects('contract'),
    )
  })

  it('refuses a different token amount', () => {
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order(), expectation({ amount: 11 })),
      rejects('amount'),
    )
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order({ amount: 9 }), expectation()),
      rejects('amount'),
    )
  })

  it('refuses a different total payment', () => {
    assert.throws(
      () => assertSignatureMatchesOrder(signature({ total_payment: 999 }), order(), expectation()),
      rejects('total_payment'),
    )
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order({ total_payment: 999 }), expectation()),
      rejects('total_payment'),
    )
  })

  it('refuses another wallet, treasury, network or order', () => {
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order(), expectation({ wallet: 'G' + 'D'.repeat(55) })),
      rejects('caller'),
    )
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order({ treasury: 'G' + 'E'.repeat(55) }), expectation()),
      rejects('treasury'),
    )
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order(), expectation({ network: 'mainnet' })),
      rejects('network'),
    )
    assert.throws(
      () => assertSignatureMatchesOrder(signature({ order_id: 43 }), order(), expectation()),
      rejects('order_id'),
    )
  })

  it('refuses a payment token that does not match a non-native order', () => {
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order({ payment_token: 'C' + 'D'.repeat(55) }), expectation()),
      rejects('payment_token'),
    )
  })

  it('refuses an expired authorization', () => {
    assert.throws(
      () => assertSignatureMatchesOrder(signature(), order(), expectation({ nowMs: 2_000_000_000_001 })),
      rejects('expires_at'),
    )
  })

  it('does not echo the substituted value in the error', () => {
    try {
      assertSignatureMatchesOrder(signature(), order(), expectation({ contract: 'C' + 'Z'.repeat(55) }))
      assert.fail('expected a throw')
    } catch (error) {
      assert.doesNotMatch((error as Error).message, /ZZZ/)
      assert.match((error as Error).message, /contract/)
    }
  })
})

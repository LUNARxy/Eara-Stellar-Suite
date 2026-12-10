import {
  isConnected as freighterIsConnected,
  isAllowed,
  requestAccess,
  getAddress,
  getNetwork,
  signTransaction,
  signMessage,
} from '@stellar/freighter-api'
import {
  Horizon,
  TransactionBuilder,
  BASE_FEE,
  Address,
  nativeToScVal,
  xdr,
  Operation,
  rpc as StellarRpc,
} from '@stellar/stellar-sdk'
import { stellarConfig } from './StellarConfig'
import { assertWalletNetwork } from './walletNetwork'
import {
  buildUserMintArguments,
  MintAuthorizationError,
  type MintArgument,
} from './purchaseAuthorization'
import {
  classifySimulationFailure,
  decimalToMinorUnits,
  formatMinorUnits,
  InsufficientPaymentBalanceError,
  paymentBalanceIssue,
  quoteSecondsRemaining,
  StellarSimulationError,
} from './paymentDiagnostics'
import store from '@/store'
import { logger } from '@/services/logger'

import type {
  StellarWalletConnection,
  StellarPaymentResult,
  StellarSignatureResponse,
} from './StellarTypes'

// ─── Wallet message signing errors ────────────────────────────────────────────

/** The user closed or rejected the signature request in the wallet. */
export class WalletSignCancelledError extends Error {
  constructor() {
    super('Wallet signature request was cancelled')
    this.name = 'WalletSignCancelledError'
  }
}

/** The wallet that signed is not the address the challenge was issued for. */
export class WalletSignerMismatchError extends Error {
  constructor() {
    super('The signing address does not match the connected wallet')
    this.name = 'WalletSignerMismatchError'
  }
}

// ─── Internal helper ──────────────────────────────────────────────────────────

/**
 * Freighter signs messages per SEP-53 and returns the signature as base64
 * (older API versions returned the raw bytes as a Buffer). The binding endpoint
 * expects the base64 value verbatim, so no hex conversion happens here.
 */
function signatureToBase64(signed: string | Uint8Array): string {
  if (typeof signed === 'string') {
    return signed
  }
  let binary = ''
  for (let i = 0; i < signed.length; i += 1) {
    binary += String.fromCharCode(signed[i])
  }
  return btoa(binary)
}

/** Build an invokeHostFunction Operation for a Soroban contract call. */
function makeContractCall(
  contractId: string,
  functionName: string,
  args: xdr.ScVal[],
): ReturnType<typeof Operation.invokeHostFunction> {
  return Operation.invokeHostFunction({
    func: xdr.HostFunction.hostFunctionTypeInvokeContract(
      new xdr.InvokeContractArgs({
        contractAddress: new Address(contractId).toScAddress(),
        functionName,
        args,
      })
    ),
    auth: [],
  })
}

/** Turn one validated, ordered descriptor into the `ScVal` the contract expects. */
function mintArgumentToScVal(argument: MintArgument): xdr.ScVal {
  switch (argument.encoding) {
    case 'address':
      return new Address(argument.value).toScVal()
    case 'i128':
      return nativeToScVal(BigInt(argument.value), { type: 'i128' })
    case 'u64':
      return nativeToScVal(BigInt(argument.value), { type: 'u64' })
    case 'bytesN16':
    case 'bytesN64': {
      const hex = argument.value
      const bytes = new Uint8Array(hex.match(/.{1,2}/g)!.map((byte) => parseInt(byte, 16)))
      return nativeToScVal(bytes, { type: 'bytes' })
    }
    default:
      throw new Error(`Unsupported mint argument encoding: ${String(argument)}`)
  }
}

// ─── Simulation diagnostics ───────────────────────────────────────────────────

/**
 * Strings and symbols inside one diagnostic-event value.
 *
 * Only `scvString` and `scvSymbol` are read. A `fn_call` event carries the
 * call's arguments, and for `user_mint_with_token` one of those is the Ed25519
 * signature; bytes, addresses and numbers are therefore never rendered, so the
 * extracted text can be logged and shown without leaking the authorization.
 */
function scValStrings(value: xdr.ScVal, depth = 0): string[] {
  if (!value || depth > 4) {
    return []
  }
  const type = value.switch().name
  if (type === 'scvString' || type === 'scvSymbol') {
    const raw = type === 'scvString' ? value.str() : value.sym()
    return [typeof raw === 'string' ? raw : raw.toString('utf8')]
  }
  if (type === 'scvVec') {
    const items = value.vec() || []
    const out: string[] = []
    for (const item of items) {
      for (const text of scValStrings(item, depth + 1)) {
        out.push(text)
      }
    }
    return out
  }
  return []
}

/** Every readable string a failed simulation left in its diagnostic events. */
function simulationEventMessages(simResult: { events?: xdr.DiagnosticEvent[] }): string[] {
  const events = simResult.events || []
  const out: string[] = []
  for (const diagnostic of events) {
    try {
      const body = diagnostic.event().body().v0()
      for (const topic of body.topics()) {
        for (const text of scValStrings(topic)) {
          out.push(text)
        }
      }
      for (const text of scValStrings(body.data())) {
        out.push(text)
      }
    } catch (error) {
      // A malformed event is not a reason to lose the others.
      logger.debug('stellar.simulation.event.unreadable', error)
    }
  }
  return out
}

// ─── Service class ────────────────────────────────────────────────────────────

/**
 * Minimum life the signed authorization must still have when the first
 * signature is requested. Approving an already-doomed quote costs a fee and
 * leaves an allowance nobody can spend, so the flow stops before that.
 */
const MIN_QUOTE_SECONDS_TO_SIGN = 45

/** Stellar base reserve: 0.5 XLM per entry, 2 entries minimum per account. */
const BASE_RESERVE_STROOPS = 5_000_000n

class StellarService {
  private horizonServer: Horizon.Server | null = null
  private rpcServer: StellarRpc.Server | null = null
  private publicKey: string | null = null
  private network = 'testnet'

  // ─── Initialization ───────────────────────────────────────────────────────

  async initialize(): Promise<StellarService> {
    this.network = stellarConfig.name
    this.horizonServer = new Horizon.Server(stellarConfig.horizonUrl)
    this.rpcServer = new StellarRpc.Server(stellarConfig.rpcUrl)
    logger.debug('stellar.service.initialized', {
      network: stellarConfig.name,
    })
    return this
  }

  // ─── Wallet connection ────────────────────────────────────────────────────

  async checkWalletConnection(): Promise<StellarWalletConnection | null> {
    try {
      const connectedResult = await freighterIsConnected()
      if (!connectedResult.isConnected) {
        logger.debug('wallet.connect.unavailable', {reason: 'not_installed'})
        return null
      }

      const allowedResult = await isAllowed()
      if (!allowedResult.isAllowed) {
        logger.debug('wallet.connect.unavailable', {reason: 'not_allowed'})
        return null
      }

      const addressResult = await getAddress()
      if (addressResult.error || !addressResult.address) {
        logger.debug('wallet.connect.unavailable', {reason: 'no_address'})
        return null
      }

      this.publicKey = addressResult.address
      store.commit('ADDRESS_CHANGED', this.publicKey)
      logger.debug('wallet.connect.found')

      return { address: this.publicKey, network: this.network }
    } catch (error) {
      logger.debug('wallet.connect.absent', error)
      return null
    }
  }

  async connectWallet(): Promise<StellarWalletConnection> {
    try {
      store.commit('ADDRESS_CHANGED', null)

      const connectedResult = await freighterIsConnected()
      if (!connectedResult.isConnected) {
        throw new Error('Freighter wallet is not installed. Please install the Freighter browser extension.')
      }

      const accessResult = await requestAccess()
      if (accessResult.error || !accessResult.address) {
        throw new Error(accessResult.error?.message || 'User denied access to Freighter wallet')
      }

      this.publicKey = accessResult.address
      store.commit('ADDRESS_CHANGED', this.publicKey)
      logger.debug('wallet.connect.connected')

      return { address: this.publicKey, network: this.network }
    } catch (error) {
      logger.error('wallet.connect.failed', error)
      throw error
    }
  }

  disconnectWallet(): void {
    this.publicKey = null
    store.commit('ADDRESS_CHANGED', null)
    logger.debug('wallet.disconnected')
  }

  /**
   * Sign the canonical wallet-binding challenge with Freighter.
   *
   * The wallet signs the `message` returned by the challenge endpoint exactly
   * as it arrived (SEP-53). The base64 signature is returned untouched so the
   * backend can verify it against the same message; unsigned or mismatched
   * responses never reach the network.
   */
  async signWalletBindingMessage(message: string, address: string): Promise<string> {
    if (!message) {
      throw new Error('The wallet binding challenge is empty')
    }

    const result = await signMessage(message, { address })
    if (result.error) {
      // Freighter code -4 is the user declining the request.
      if (result.error.code === -4) {
        throw new WalletSignCancelledError()
      }
      throw new Error(result.error.message || 'The wallet rejected the message signature')
    }
    if (!result.signedMessage) {
      throw new WalletSignCancelledError()
    }
    if (result.signerAddress !== address) {
      throw new WalletSignerMismatchError()
    }

    return signatureToBase64(result.signedMessage)
  }

  // ─── Soroban helpers ──────────────────────────────────────────────────────

  /**
   * XLM the account can actually spend right now: balance minus the selling
   * liabilities it already committed, minus the base reserve of the account and
   * its subentries. A Stellar account cannot spend below its reserve, so the raw
   * balance would approve purchases the network then rejects.
   *
   * Returns `null` when the balance cannot be read: a Horizon hiccup must not
   * block a purchase that the contract would accept, and the simulation still
   * enforces the real balance.
   */
  async getNativeSpendableBalance(address: string): Promise<bigint | null> {
    if (!this.horizonServer) {
      return null
    }
    try {
      const account = await this.horizonServer.loadAccount(address)
      let balance: string | null = null
      let sellingLiabilities = '0'
      for (const line of account.balances) {
        if (line.asset_type === 'native') {
          balance = line.balance
          sellingLiabilities = line.selling_liabilities || '0'
          break
        }
      }
      const balanceUnits = balance === null ? null : decimalToMinorUnits(balance)
      const sellingUnits = decimalToMinorUnits(sellingLiabilities)
      if (balanceUnits === null || sellingUnits === null) {
        return null
      }
      // Base reserve of the account plus every entry it owns, adding the entries
      // it sponsors and removing the ones a third party sponsors for it — the
      // same formula the backend uses before it spends a treasury balance.
      const entries =
        2n +
        BigInt(account.subentry_count || 0) +
        BigInt(account.num_sponsoring || 0) -
        BigInt(account.num_sponsored || 0)
      const reserve = (entries > 0n ? entries : 0n) * BASE_RESERVE_STROOPS
      const spendable = balanceUnits - sellingUnits - reserve
      return spendable > 0n ? spendable : 0n
    } catch (error) {
      logger.warn('stellar.balance.unavailable', error)
      return null
    }
  }

  /**
   * Build, simulate (to attach footprint + resource fees), sign via Freighter,
   * and submit the transaction. Returns the transaction hash immediately after
   * submission, without waiting for on-chain confirmation.
   *
   * The wallet network is verified first (SNC-07): Freighter signs for the
   * network configured in the extension, so a mismatch must stop the flow before
   * any signature is requested or any payment is made.
   */
  private async buildSignAndSubmit(
    contractId: string,
    functionName: string,
    args: xdr.ScVal[],
    callerAddress: string,
  ): Promise<string> {
    if (!this.rpcServer) throw new Error('RPC server not initialized')

    await assertWalletNetwork(stellarConfig.networkPassphrase, getNetwork)

    const account = await this.rpcServer.getAccount(callerAddress)

    const tx = new TransactionBuilder(account, {
      fee: '1000000', // 0.1 XLM max fee cap — Soroban needs higher than classic
      networkPassphrase: stellarConfig.networkPassphrase,
    })
      .addOperation(makeContractCall(contractId, functionName, args))
      .setTimeout(180)
      .build()

    // Simulate to get the resource footprint
    const simResult = await this.rpcServer.simulateTransaction(tx)
    if (StellarRpc.Api.isSimulationError(simResult)) {
      // The RPC's one-line error cannot be acted on: `Error(WasmVm,
      // InvalidAction)` covers "quote expired", "invalid nonce" and a dozen
      // other `panic!`s of the same contract. Keep the entry point, the host
      // error and the readable diagnostic strings, and let the view say
      // something true about them.
      const failure = classifySimulationFailure({
        functionName,
        error: simResult.error,
        messages: simulationEventMessages(simResult),
      })
      logger.error('stellar.simulation.failed', {
        function_name: failure.functionName,
        host_error: failure.hostError,
        failure_code: failure.code,
        details: failure.messages,
      })
      throw new StellarSimulationError(failure)
    }

    // Assemble = attach the footprint + resource fees from simulation
    const preparedTx = StellarRpc.assembleTransaction(tx, simResult).build()

    // Sign via Freighter
    const signResult = await signTransaction(preparedTx.toXDR(), {
      networkPassphrase: stellarConfig.networkPassphrase,
      address: callerAddress,
    })
    if (signResult.error) {
      throw new Error(signResult.error.message || 'Transaction signing rejected by user')
    }

    // Reconstruct signed transaction and submit
    const { TransactionBuilder: TB } = await import('@stellar/stellar-sdk')
    const signedTx = TB.fromXDR(signResult.signedTxXdr, stellarConfig.networkPassphrase)

    const sendResult = await this.rpcServer.sendTransaction(signedTx)
    if (sendResult.status === 'ERROR') {
      throw new Error(`Submission failed (${functionName}): ${JSON.stringify(sendResult.errorResult)}`)
    }

    return sendResult.hash
  }

  /**
   * Poll the RPC until the transaction reaches SUCCESS or FAILED (up to ~2 min).
   * Throws if the transaction does not succeed.
   */
  private async waitForTransaction(hash: string, functionName: string): Promise<void> {
    if (!this.rpcServer) throw new Error('RPC server not initialized')

    let getResult = await this.rpcServer.getTransaction(hash)
    for (
      let i = 0;
      i < 40 && getResult.status === StellarRpc.Api.GetTransactionStatus.NOT_FOUND;
      i++
    ) {
      await new Promise(r => setTimeout(r, 3000))
      getResult = await this.rpcServer.getTransaction(hash)
    }

    if (getResult.status !== StellarRpc.Api.GetTransactionStatus.SUCCESS) {
      throw new Error(`Transaction failed (${functionName}): status=${getResult.status}`)
    }
  }

  // ─── Main mint flow ───────────────────────────────────────────────────────

  /**
   * Two-step Soroban mint flow:
   *  Step 1 — approve(caller, contract, paymentAmount, expirationLedger)
   *           on the payment token contract (so the LunarXY contract can pull funds)
   *  Step 2 — user_mint_with_token(caller, amount, payment_token, treasury,
   *            total_payment, quote_id, nonce, expires_at, signature)
   *           on the LunarXY contract
   *
   * Two preconditions run before the first signature: the signed authorization
   * must still have `MIN_QUOTE_SECONDS_TO_SIGN` left, and — for a native XLM
   * payment — the wallet must be able to spend the order's exact total. Both
   * fail the flow with a specific error instead of an opaque simulation failure
   * after a fee was already paid.
   *
   * Every parameter comes from the backend response, including both contract
   * addresses: the invest has its own LunarXY contract, and the payment token
   * is chosen per invest too. Both addresses are part of the signed message,
   * so using anything else invalidates the signature on chain.
   *
   * Returning `pending` is deliberate: submission is not a purchase. The caller
   * must wait for on-chain SUCCESS, confirm the hash with the backend and poll
   * the order before showing "confirmed".
   */
  async mintWithToken(
    sigResponse: StellarSignatureResponse,
    investId: string,
    options: { nativePayment?: boolean } = {},
  ): Promise<StellarPaymentResult> {
    if (!this.rpcServer || !this.publicKey) {
      throw new Error('Wallet not connected or Stellar service not initialized')
    }

    const callerAddress = this.publicKey
    const { contract: mainContract, payment_token: paymentTokenContract } = sigResponse

    if (!paymentTokenContract || !mainContract) {
      throw new Error('Backend signature response is missing the contract addresses')
    }

    // Builds the nine arguments in contract order and refuses a malformed
    // response before Freighter is asked to sign anything.
    const mintArgs = buildUserMintArguments(sigResponse).map(mintArgumentToScVal)

    const amount = BigInt(sigResponse.amount)
    const paymentAmount = BigInt(sigResponse.total_payment ?? sigResponse.payment_amount)

    // The signed payload itself is never logged (task 12.6): amounts and the
    // contract addresses are enough to correlate a report with a transaction.
    logger.debug('stellar.mint.prepared', {
      invest_id: investId,
      amount: amount.toString(),
      total_payment: paymentAmount.toString(),
    })

    // ── Preconditions, before any signature ──────────────────────────────────
    // The authorization is valid until `expires_at` and the whole two-signature
    // flow (approve, confirmation, mint) runs inside that window. Signing the
    // approve with seconds to spare burns a fee and leaves an allowance the
    // expired mint can never spend, so the flow is abandoned here instead.
    const remaining = quoteSecondsRemaining(sigResponse.expires_at)
    if (remaining !== null && remaining < MIN_QUOTE_SECONDS_TO_SIGN) {
      throw new MintAuthorizationError(
        'expires_at',
        `Mint authorization expires in ${remaining}s: too soon to pay`,
      )
    }

    // The exact total is part of the signed message. When the payment asset is
    // native XLM it is also the amount the wallet must be able to spend, and
    // saying so here is the difference between "your balance is low" before
    // anything is signed and an opaque simulation failure afterwards.
    if (options.nativePayment) {
      const spendable = await this.getNativeSpendableBalance(callerAddress)
      if (spendable !== null) {
        const issue = paymentBalanceIssue({ total: paymentAmount, spendable })
        if (issue) {
          logger.warn('stellar.balance.insufficient', {
            needed: issue.needed,
            available: issue.available,
          })
          throw new InsufficientPaymentBalanceError(issue.needed, issue.available)
        }
      }
    }

    const paymentAsset = stellarConfig.assetCode || 'XLM'
    const paymentLabel =
      formatMinorUnits(paymentAmount) || paymentAmount.toString()

    // ── Step 1 — approve ─────────────────────────────────────────────────────
    store.commit('BLOCKCHAIN_OP_PROGRESS', {
      op: 'stellarPayment',
      progress: true,
      title: 'views.PAGO CRYPTO',
      message: 'blockchainDialog.confirmTransaction',
      step: 1,
      tokensToTransfer: `${paymentLabel} ${paymentAsset}`,
    })

    // Get current ledger to compute expiration_ledger for the allowance
    const latestLedger = await this.rpcServer.getLatestLedger()
    const expirationLedger = latestLedger.sequence + 500  // ~42 minutes

    // approve(from: Address, spender: Address, amount: i128, expiration_ledger: u32)
    const approveArgs: xdr.ScVal[] = [
      new Address(callerAddress).toScVal(),
      new Address(mainContract).toScVal(),
      nativeToScVal(paymentAmount, { type: 'i128' }),
      nativeToScVal(expirationLedger, { type: 'u32' }),
    ]

    logger.debug('stellar.approve.submitting')
    const approveTxHash = await this.buildSignAndSubmit(paymentTokenContract, 'approve', approveArgs, callerAddress)
    logger.debug('stellar.approve.submitted', {tx_hash: approveTxHash})
    await this.waitForTransaction(approveTxHash, 'approve')
    logger.debug('stellar.approve.confirmed')

    // ── Step 2 — user_mint_with_token ────────────────────────────────────────
    store.commit('BLOCKCHAIN_OP_PROGRESS', {
      op: 'stellarPayment',
      progress: true,
      title: 'views.PAGO CRYPTO',
      message: 'blockchainDialog.confirmTransaction',
      step: 2,
      tokensToTransfer: `${sigResponse.amount} tokens`,
    })

    // user_mint_with_token(caller, amount, payment_token, treasury,
    //   total_payment, quote_id, nonce, expires_at, signature)
    logger.debug('stellar.mint.submitting')
    const mintTxHash = await this.buildSignAndSubmit(
      mainContract,
      'user_mint_with_token',
      mintArgs,
      callerAddress,
    )
    logger.debug('stellar.mint.submitted', {tx_hash: mintTxHash})

    store.commit('BLOCKCHAIN_OP_PROGRESS', {
      op: 'stellarPayment',
      progress: false,
      title: 'views.PAGO CRYPTO',
      message: 'views.Tus tokens aparecerán en la plataforma card_',
      step: 2,
    })

    return {
      transactionHash: mintTxHash,
      status: 'pending',
      amount: sigResponse.amount.toString(),
      asset: paymentTokenContract,
    }
  }

  /**
   * Resolve only when the submitted mint transaction reached on-chain SUCCESS.
   * Throws on FAILED or after the polling window, so the caller never confirms
   * a hash the chain did not accept.
   */
  async waitForMintSuccess(hash: string): Promise<void> {
    await this.waitForTransaction(hash, 'user_mint_with_token')
  }

  // ─── Utility ──────────────────────────────────────────────────────────────

  isConnected(): boolean {
    return this.publicKey !== null
  }

  getAccountAddress(): string | null {
    return this.publicKey
  }

  getCurrentNetwork(): string {
    return this.network
  }
}

// Singleton instance
export const stellarService = new StellarService()

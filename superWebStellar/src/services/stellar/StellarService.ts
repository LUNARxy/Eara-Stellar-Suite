import {
  isConnected as freighterIsConnected,
  isAllowed,
  requestAccess,
  getAddress,
  getNetwork,
  signTransaction,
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
import { buildUserMintArguments, type MintArgument } from './purchaseAuthorization'
import store from '@/store'
import { logger } from '@/services/logger'

import type {
  StellarWalletConnection,
  StellarPaymentResult,
  StellarSignatureResponse,
} from './StellarTypes'

// ─── Internal helper ──────────────────────────────────────────────────────────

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

// ─── Service class ────────────────────────────────────────────────────────────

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

  // ─── Soroban helpers ──────────────────────────────────────────────────────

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
      throw new Error(`Simulation failed (${functionName}): ${simResult.error}`)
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
    })

    // ── Step 1 — approve ─────────────────────────────────────────────────────
    store.commit('BLOCKCHAIN_OP_PROGRESS', {
      op: 'stellarPayment',
      progress: true,
      title: 'Pago Crypto',
      message: 'blockchainDialog.confirmTransaction',
      step: 1,
      tokensToTransfer: `${sigResponse.payment_amount} tokens`,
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
      title: 'Pago Crypto',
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
      title: 'Pago Crypto',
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

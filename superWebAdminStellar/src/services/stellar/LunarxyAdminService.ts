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
  Address,
  nativeToScVal,
  scValToNative,
  xdr,
  Operation,
  rpc as StellarRpc,
} from '@stellar/stellar-sdk'
import { stellarConfig } from './StellarConfig'
import { assertWalletNetwork } from './walletNetwork'
import { readPausedFlag } from './contractFlags'
import store from '../../store'
import { logger } from '../logger'
import type {
  StellarWalletConnection,
  StellarTxResult,
  LunarxyContractState,
  UpgradeProposal,
  AdminProposal,
  ThresholdProposal,
  UnpauseProposal,
  FreezeProposal,
  SeizureProposal,
  PaymentTokenProposal,
  SignerRotationProposal,
  RecoveryProposal,
  ComplianceRegistryProposal,
  ComplianceRegistryState,
} from './StellarTypes'

// ─── Internal helper ──────────────────────────────────────────────────────────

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
      }),
    ),
    auth: [],
  })
}

/**
 * Encode a proposal digest as the `BytesN<32>` argument the contract expects.
 * Rejects anything that is not 32 bytes so a malformed digest never reaches the
 * wallet for signature.
 */
function proposalHashScVal(hex: string): xdr.ScVal {
  const clean = (hex ?? '').replace(/^0x/, '')
  if (!/^[0-9a-fA-F]{64}$/.test(clean)) {
    throw new Error('Proposal hash must be a 32-byte value (64 hex characters)')
  }
  const bytes = new Uint8Array(clean.match(/.{2}/g)!.map(b => parseInt(b, 16)))
  return nativeToScVal(bytes, { type: 'bytes' })
}

/** `BytesN<32>` read from the contract as lower-case hex, or null. */
function toHexBytes32(value: unknown): string | null {
  if (!value) return null
  const bytes = value instanceof Uint8Array ? value : new Uint8Array(value as ArrayLike<number>)
  if (bytes.length !== 32) return null
  return Array.from(bytes)
    .map(b => b.toString(16).padStart(2, '0'))
    .join('')
}

/**
 * Encode an Ed25519 public key as the `BytesN<32>` argument the contract takes.
 *
 * The contract rejects the all-zero key (it is not a valid point). Refusing it
 * here as well turns that into a readable message before anything is signed,
 * instead of a simulation failure.
 */
function newSignerScVal(hex: string): xdr.ScVal {
  const clean = (hex ?? '').replace(/^0x/, '').toLowerCase()
  if (!/^[0-9a-f]{64}$/.test(clean)) {
    throw new Error('Signer key must be a 32-byte (64 hex characters) Ed25519 public key')
  }
  if (/^0+$/.test(clean)) {
    throw new Error('The all-zero key is not a valid Ed25519 public key')
  }
  const bytes = new Uint8Array(clean.match(/.{2}/g)!.map(b => parseInt(b, 16)))
  return nativeToScVal(bytes, { type: 'bytes' })
}

/** Display units → the raw i128 the contract stores (token has 0 decimals). */
function displayToRaw(displayAmount: number): bigint {
  return BigInt(Math.round(displayAmount * Math.pow(10, stellarConfig.tokenDecimals)))
}

/**
 * A proposal may carry `execute_after` / `expires_at`. The current contract
 * version does not, so these stay null and the console says the window is not
 * configured instead of making one up.
 */
function toUnixSeconds(value: unknown): number | null {
  if (value === undefined || value === null) return null
  const seconds = Number(value)
  return Number.isFinite(seconds) ? seconds : null
}

/** A `u32` count (threshold snapshot, committee epoch) or undefined when absent. */
function toCount(value: unknown): number | undefined {
  if (value === undefined || value === null) return undefined
  const count = Number(value)
  return Number.isFinite(count) ? count : undefined
}

/**
 * Fields every proposal struct shares: the execution window the contract
 * enforces and the committee snapshot it revalidates at approval and execution.
 */
function proposalTiming(native: Record<string, any>, digest: string | null) {
  return {
    digest,
    executeAfter: toUnixSeconds(native.execute_after),
    expiresAt: toUnixSeconds(native.expires_at),
    thresholdSnapshot: toCount(native.threshold_snapshot),
    committeeEpoch: toCount(native.committee_epoch),
  }
}

// ─── Service ──────────────────────────────────────────────────────────────────

class LunarxyAdminService {
  private horizonServer: Horizon.Server | null = null
  private rpcServer: StellarRpc.Server | null = null
  private publicKey: string | null = null
  private contractId: string | null = null

  // ─── Contract scope ─────────────────────────────────────────────────────────

  /**
   * Point this service at the LunarXY contract of a specific invest.
   * Every call and read after this targets that contract only.
   */
  setContractId(contractId: string): void {
    this.contractId = contractId
  }

  getContractId(): string | null {
    return this.contractId
  }

  private requireContractId(): string {
    if (!this.contractId) {
      throw new Error('No LunarXY contract selected — open governance from an invest')
    }
    return this.contractId
  }

  // ─── Initialization ─────────────────────────────────────────────────────────

  initialize(): void {
    this.horizonServer = new Horizon.Server(stellarConfig.horizonUrl)
    this.rpcServer = new StellarRpc.Server(stellarConfig.rpcUrl)
  }

  // ─── Wallet ─────────────────────────────────────────────────────────────────

  async checkWalletConnection(): Promise<StellarWalletConnection | null> {
    try {
      const connectedResult = await freighterIsConnected()
      if (!connectedResult.isConnected) return null

      const allowedResult = await isAllowed()
      if (!allowedResult.isAllowed) return null

      const addressResult = await getAddress()
      if (addressResult.error || !addressResult.address) return null

      this.publicKey = addressResult.address
      store.commit('ADDRESS_CHANGED', this.publicKey)
      return { address: this.publicKey, network: stellarConfig.networkPassphrase }
    } catch {
      return null
    }
  }

  async connectWallet(): Promise<StellarWalletConnection> {
    const connectedResult = await freighterIsConnected()
    if (!connectedResult.isConnected) {
      throw new Error('Freighter wallet is not installed. Please install the Freighter browser extension.')
    }

    const accessResult = await requestAccess()
    if (accessResult.error || !accessResult.address) {
      throw new Error(accessResult.error?.message ?? 'User denied access to Freighter wallet')
    }

    this.publicKey = accessResult.address
    store.commit('ADDRESS_CHANGED', this.publicKey)
    return { address: this.publicKey, network: stellarConfig.networkPassphrase }
  }

  disconnectWallet(): void {
    this.publicKey = null
    store.commit('ADDRESS_CHANGED', null)
  }

  isWalletConnected(): boolean {
    return this.publicKey !== null
  }

  getWalletAddress(): string | null {
    return this.publicKey
  }

  // ─── Core Soroban helper ─────────────────────────────────────────────────────

  /**
   * Build → simulate → assemble → sign via Freighter → submit → wait for SUCCESS.
   *
   * The wallet network is verified first (SNC-07): Freighter signs for the
   * network configured in the extension, not for the one in the envelope, so a
   * mismatch must stop the flow before anything is signed or paid for.
   */
  private async callContract(
    functionName: string,
    args: xdr.ScVal[],
    callerAddress: string,
  ): Promise<StellarTxResult> {
    if (!this.rpcServer) this.initialize()
    const rpc = this.rpcServer!

    await assertWalletNetwork(stellarConfig.networkPassphrase, getNetwork)

    const contractId = this.requireContractId()

    // Load account
    const account = await rpc.getAccount(callerAddress)

    // Build TX
    const tx = new TransactionBuilder(account, {
      fee: '1000000',
      networkPassphrase: stellarConfig.networkPassphrase,
    })
      .addOperation(makeContractCall(contractId, functionName, args))
      .setTimeout(180)
      .build()

    // Simulate to get resource footprint
    const simResult = await rpc.simulateTransaction(tx)
    if (StellarRpc.Api.isSimulationError(simResult)) {
      throw new Error(`Simulation error (${functionName}): ${simResult.error}`)
    }

    // Assemble with footprint + resource fees
    const preparedTx = StellarRpc.assembleTransaction(tx, simResult).build()

    // Sign via Freighter
    const signResult = await signTransaction(preparedTx.toXDR(), {
      networkPassphrase: stellarConfig.networkPassphrase,
      address: callerAddress,
    })
    if (signResult.error) {
      throw new Error(signResult.error.message ?? 'Transaction signing rejected by user')
    }

    // Reconstruct and submit
    const { TransactionBuilder: TB } = await import('@stellar/stellar-sdk')
    const signedTx = TB.fromXDR(signResult.signedTxXdr, stellarConfig.networkPassphrase)

    const sendResult = await rpc.sendTransaction(signedTx)
    if (sendResult.status === 'ERROR') {
      throw new Error(`Submission error (${functionName}): ${JSON.stringify(sendResult.errorResult)}`)
    }

    const txHash = sendResult.hash

    // Wait for on-chain confirmation
    let getResult = await rpc.getTransaction(txHash)
    for (
      let i = 0;
      i < 40 && getResult.status === StellarRpc.Api.GetTransactionStatus.NOT_FOUND;
      i++
    ) {
      await new Promise(r => setTimeout(r, 3000))
      getResult = await rpc.getTransaction(txHash)
    }

    if (getResult.status !== StellarRpc.Api.GetTransactionStatus.SUCCESS) {
      return {
        txHash,
        success: false,
        errorMessage: `Transaction did not succeed: status=${getResult.status}`,
      }
    }

    return { txHash, success: true }
  }

  /**
   * Read-only simulation — gets the return value without signing/submitting.
   * Requires wallet to be connected (needs a valid source account for the TX envelope).
   */
  private async readContract(
    functionName: string,
    args: xdr.ScVal[],
  ): Promise<xdr.ScVal | null> {
    if (!this.rpcServer) this.initialize()
    const rpc = this.rpcServer!

    const contractId = this.requireContractId()

    // A valid source account is required for the TX envelope. Use the connected wallet.
    const sourceAddress = this.publicKey
    if (!sourceAddress) throw new Error('Wallet not connected — connect Freighter before reading contract state')

    const account = await rpc.getAccount(sourceAddress)

    const tx = new TransactionBuilder(account, {
      fee: '100',
      networkPassphrase: stellarConfig.networkPassphrase,
    })
      .addOperation(makeContractCall(contractId, functionName, args))
      .setTimeout(30)
      .build()

    const simResult = await rpc.simulateTransaction(tx)
    if (StellarRpc.Api.isSimulationError(simResult)) {
      // Some view functions may have no active proposal — treat as null
      logger.debug('stellar.read.simulation_failed', { function_name: functionName, reason: simResult.error })
      return null
    }

    const successSim = simResult as StellarRpc.Api.SimulateTransactionSuccessResponse
    if (!successSim.result?.retval) return null

    return successSim.result.retval
  }

  /**
   * Read an active proposal together with its on-chain digest.
   *
   * The proposal is read first and the digest second, so a proposal that is
   * replaced between the two reads produces a locally computed digest that no
   * longer matches the on-chain one. The console guard treats that as a
   * fail-closed stop instead of approving content nobody reviewed.
   */
  private async readProposal<T>(
    proposalFn: string,
    digestFn: string,
    map: (native: Record<string, any>, digest: string | null) => T,
  ): Promise<T | null> {
    const proposalScVal = await this.readContract(proposalFn, [])
    if (!proposalScVal) return null

    const native = scValToNative(proposalScVal) as Record<string, any> | null
    if (!native) return null

    const digestScVal = await this.readContract(digestFn, []).catch(() => null)
    const digest = digestScVal ? toHexBytes32(scValToNative(digestScVal)) : null

    return map(native, digest)
  }

  // ─── Single-admin operations ─────────────────────────────────────────────────

  /**
   * pause(env, admin)
   * Any single admin can pause the contract immediately (emergency action).
   */
  async pause(adminAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(adminAddress).toScVal()]
    return this.callContract('pause', args, adminAddress)
  }

  // ─── Multi-sig: Unpause ──────────────────────────────────────────────────────

  async proposeUnpause(proposerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(proposerAddress).toScVal()]
    return this.callContract('propose_unpause', args, proposerAddress)
  }

  async approveUnpause(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_unpause', args, approverAddress)
  }

  async cancelUnpause(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_unpause', args, callerAddress)
  }

  async getUnpauseProposal(): Promise<UnpauseProposal | null> {
    try {
      return await this.readProposal('get_unpause_proposal', 'get_unpause_proposal_hash', (native, digest) => ({
        proposer: native.proposer,
        approvals: native.approvals ?? [],
        ...proposalTiming(native, digest),
      }))
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Upgrade ──────────────────────────────────────────────────────

  async proposeUpgrade(proposerAddress: string, wasmHashHex: string): Promise<StellarTxResult> {
    const cleanHex = wasmHashHex.replace(/^0x/, '')
    if (cleanHex.length !== 64) {
      throw new Error('WASM hash must be a 32-byte (64 hex chars) hash')
    }
    const hashBytes = new Uint8Array(cleanHex.match(/.{1,2}/g)!.map(b => parseInt(b, 16)))
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      nativeToScVal(hashBytes, { type: 'bytes' }),
    ]
    return this.callContract('propose_upgrade', args, proposerAddress)
  }

  async approveUpgrade(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_upgrade', args, approverAddress)
  }

  /**
   * execute_upgrade(env, caller, proposal_hash)
   * Approval no longer auto-executes: this is the explicit step that replaces
   * the code, inside `[execute_after, expires_at]`.
   */
  async executeUpgrade(
    callerAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(callerAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('execute_upgrade', args, callerAddress)
  }

  async cancelUpgrade(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_upgrade', args, callerAddress)
  }

  async getUpgradeProposal(): Promise<UpgradeProposal | null> {
    try {
      return await this.readProposal('get_upgrade_proposal', 'get_upgrade_proposal_hash', (native, digest) => {
        return {
          wasmHash: toHexBytes32(native.wasm_hash) ?? '',
          proposer: native.proposer,
          approvals: native.approvals ?? [],
          ...proposalTiming(native, digest),
        }
      })
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Admin Management ─────────────────────────────────────────────

  async proposeAddAdmin(proposerAddress: string, newAdmin: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(newAdmin).toScVal(),
    ]
    return this.callContract('propose_add_admin', args, proposerAddress)
  }

  async proposeRemoveAdmin(proposerAddress: string, adminToRemove: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(adminToRemove).toScVal(),
    ]
    return this.callContract('propose_remove_admin', args, proposerAddress)
  }

  async approveAdminProposal(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_admin_proposal', args, approverAddress)
  }

  async cancelAdminProposal(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_admin_proposal', args, callerAddress)
  }

  async getAdminProposal(): Promise<AdminProposal | null> {
    try {
      return await this.readProposal('get_admin_proposal', 'get_admin_proposal_hash', (native, digest) => ({
        action: native.action?.tag?.toLowerCase() === 'remove' ? 'remove' : 'add',
        target: native.target,
        proposer: native.proposer,
        approvals: native.approvals ?? [],
        ...proposalTiming(native, digest),
      }))
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Threshold ────────────────────────────────────────────────────

  async proposeChangeThreshold(proposerAddress: string, newThreshold: number): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      nativeToScVal(newThreshold, { type: 'u32' }),
    ]
    return this.callContract('propose_change_threshold', args, proposerAddress)
  }

  async approveThresholdProposal(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_threshold_proposal', args, approverAddress)
  }

  async cancelThresholdProposal(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_threshold_proposal', args, callerAddress)
  }

  async getThresholdProposal(): Promise<ThresholdProposal | null> {
    try {
      return await this.readProposal('get_threshold_proposal', 'get_threshold_proposal_hash', (native, digest) => ({
        newThreshold: native.new_threshold,
        proposer: native.proposer,
        approvals: native.approvals ?? [],
        ...proposalTiming(native, digest),
      }))
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Freeze / Unfreeze ────────────────────────────────────────────

  async proposeFreeze(proposerAddress: string, targetAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(targetAddress).toScVal(),
    ]
    return this.callContract('propose_freeze', args, proposerAddress)
  }

  async proposeUnfreeze(proposerAddress: string, targetAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(targetAddress).toScVal(),
    ]
    return this.callContract('propose_unfreeze', args, proposerAddress)
  }

  async approveFreezeProposal(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_freeze_proposal', args, approverAddress)
  }

  async cancelFreezeProposal(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_freeze_proposal', args, callerAddress)
  }

  async getFreezeProposal(): Promise<FreezeProposal | null> {
    try {
      return await this.readProposal('get_freeze_proposal', 'get_freeze_proposal_hash', (native, digest) => {
        // The action field comes as an enum variant — scValToNative may return
        // { tag: 'Freeze' } or the string directly depending on SDK version.
        let action: 'freeze' | 'unfreeze' = 'freeze'
        if (typeof native.action === 'string') {
          action = native.action.toLowerCase() === 'unfreeze' ? 'unfreeze' : 'freeze'
        } else if (native.action?.tag) {
          action = native.action.tag.toLowerCase() === 'unfreeze' ? 'unfreeze' : 'freeze'
        }
        return {
          action,
          target: native.target,
          proposer: native.proposer,
          approvals: native.approvals ?? [],
          ...proposalTiming(native, digest),
        }
      })
    } catch {
      return null
    }
  }

  /**
   * is_frozen(env, account) -> bool
   * Check whether a given account is currently frozen.
   */
  async isFrozen(accountAddress: string): Promise<boolean> {
    try {
      const args: xdr.ScVal[] = [new Address(accountAddress).toScVal()]
      const retval = await this.readContract('is_frozen', args)
      if (!retval) return false
      return scValToNative(retval) as boolean
    } catch {
      return false
    }
  }

  // ─── Multi-sig: Seizure / Embargo ────────────────────────────────────────────

  /**
   * propose_seizure(env, proposer, target, destination, amount)
   * Target must be frozen. Amount is in display units.
   */
  async proposeSeizure(
    proposerAddress: string,
    targetAddress: string,
    destinationAddress: string,
    displayAmount: number,
  ): Promise<StellarTxResult> {
    const rawAmount = BigInt(Math.round(displayAmount * Math.pow(10, stellarConfig.tokenDecimals)))
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(targetAddress).toScVal(),
      new Address(destinationAddress).toScVal(),
      nativeToScVal(rawAmount, { type: 'i128' }),
    ]
    return this.callContract('propose_seizure', args, proposerAddress)
  }

  async approveSeizure(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_seizure', args, approverAddress)
  }

  async cancelSeizure(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_seizure', args, callerAddress)
  }

  async getSeizureProposal(): Promise<SeizureProposal | null> {
    try {
      return await this.readProposal('get_seizure_proposal', 'get_seizure_proposal_hash', (native, digest) => ({
        target: native.target,
        destination: native.destination,
        amount: String(native.amount),
        proposer: native.proposer,
        approvals: native.approvals ?? [],
        ...proposalTiming(native, digest),
      }))
    } catch {
      return null
    }
  }

  async getPaymentTokenProposal(): Promise<PaymentTokenProposal | null> {
    try {
      return await this.readProposal(
        'get_payment_token_proposal',
        'get_payment_token_proposal_hash',
        (native, digest) => ({
          action: native.action?.tag?.toLowerCase() === 'remove' ? 'remove' : 'add',
          token: native.token,
          proposer: native.proposer,
          approvals: native.approvals ?? [],
          ...proposalTiming(native, digest),
        }),
      )
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Signer key rotation ──────────────────────────────────────────
  //
  // The signer key authorizes every signed mint, so it is not a single-admin
  // write. The contract exposes propose/approve/execute/cancel; the key is
  // replaced only by `execute_signer_rotation`, inside a timelocked window.

  /** propose_signer_rotation(env, proposer, new_signer: BytesN<32>) */
  async proposeSignerRotation(
    proposerAddress: string,
    newSignerHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      newSignerScVal(newSignerHex),
    ]
    return this.callContract('propose_signer_rotation', args, proposerAddress)
  }

  async approveSignerRotation(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_signer_rotation', args, approverAddress)
  }

  async executeSignerRotation(
    callerAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(callerAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('execute_signer_rotation', args, callerAddress)
  }

  async cancelSignerRotation(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_signer_rotation', args, callerAddress)
  }

  async getSignerRotationProposal(): Promise<SignerRotationProposal | null> {
    try {
      return await this.readProposal(
        'get_signer_rotation_proposal',
        'get_signer_rotation_hash',
        (native, digest) => ({
          newSigner: toHexBytes32(native.new_signer) ?? '',
          proposer: native.proposer,
          approvals: native.approvals ?? [],
          ...proposalTiming(native, digest),
        }),
      )
    } catch {
      return null
    }
  }

  /** get_signer_key: the key signed mints currently verify against. */
  async getSignerKey(): Promise<string | null> {
    try {
      const retval = await this.readContract('get_signer_key', [])
      if (!retval) return null
      return toHexBytes32(scValToNative(retval))
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Recovery (burn during pause, sweep residue) ──────────────────
  //
  // These are the only value-moving paths available while the token is paused.
  // Reaching the threshold records the last approval; `execute_recovery` is the
  // explicit step and only works inside `[execute_after, expires_at]`.

  /**
   * propose_recovery_burn(env, proposer, target, amount)
   * Amount is in display units, like the other amount entry points.
   */
  async proposeRecoveryBurn(
    proposerAddress: string,
    targetAddress: string,
    displayAmount: number,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(targetAddress).toScVal(),
      nativeToScVal(displayToRaw(displayAmount), { type: 'i128' }),
    ]
    return this.callContract('propose_recovery_burn', args, proposerAddress)
  }

  /**
   * propose_sweep(env, proposer, destination, amount)
   * Moves tokens accidentally sent to the token contract to `destination`.
   */
  async proposeSweep(
    proposerAddress: string,
    destinationAddress: string,
    displayAmount: number,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(destinationAddress).toScVal(),
      nativeToScVal(displayToRaw(displayAmount), { type: 'i128' }),
    ]
    return this.callContract('propose_sweep', args, proposerAddress)
  }

  async approveRecovery(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_recovery', args, approverAddress)
  }

  async executeRecovery(
    callerAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(callerAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('execute_recovery', args, callerAddress)
  }

  async cancelRecovery(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_recovery', args, callerAddress)
  }

  async getRecoveryProposal(): Promise<RecoveryProposal | null> {
    try {
      return await this.readProposal(
        'get_recovery_proposal',
        'get_recovery_proposal_hash',
        (native, digest) => {
          // Enum variant: `{ tag: 'Burn' }` on current SDKs, a string on older ones.
          const tag = typeof native.kind === 'string' ? native.kind : native.kind?.tag
          return {
            kind: String(tag ?? '').toLowerCase() === 'sweep' ? 'sweep' : 'burn',
            target: native.target,
            amount: String(native.amount),
            proposer: native.proposer,
            approvals: native.approvals ?? [],
            ...proposalTiming(native, digest),
          }
        },
      )
    } catch {
      return null
    }
  }

  // ─── Multi-sig: Compliance registry ──────────────────────────────────────────
  //
  // The registry address is what makes `transfer`, `transfer_from` and every
  // mint fail closed, so it is not a single-admin write. Approvals only record
  // consent: `execute_compliance_registry` applies the change inside
  // `[execute_after, expires_at]`, after the governance timelock.

  /** propose_compliance_registry(env, proposer, new_registry) */
  async proposeComplianceRegistry(
    proposerAddress: string,
    newRegistryAddress: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      new Address(newRegistryAddress).toScVal(),
    ]
    return this.callContract('propose_compliance_registry', args, proposerAddress)
  }

  async approveComplianceRegistry(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_compliance_registry', args, approverAddress)
  }

  /**
   * execute_compliance_registry(env, caller, proposal_hash)
   * Approval no longer applies the change: this is the explicit step that
   * replaces the registry, inside `[execute_after, expires_at]`.
   */
  async executeComplianceRegistry(
    callerAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(callerAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('execute_compliance_registry', args, callerAddress)
  }

  /** cancel_compliance_registry(env, caller) — only the proposer may cancel. */
  async cancelComplianceRegistry(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_compliance_registry', args, callerAddress)
  }

  async getComplianceProposal(): Promise<ComplianceRegistryProposal | null> {
    try {
      return await this.readProposal(
        'get_compliance_proposal',
        'get_compliance_proposal_hash',
        (native, digest) => ({
          newRegistry: native.new_registry,
          proposer: native.proposer,
          approvals: native.approvals ?? [],
          ...proposalTiming(native, digest),
        }),
      )
    } catch {
      return null
    }
  }

  /**
   * get_compliance_registry() -> Option<Address>
   *
   * `None` is not "no restrictions": the contract denies every transfer,
   * transfer_from and mint while no registry is configured. A failed read is
   * reported separately, because an older contract that has no such getter must
   * not be described as if compliance were enforced.
   */
  async getComplianceRegistry(): Promise<ComplianceRegistryState> {
    try {
      const retval = await this.readContract('get_compliance_registry', [])
      if (!retval) return { status: 'unavailable' }
      const native = scValToNative(retval) as string | null
      // Option<T> maps `None` to ScVal::Void, which converts to null/undefined.
      if (native === null || native === undefined) return { status: 'none' }
      return { status: 'configured', address: String(native) }
    } catch {
      return { status: 'unavailable' }
    }
  }

  // ─── Contract state reads ────────────────────────────────────────────────────

  async getAdmins(): Promise<string[]> {
    try {
      const retval = await this.readContract('get_admins', [])
      if (!retval) return []
      return scValToNative(retval) as string[]
    } catch {
      return []
    }
  }

  async getThreshold(): Promise<number> {
    try {
      const retval = await this.readContract('get_threshold', [])
      if (!retval) return 0
      return Number(scValToNative(retval))
    } catch {
      return 0
    }
  }

  /** get_governance_timelock: seconds between proposal and executable window. */
  async getGovernanceTimelock(): Promise<number | null> {
    try {
      const retval = await this.readContract('get_governance_timelock', [])
      if (!retval) return null
      return toCount(scValToNative(retval)) ?? null
    } catch {
      return null
    }
  }

  /** is_paused(): the pause flag, read through the ABI getter. */
  async getPaused(): Promise<boolean> {
    return readPausedFlag((functionName, args) => this.readContract(functionName, args))
  }

  /**
   * Load the full contract state in parallel (all view calls at once).
   */
  async getContractState(): Promise<LunarxyContractState> {
    const [
      admins,
      threshold,
      pausedFlag,
      upgradeProposal,
      adminProposal,
      thresholdProposal,
      unpauseProposal,
      freezeProposal,
      seizureProposal,
      paymentTokenProposal,
      signerRotationProposal,
      recoveryProposal,
      complianceProposal,
      signerKey,
      governanceTimelock,
      complianceRegistry,
    ] = await Promise.allSettled([
      this.getAdmins(),
      this.getThreshold(),
      this.getPaused(),
      this.getUpgradeProposal(),
      this.getAdminProposal(),
      this.getThresholdProposal(),
      this.getUnpauseProposal(),
      this.getFreezeProposal(),
      this.getSeizureProposal(),
      this.getPaymentTokenProposal(),
      this.getSignerRotationProposal(),
      this.getRecoveryProposal(),
      this.getComplianceProposal(),
      this.getSignerKey(),
      this.getGovernanceTimelock(),
      this.getComplianceRegistry(),
    ])

    // The paused flag comes from `is_paused()`. It used to be read straight off
    // the ledger with a guessed `scvSymbol('Paused')` key, which never matched
    // the enum encoding of `DataKey::Paused` and reported ACTIVE while the token
    // was paused.

    return {
      admins: admins.status === 'fulfilled' ? admins.value : [],
      threshold: threshold.status === 'fulfilled' ? threshold.value : 0,
      paused: pausedFlag.status === 'fulfilled' ? pausedFlag.value : false,
      version: 0, // version is not exposed via a getter; would need ledger entry read
      upgradeProposal: upgradeProposal.status === 'fulfilled' ? upgradeProposal.value : null,
      adminProposal: adminProposal.status === 'fulfilled' ? adminProposal.value : null,
      thresholdProposal: thresholdProposal.status === 'fulfilled' ? thresholdProposal.value : null,
      unpauseProposal: unpauseProposal.status === 'fulfilled' ? unpauseProposal.value : null,
      freezeProposal: freezeProposal.status === 'fulfilled' ? freezeProposal.value : null,
      seizureProposal: seizureProposal.status === 'fulfilled' ? seizureProposal.value : null,
      paymentTokenProposal:
        paymentTokenProposal.status === 'fulfilled' ? paymentTokenProposal.value : null,
      signerRotationProposal:
        signerRotationProposal.status === 'fulfilled' ? signerRotationProposal.value : null,
      recoveryProposal: recoveryProposal.status === 'fulfilled' ? recoveryProposal.value : null,
      complianceProposal:
        complianceProposal.status === 'fulfilled' ? complianceProposal.value : null,
      signerKey: signerKey.status === 'fulfilled' ? signerKey.value : null,
      governanceTimelock: governanceTimelock.status === 'fulfilled' ? governanceTimelock.value : null,
      complianceRegistry:
        complianceRegistry.status === 'fulfilled'
          ? complianceRegistry.value
          : { status: 'unavailable' },
    }
  }
}

// ─── Singleton ────────────────────────────────────────────────────────────────

export const lunarxyAdminService = new LunarxyAdminService()

import {
  isConnected as freighterIsConnected,
  isAllowed,
  requestAccess,
  getAddress,
  getNetwork,
  signTransaction,
} from '@stellar/freighter-api'
import {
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
import { parseIssuerAction, type IssuerChangeProposal } from './compliantIdProposal'
import type { IssuerChangeAction } from './compliantIdDigest'
import store from '../../store'
import { logger } from '../logger'
import type {
  StellarWalletConnection,
  StellarTxResult,
  CompliantIdContractState,
  UserComplianceRecord,
  ComplianceStatus,
} from './StellarTypes'

// ─── Internal helpers ─────────────────────────────────────────────────────────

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

/** A `u64` timestamp decoded to seconds, or null when the field is absent. */
function toUnixSeconds(value: unknown): number | null {
  if (value === undefined || value === null) return null
  const seconds = Number(value)
  return Number.isFinite(seconds) ? seconds : null
}

/** A `u32` count (threshold snapshot, committee epoch) or undefined. */
function toCount(value: unknown): number | undefined {
  if (value === undefined || value === null) return undefined
  const count = Number(value)
  return Number.isFinite(count) ? count : undefined
}

/** Unit enum variant for `IssuerAction` (Add | Remove). */
function issuerActionScVal(action: IssuerChangeAction): xdr.ScVal {
  return xdr.ScVal.scvVec([xdr.ScVal.scvSymbol(action === 'add' ? 'Add' : 'Remove')])
}

// ─── Service ──────────────────────────────────────────────────────────────────

class CompliantIdService {
  private rpcServer: StellarRpc.Server | null = null
  private publicKey: string | null = null

  // ─── Initialization ─────────────────────────────────────────────────────────

  initialize(): void {
    this.rpcServer = new StellarRpc.Server(stellarConfig.rpcUrl)
  }

  private getRpc(): StellarRpc.Server {
    if (!this.rpcServer) this.initialize()
    return this.rpcServer!
  }

  private getContractId(): string {
    const contractId = stellarConfig.compliantIdContractAddress
    if (!contractId) throw new Error('VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS is not configured')
    return contractId
  }

  // ─── Wallet ─────────────────────────────────────────────────────────────────

  /**
   * Get the address of the currently connected Freighter wallet.
   * Throws if Freighter is not connected. Kept for backwards compatibility
   * with ProfileKYC.vue.
   */
  async getConnectedAddress(): Promise<string> {
    const result = await getAddress()
    if (result.error || !result.address) {
      throw new Error('Freighter wallet is not connected. Please connect your wallet first.')
    }
    return result.address
  }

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

  // ─── Core Soroban helpers ───────────────────────────────────────────────────

  /**
   * Build → simulate → assemble → sign via Freighter → submit → wait for SUCCESS.
   *
   * The wallet network is verified first (SNC-07): Freighter signs for the
   * network configured in the extension, so a mismatch must stop the flow before
   * anything is signed.
   */
  private async callContract(
    functionName: string,
    args: xdr.ScVal[],
    callerAddress: string,
  ): Promise<StellarTxResult> {
    const rpc = this.getRpc()
    const contractId = this.getContractId()

    await assertWalletNetwork(stellarConfig.networkPassphrase, getNetwork)

    const account = await rpc.getAccount(callerAddress)

    const tx = new TransactionBuilder(account, {
      fee: '1000000',
      networkPassphrase: stellarConfig.networkPassphrase,
    })
      .addOperation(makeContractCall(contractId, functionName, args))
      .setTimeout(180)
      .build()

    const simResult = await rpc.simulateTransaction(tx)
    if (StellarRpc.Api.isSimulationError(simResult)) {
      throw new Error(`Simulation error (${functionName}): ${simResult.error}`)
    }

    const preparedTx = StellarRpc.assembleTransaction(tx, simResult).build()

    const signResult = await signTransaction(preparedTx.toXDR(), {
      networkPassphrase: stellarConfig.networkPassphrase,
      address: callerAddress,
    })
    if (signResult.error) {
      throw new Error(signResult.error.message ?? 'Transaction signing rejected by user')
    }

    const { TransactionBuilder: TB } = await import('@stellar/stellar-sdk')
    const signedTx = TB.fromXDR(signResult.signedTxXdr, stellarConfig.networkPassphrase)

    const sendResult = await rpc.sendTransaction(signedTx)
    if (sendResult.status === 'ERROR') {
      throw new Error(`Submission error (${functionName}): ${JSON.stringify(sendResult.errorResult)}`)
    }

    const txHash = sendResult.hash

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
   *
   * `ok` distinguishes "the call succeeded and the return value may be
   * `None`" from "the call itself failed (unknown entry point, RPC problem)".
   * That distinction is what makes ABI detection fail closed: a registry that
   * has no `get_issuer_proposal_hash` must not be treated like one with no
   * active proposal.
   */
  private async tryReadContract(
    functionName: string,
    args: xdr.ScVal[],
  ): Promise<{ ok: boolean; retval: xdr.ScVal | null }> {
    const rpc = this.getRpc()
    const contractId = this.getContractId()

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
      logger.debug('stellar.read.simulation_failed', { function_name: functionName, reason: simResult.error })
      return { ok: false, retval: null }
    }

    const successSim = simResult as StellarRpc.Api.SimulateTransactionSuccessResponse
    return { ok: true, retval: successSim.result?.retval ?? null }
  }

  /**
   * Read-only simulation — gets the return value without signing/submitting.
   * A failed read is reported as `null`; callers that must tell "absent" from
   * "unreadable" use `tryReadContract` instead.
   */
  private async readContract(
    functionName: string,
    args: xdr.ScVal[],
  ): Promise<xdr.ScVal | null> {
    return (await this.tryReadContract(functionName, args)).retval
  }

  // ─── Admin operations: Trusted Issuer governance (D-12) ─────────────────────
  //
  // Adding or removing a trusted issuer is an M-of-N, timelocked decision. The
  // former single-administrator `add_trusted_issuer` / `remove_trusted_issuer`
  // entry points no longer exist; both actions share one proposal slot.

  /** propose_issuer_change(proposer, action, issuer) — both actions share a slot. */
  async proposeIssuerChange(
    proposerAddress: string,
    action: IssuerChangeAction,
    issuerAddress: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(proposerAddress).toScVal(),
      issuerActionScVal(action),
      new Address(issuerAddress).toScVal(),
    ]
    return this.callContract('propose_issuer_change', args, proposerAddress)
  }

  /** approve_issuer_change(approver, proposal_hash) — bound to the reviewed digest. */
  async approveIssuerChange(
    approverAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(approverAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('approve_issuer_change', args, approverAddress)
  }

  /** execute_issuer_change(caller, proposal_hash) — only inside the timelock window. */
  async executeIssuerChange(
    callerAddress: string,
    proposalHashHex: string,
  ): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(callerAddress).toScVal(),
      proposalHashScVal(proposalHashHex),
    ]
    return this.callContract('execute_issuer_change', args, callerAddress)
  }

  /** cancel_issuer_change(caller) — only the proposer may cancel. */
  async cancelIssuerChange(callerAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [new Address(callerAddress).toScVal()]
    return this.callContract('cancel_issuer_change', args, callerAddress)
  }

  /**
   * get_issuer_proposal() + get_issuer_proposal_hash().
   *
   * The proposal is read first and the digest second, so a proposal replaced
   * between the two reads produces a locally computed digest that no longer
   * matches the on-chain one; the console guard treats that as a fail-closed
   * stop instead of approving content nobody reviewed.
   *
   * Returns null when there is no proposal, the read failed, or the action
   * cannot be decoded — an undecodable action is never guessed as "add".
   */
  async getIssuerProposal(): Promise<IssuerChangeProposal | null> {
    try {
      const proposalScVal = await this.readContract('get_issuer_proposal', [])
      if (!proposalScVal) return null

      const native = scValToNative(proposalScVal) as Record<string, any> | null
      if (!native) return null

      const action = parseIssuerAction(native.action)
      if (!action) return null

      const digestScVal = await this.readContract('get_issuer_proposal_hash', []).catch(() => null)
      const digest = digestScVal ? toHexBytes32(scValToNative(digestScVal)) : null

      return {
        action,
        issuer: String(native.issuer ?? ''),
        proposer: String(native.proposer ?? ''),
        approvals: Array.isArray(native.approvals) ? native.approvals.map(String) : [],
        executeAfter: toUnixSeconds(native.execute_after),
        expiresAt: toUnixSeconds(native.expires_at),
        digest,
        thresholdSnapshot: toCount(native.threshold_snapshot),
        committeeEpoch: toCount(native.committee_epoch),
      }
    } catch {
      return null
    }
  }

  // ─── Admin operations: Country Restriction Management ───────────────────────

  async addRestrictedCountry(adminAddress: string, countryCode: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(adminAddress).toScVal(),
      xdr.ScVal.scvSymbol(countryCode),
    ]
    return this.callContract('add_restricted_country', args, adminAddress)
  }

  async removeRestrictedCountry(adminAddress: string, countryCode: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(adminAddress).toScVal(),
      xdr.ScVal.scvSymbol(countryCode),
    ]
    return this.callContract('remove_restricted_country', args, adminAddress)
  }

  // ─── Trusted Issuer operations: Compliance Records ──────────────────────────

  /**
   * set_compliance(env, issuer, user, status, level, expires_at, country_code)
   * Creates or overwrites a user's compliance record.
   */
  async setCompliance(
    issuerAddress: string,
    userAddress: string,
    status: ComplianceStatus,
    level: number,
    expiresAt: number,
    countryCode: string,
  ): Promise<StellarTxResult> {
    // Build the enum variant for ComplianceStatus
    const statusVal = this.buildComplianceStatusScVal(status)
    const args: xdr.ScVal[] = [
      new Address(issuerAddress).toScVal(),
      new Address(userAddress).toScVal(),
      statusVal,
      nativeToScVal(level, { type: 'u32' }),
      nativeToScVal(expiresAt, { type: 'u64' }),
      xdr.ScVal.scvSymbol(countryCode),
    ]
    return this.callContract('set_compliance', args, issuerAddress)
  }

  /**
   * suspend_user(env, issuer, user)
   */
  async suspendUser(issuerAddress: string, userAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(issuerAddress).toScVal(),
      new Address(userAddress).toScVal(),
    ]
    return this.callContract('suspend_user', args, issuerAddress)
  }

  /**
   * revoke_user(env, issuer, user)
   */
  async revokeUser(issuerAddress: string, userAddress: string): Promise<StellarTxResult> {
    const args: xdr.ScVal[] = [
      new Address(issuerAddress).toScVal(),
      new Address(userAddress).toScVal(),
    ]
    return this.callContract('revoke_user', args, issuerAddress)
  }

  // ─── Query operations (read-only) ──────────────────────────────────────────

  /** get_admins(): the full administrator committee. */
  async getAdmins(): Promise<string[]> {
    try {
      const retval = await this.readContract('get_admins', [])
      if (!retval) return []
      return scValToNative(retval) as string[]
    } catch {
      return []
    }
  }

  /** get_threshold(): approvals required for a proposal to execute. */
  async getThreshold(): Promise<number> {
    try {
      const retval = await this.readContract('get_threshold', [])
      if (!retval) return 0
      return Number(scValToNative(retval))
    } catch {
      return 0
    }
  }

  /** get_governance_timelock(): seconds before an issuer change can execute. */
  async getGovernanceTimelock(): Promise<number | null> {
    try {
      const retval = await this.readContract('get_governance_timelock', [])
      if (!retval) return null
      return toCount(scValToNative(retval)) ?? null
    } catch {
      return null
    }
  }

  /**
   * Whether the deployed registry implements the issuer-proposal entry points.
   *
   * Probes `get_issuer_proposal_hash` and treats a simulation failure (unknown
   * entry point) as "unsupported". The return value being `None` is a *success*:
   * it means the getter exists and there is no open proposal. The UI uses this
   * to fail closed against a registry that still has the single-admin issuer
   * surface, instead of offering buttons whose calls would only fail later.
   */
  async hasIssuerGovernanceAbi(): Promise<boolean> {
    try {
      const read = await this.tryReadContract('get_issuer_proposal_hash', [])
      return read.ok
    } catch {
      return false
    }
  }

  async getTrustedIssuers(): Promise<string[]> {
    try {
      const retval = await this.readContract('get_trusted_issuers', [])
      if (!retval) return []
      return scValToNative(retval) as string[]
    } catch {
      return []
    }
  }

  async getRestrictedCountries(): Promise<string[]> {
    try {
      const retval = await this.readContract('get_restricted_countries', [])
      if (!retval) return []
      return scValToNative(retval) as string[]
    } catch {
      return []
    }
  }

  async isTrustedIssuer(issuerAddress: string): Promise<boolean> {
    try {
      const args: xdr.ScVal[] = [new Address(issuerAddress).toScVal()]
      const retval = await this.readContract('is_trusted_issuer', args)
      if (!retval) return false
      return scValToNative(retval) as boolean
    } catch {
      return false
    }
  }

  async isCountryRestricted(countryCode: string): Promise<boolean> {
    try {
      const args: xdr.ScVal[] = [xdr.ScVal.scvSymbol(countryCode)]
      const retval = await this.readContract('is_country_restricted', args)
      if (!retval) return false
      return scValToNative(retval) as boolean
    } catch {
      return false
    }
  }

  async getCompliance(userAddress: string): Promise<UserComplianceRecord | null> {
    try {
      const args: xdr.ScVal[] = [new Address(userAddress).toScVal()]
      const retval = await this.readContract('get_compliance', args)
      if (!retval) return null
      const native = scValToNative(retval) as {
        status: { tag?: string } | string
        level: number
        expires_at: number | bigint
        country_code: string
        issuer: string
      }
      return {
        status: this.parseComplianceStatus(native.status),
        level: Number(native.level),
        expiresAt: Number(native.expires_at),
        countryCode: native.country_code,
        issuer: native.issuer,
      }
    } catch {
      return null
    }
  }

  async isCompliant(userAddress: string, minLevel: number): Promise<boolean> {
    try {
      const args: xdr.ScVal[] = [
        new Address(userAddress).toScVal(),
        nativeToScVal(minLevel, { type: 'u32' }),
      ]
      const retval = await this.readContract('is_compliant', args)
      if (!retval) return false
      return scValToNative(retval) as boolean
    } catch {
      return false
    }
  }

  async checkComplianceWithCountry(userAddress: string, minLevel: number): Promise<boolean> {
    try {
      const args: xdr.ScVal[] = [
        new Address(userAddress).toScVal(),
        nativeToScVal(minLevel, { type: 'u32' }),
      ]
      const retval = await this.readContract('check_compliance_with_country', args)
      if (!retval) return false
      return scValToNative(retval) as boolean
    } catch {
      return false
    }
  }

  // ─── Aggregate state read ───────────────────────────────────────────────────

  async getContractState(): Promise<CompliantIdContractState> {
    const [
      admins,
      threshold,
      governanceTimelock,
      issuerGovernanceSupported,
      issuerProposal,
      trustedIssuers,
      restrictedCountries,
    ] = await Promise.allSettled([
      this.getAdmins(),
      this.getThreshold(),
      this.getGovernanceTimelock(),
      this.hasIssuerGovernanceAbi(),
      this.getIssuerProposal(),
      this.getTrustedIssuers(),
      this.getRestrictedCountries(),
    ])

    return {
      admins: admins.status === 'fulfilled' ? admins.value : [],
      threshold: threshold.status === 'fulfilled' ? threshold.value : 0,
      governanceTimelock:
        governanceTimelock.status === 'fulfilled' ? governanceTimelock.value : null,
      issuerGovernanceSupported:
        issuerGovernanceSupported.status === 'fulfilled' ? issuerGovernanceSupported.value : false,
      issuerProposal: issuerProposal.status === 'fulfilled' ? issuerProposal.value : null,
      trustedIssuers: trustedIssuers.status === 'fulfilled' ? trustedIssuers.value : [],
      restrictedCountries:
        restrictedCountries.status === 'fulfilled' ? restrictedCountries.value : [],
    }
  }

  // ─── Private helpers ────────────────────────────────────────────────────────

  /**
   * Build a Soroban enum ScVal for ComplianceStatus.
   * Soroban enums are represented as UDT enums: scvVec([scvSymbol(variant)])
   */
  private buildComplianceStatusScVal(status: ComplianceStatus): xdr.ScVal {
    return xdr.ScVal.scvVec([xdr.ScVal.scvSymbol(status)])
  }

  /**
   * Parse the ComplianceStatus from scValToNative output.
   * The SDK may return it as { tag: 'Verified' } or as a plain string.
   */
  private parseComplianceStatus(raw: { tag?: string } | string): ComplianceStatus {
    let tag: string
    if (typeof raw === 'string') {
      tag = raw
    } else if (raw?.tag) {
      tag = raw.tag
    } else {
      return 'Unverified'
    }
    const normalized = tag.charAt(0).toUpperCase() + tag.slice(1).toLowerCase()
    const valid: ComplianceStatus[] = ['Unverified', 'Verified', 'Suspended', 'Revoked']
    return valid.includes(normalized as ComplianceStatus) ? (normalized as ComplianceStatus) : 'Unverified'
  }
}

// ─── Singleton ────────────────────────────────────────────────────────────────

export const compliantIdService = new CompliantIdService()

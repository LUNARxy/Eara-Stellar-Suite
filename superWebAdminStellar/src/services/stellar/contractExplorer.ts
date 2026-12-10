/**
 * Explorer link for a deployed Soroban contract.
 *
 * A contract lives on exactly one network, so the explorer is derived from the
 * network passphrase the console signs for instead of being hardcoded: sending
 * a testnet contract to a mainnet explorer shows an empty page and looks like a
 * failed deployment. Networks without a known explorer return `null` and the
 * view hides the link.
 *
 * The returned URL is always built from a fixed https base plus a validated
 * contract address, so nothing user-controlled reaches the host or the path
 * structure. Callers still run it through `safeExternalUrl` because this is a
 * link that leaves the app.
 */

const TESTNET_PASSPHRASE = 'Test SDF Network ; September 2015'
const MAINNET_PASSPHRASE = 'Public Global Stellar Network ; September 2015'

/**
 * Soroban contract addresses are StrKey `C…` strings: 56 base32 characters.
 * This checks the shape only (no CRC16 checksum); it exists to keep malformed
 * values out of the URL, not to authenticate the address.
 */
const CONTRACT_ADDRESS = /^C[A-Z2-7]{55}$/

export function isValidContractAddress(address: unknown): address is string {
  return typeof address === 'string' && CONTRACT_ADDRESS.test(address.trim())
}

/**
 * Explorer URL for `address` on the network identified by `networkPassphrase`,
 * or `null` when the address is not a contract address or the network has no
 * known explorer.
 */
export function contractExplorerUrl(address: unknown, networkPassphrase: string): string | null {
  if (!isValidContractAddress(address)) {
    return null
  }
  const contractId = address.trim()

  if (networkPassphrase === TESTNET_PASSPHRASE) {
    return `https://stellarchain-explorer-testnet.stellarchain.workers.dev/contracts/${contractId}`
  }
  if (networkPassphrase === MAINNET_PASSPHRASE) {
    return `https://stellar.expert/explorer/public/contract/${contractId}`
  }
  return null
}

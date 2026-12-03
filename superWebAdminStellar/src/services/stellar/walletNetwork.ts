/**
 * SNC-07 — the wallet must be on the network this console signs for.
 *
 * Freighter signs with whichever network the extension is configured for, not
 * with the one the transaction envelope declares. If they differ, the wallet
 * either refuses to sign or signs a transaction the RPC will reject — after the
 * operator has already approved a prompt they cannot interpret. Worse, a mixed
 * deployment can point the console at a contract that exists on both networks,
 * where the same address, function and arguments are valid on each.
 *
 * So the network is checked *before* building and signing anything, and a
 * mismatch is a hard refusal with both networks named. Failing to read the
 * network at all is also a refusal: an unknown network cannot be proven to be
 * the expected one.
 *
 * The reader is injected instead of importing Freighter directly, so this module
 * stays dependency-free and is covered by `tests/walletNetwork.test.ts` under
 * plain Node.
 */

/** Freighter's `getNetwork()` shape, structurally. */
export interface WalletNetworkProbe {
  network: string
  networkPassphrase: string
  error?: { message?: string }
}

export type WalletNetworkReader = () => Promise<WalletNetworkProbe>

export type WalletNetworkErrorCode = 'network-mismatch' | 'network-unknown'

export class WalletNetworkError extends Error {
  readonly code: WalletNetworkErrorCode

  constructor(code: WalletNetworkErrorCode, message: string) {
    super(message)
    this.name = 'WalletNetworkError'
    this.code = code
  }
}

/** Human names for the passphrases Stellar actually ships. */
const NETWORK_NAMES: Record<string, string> = {
  'Public Global Stellar Network ; September 2015': 'Stellar mainnet',
  'Test SDF Network ; September 2015': 'Stellar testnet',
  'Test SDF Future Network ; October 2022': 'Stellar futurenet',
}

/** `"Stellar testnet (Test SDF Network ; September 2015)"`, or the raw passphrase. */
export function describeNetwork(networkPassphrase: string): string {
  if (!networkPassphrase) return 'unknown network'
  const name = NETWORK_NAMES[networkPassphrase]
  return name ? `${name} (${networkPassphrase})` : networkPassphrase
}

/**
 * Throw unless the wallet reports the expected network passphrase.
 *
 * Returns the probe on success so callers can log/display what was checked.
 */
export async function assertWalletNetwork(
  expectedPassphrase: string,
  readNetwork: WalletNetworkReader,
): Promise<WalletNetworkProbe> {
  let probe: WalletNetworkProbe
  try {
    probe = await readNetwork()
  } catch (error) {
    throw new WalletNetworkError(
      'network-unknown',
      'Could not read the network configured in Freighter, so the transaction cannot be proven to ' +
        'target the expected network. Nothing was signed. Unlock Freighter and try again.',
    )
  }

  if (probe.error) {
    throw new WalletNetworkError(
      'network-unknown',
      `Freighter did not report its network (${probe.error.message ?? 'unknown error'}), so the ` +
        'transaction cannot be proven to target the expected network. Nothing was signed. ' +
        'Unlock Freighter and try again.',
    )
  }

  if (!probe.networkPassphrase) {
    throw new WalletNetworkError(
      'network-unknown',
      'Freighter reported no network passphrase, so the transaction cannot be proven to target the ' +
        'expected network. Nothing was signed.',
    )
  }

  if (probe.networkPassphrase !== expectedPassphrase) {
    throw new WalletNetworkError(
      'network-mismatch',
      `Freighter is on ${describeNetwork(probe.networkPassphrase)}, but this application signs for ` +
        `${describeNetwork(expectedPassphrase)}. Switch the network in Freighter and try again. ` +
        'Nothing was signed.',
    )
  }

  return probe
}

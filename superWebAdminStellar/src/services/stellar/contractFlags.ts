/**
 * Contract flags that are only readable through an ABI call.
 *
 * `Paused` lives under `DataKey::Paused`, and a `#[contracttype]` enum variant
 * is XDR-encoded as an enum — not as the bare symbol `Paused`. Reading the
 * ledger entry with a guessed `scvSymbol('Paused')` key therefore found nothing
 * and silently reported "not paused", so the console showed ACTIVE while
 * transfers were halted. The contract exposes `is_paused()`; the flag is read
 * through it instead of second-guessing the storage encoding.
 *
 * The reader is injected rather than reached through the service, so this stays
 * dependency-free and is covered by `tests/contractFlags.test.ts` under plain
 * Node.
 */
import { scValToNative, xdr } from '@stellar/stellar-sdk'

/** A read-only contract call: same shape as `LunarxyAdminService.readContract`. */
export type ContractViewReader = (
  functionName: string,
  args: xdr.ScVal[],
) => Promise<xdr.ScVal | null>

/** ABI getter this module relies on; pinned so a rename cannot go unnoticed. */
export const PAUSED_VIEW = 'is_paused'

/**
 * `is_paused()` → paused flag.
 *
 * Failures and an absent return value report "not paused": this flag only drives
 * a status badge, and the authoritative check is the contract rejecting a value
 * move. It is never used to decide whether an action is allowed.
 */
export async function readPausedFlag(read: ContractViewReader): Promise<boolean> {
  try {
    const retval = await read(PAUSED_VIEW, [])
    if (!retval) return false
    return scValToNative(retval) === true
  } catch {
    return false
  }
}

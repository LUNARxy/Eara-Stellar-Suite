// `#[contractimpl]` generates the client argument types, so the lint for the
// 9-argument `user_mint_with_token` entry point is raised against the macro
// expansion and cannot be scoped to that function alone.
#![allow(clippy::too_many_arguments)]

use soroban_sdk::{contract, contractimpl, Address, BytesN, Env, IntoVal, String, Symbol, Vec};

use crate::admin::{
    self, check_admin_set_bounds, extend_instance_ttl, read_governance_timelock,
    read_last_executed_wasm_hash, require_admin,
};
use crate::allowance::{read_allowance, spend_allowance, write_allowance};
use crate::balance::{
    check_not_frozen, decrease_total_supply, increase_total_supply, read_balance, read_frozen,
    read_total_supply, receive_balance, spend_balance,
};
use crate::compliance;
use crate::event;
use crate::freeze;
use crate::governance;
use crate::metadata::{read_decimal, read_name, read_symbol, write_metadata};
use crate::payment;
use crate::preimage::{self, MintFunction, MintPreimageV2};
use crate::recovery;
use crate::seizure;
use crate::signer;
use crate::storage_types::{
    AdminProposal, ComplianceRegistryProposal, DataKey, FreezeProposal, PaymentTokenProposal,
    RecoveryProposal, SeizureProposal, SignerRotationProposal, ThresholdProposal, UnpauseProposal,
    UpgradeProposal, MAX_SUPPLY, NONCE_BUMP_AMOUNT, NONCE_LIFETIME_THRESHOLD,
};
use crate::upgrade;

#[contract]
pub struct LunarxyToken;

// ABI note (security-hardening 13.1–13.9): this revision removes the
// administrator `mint` and single-admin `set_signer_key` entry points, adds the
// `propose/approve/execute/cancel_signer_rotation` family,
// `execute_upgrade`, and the `propose_recovery_burn` / `propose_sweep` /
// `approve_recovery` / `execute_recovery` / `cancel_recovery` family with
// `get_recovery_proposal` and `get_recovery_proposal_hash`. It extends
// every `get_*_proposal` result with the timelock/committee fields. Upgrade
// proposals no longer execute when the approval threshold is reached: an
// administrator must call `execute_upgrade` inside `[execute_after,
// expires_at]`. The global pause now also blocks `burn`, `burn_from` and
// `approve`, and all value moves except the recovery actions are refused while
// paused. The governance console and the contract must be deployed together,
// and any caller of the removed entry points (`LunarxyAdminService.mint` /
// `setSignerKey`, `scripts/set-signer-key.sh`) must move to the new flow.
//
// Constructor note: `__constructor` now takes the compliance registry, the
// mint signer key and the initial payment-token allowlist, so a freshly
// deployed token is fully configured and can mint without any proposal or
// timelock. Those three values are validated at construction with the same
// checks later changes use (D-09 key validation, no self-addresses, no
// duplicate payment tokens); an empty allowlist is allowed for a fiat-only
// token. Later changes are unchanged: registry and signer replacements still go
// through the M-of-N `propose_/approve_/execute_*` flow with the 72 h timelock.
//
// Storage note: `DataKey` only gained variants at the end, so existing
// balances, nonces and configuration keep their encodings. Proposal structs
// gained trailing fields, so cancel any active proposal before upgrading a
// live contract; otherwise its stored bytes will not decode.
//
// Recovery and registry windows (D-10): `RecoveryProposal` and
// `ComplianceRegistryProposal` now carry `execute_after` and `expires_at`, both
// use the governance timelock (72 h default) and the 7-day `PROPOSAL_VALIDITY`,
// and pressing the threshold no longer moves value or changes the registry.
// `execute_recovery` and the new `execute_compliance_registry` perform the
// change; the latter is the only way the registry address changes now. The
// kind-9 digest gained those two `u64` fields, so the console's recovery
// approval path is stale until it is updated (see `docs/governance-console.md`);
// kinds 1-8 and 10 are unchanged, so a pending signer rotation (kind 8) and a
// pending registry change (kind 10) keep their digests.
//
// Storage note: `DataKey` only gained variants at the end, so existing
// balances, nonces and configuration keep their encodings. Proposal structs
// gained trailing fields, so cancel any active proposal before upgrading a
// live contract; otherwise its stored bytes will not decode.
//
// Compliance note (security-hardening 14.4 / 14.5): this revision adds
// `get_compliance_registry`, `get_min_compliance_level` and the
// `propose/approve/execute/cancel_compliance_registry` family. `transfer`,
// `transfer_from`, `burn`, `burn_from`, `user_mint` and `user_mint_with_token`
// now consult the stored Compliant-ID registry and deny the action when it is
// unset, paused, unreachable or reports the address as non-compliant. The two
// M-of-N recovery actions are deliberately exempt: they are the emergency path
// that must keep working when the registry itself is paused or unreachable, and
// they already require the committee threshold. A live contract upgraded to
// this revision has no registry yet, so every ordinary movement fails closed
// until the committee executes a registry proposal: deploy the new
// Compliant-ID, then propose, approve and execute the change before resuming
// movement.

fn check_nonnegative_amount(amount: i128) {
    if amount < 0 {
        panic!("negative amount is not allowed");
    }
}

fn check_positive_amount(amount: i128) {
    check_nonnegative_amount(amount);
    if amount == 0 {
        panic!("amount must be positive");
    }
}

fn check_positive_total(total_payment: i128) {
    if total_payment <= 0 {
        panic!("total payment must be positive");
    }
}

fn check_quote_not_expired(env: &Env, expires_at: u64) {
    if env.ledger().timestamp() > expires_at {
        panic!("quote expired");
    }
}

/// Reject an issuance that would exceed `MAX_SUPPLY` before any side effect.
fn check_supply_capacity(env: &Env, amount: i128) {
    let supply = read_total_supply(env);
    match supply.checked_add(amount) {
        Some(new_supply) if new_supply <= MAX_SUPPLY => {}
        _ => panic!("maximum supply exceeded"),
    }
}

fn read_network_id(env: &Env) -> BytesN<32> {
    env.storage()
        .instance()
        .get(&DataKey::NetworkId)
        .unwrap_or_else(|| panic!("network id not configured"))
}

fn read_nonce(env: &Env, caller: &Address) -> u64 {
    env.storage()
        .persistent()
        .get(&DataKey::Nonce(caller.clone()))
        .unwrap_or(0u64)
}

fn write_nonce(env: &Env, caller: &Address, nonce: u64) {
    let key = DataKey::Nonce(caller.clone());
    env.storage().persistent().set(&key, &nonce);
    // The nonce is the replay guard for a signed mint. Keep it alive for the
    // quote validity window plus the operational window, so an archived and
    // restored entry can never let a consumed nonce be replayed (decision 42).
    env.storage()
        .persistent()
        .extend_ttl(&key, NONCE_LIFETIME_THRESHOLD, NONCE_BUMP_AMOUNT);
}

fn read_payment_balance(env: &Env, payment_token: &Address, account: &Address) -> i128 {
    env.invoke_contract::<i128>(
        payment_token,
        &Symbol::new(env, "balance"),
        Vec::from_array(env, [account.into_val(env)]),
    )
}

fn check_not_paused(e: &Env) {
    let paused: bool = e
        .storage()
        .instance()
        .get(&DataKey::Paused)
        .unwrap_or(false);
    if paused {
        panic!("contract is paused");
    }
}

fn check_no_duplicate_admins(admins: &Vec<Address>) {
    for i in 0..admins.len() {
        let a = admins.get(i).unwrap();
        for j in (i + 1)..admins.len() {
            if a == admins.get(j).unwrap() {
                panic!("duplicate admin address");
            }
        }
    }
}

#[contractimpl]
impl LunarxyToken {
    // ============================================================
    // Constructor
    // ============================================================

    pub fn __constructor(
        env: Env,
        admins: Vec<Address>,
        threshold: u32,
        name: String,
        symbol: String,
        network_id: BytesN<32>,
        compliance_registry: Address,
        signer_key: BytesN<32>,
        payment_tokens: Vec<Address>,
    ) {
        if threshold < 1 {
            panic!("threshold must be at least 1");
        }
        if threshold > admins.len() {
            panic!("threshold cannot exceed admin count");
        }

        check_no_duplicate_admins(&admins);
        check_admin_set_bounds(admins.len());

        // Validate every configuration value before writing anything, so a bad
        // deployment leaves no half-configured contract behind.
        if compliance_registry == env.current_contract_address() {
            panic!("compliance registry cannot be the token contract");
        }
        signer::validate_signer_key(&signer_key);
        payment::validate_payment_tokens(&env, &payment_tokens);

        admin::write_admins(&env, &admins);
        admin::write_threshold(&env, threshold);
        write_metadata(&env, 0, name, symbol);
        env.storage().instance().set(&DataKey::Paused, &false);
        env.storage().instance().set(&DataKey::Version, &1u32);
        env.storage().instance().set(&DataKey::TotalSupply, &0i128);
        env.storage()
            .instance()
            .set(&DataKey::NetworkId, &network_id);
        env.storage()
            .instance()
            .set(&DataKey::GovernanceEpoch, &1u32);

        // A new token is usable immediately: the registry it consults, the
        // signer key that authorizes mints and the payment-token allowlist are
        // set here instead of waiting for a proposal and the 72 h timelock.
        compliance::write_registry(&env, &compliance_registry);
        env.storage()
            .instance()
            .set(&DataKey::SignerKey, &signer_key);
        payment::write_payment_tokens(&env, &payment_tokens);

        // Start the instance clock at the bump amount, so governance and
        // configuration entries are not immediately close to archival.
        extend_instance_ttl(&env);
    }

    // ============================================================
    // Token View Functions
    // ============================================================

    pub fn balance(env: Env, account: Address) -> i128 {
        extend_instance_ttl(&env);
        read_balance(&env, &account)
    }

    pub fn total_supply(env: Env) -> i128 {
        extend_instance_ttl(&env);
        read_total_supply(&env)
    }

    pub fn decimals(env: Env) -> u32 {
        extend_instance_ttl(&env);
        read_decimal(&env)
    }

    pub fn name(env: Env) -> String {
        extend_instance_ttl(&env);
        read_name(&env)
    }

    pub fn symbol(env: Env) -> String {
        extend_instance_ttl(&env);
        read_symbol(&env)
    }

    pub fn allowance(env: Env, from: Address, spender: Address) -> i128 {
        extend_instance_ttl(&env);
        read_allowance(&env, &from, &spender).amount
    }

    pub fn version(env: Env) -> u32 {
        env.storage().instance().get(&DataKey::Version).unwrap_or(1)
    }

    /// The network binding stored at construction (SHA-256 of the passphrase).
    pub fn get_network_id(env: Env) -> BytesN<32> {
        extend_instance_ttl(&env);
        read_network_id(&env)
    }

    // ============================================================
    // Token Operations
    // ============================================================

    // There is deliberately no administrator-only mint. `require_admin`
    // ignores the M-of-N threshold, so exposing it would let one compromised
    // key inflate supply. Every issuance goes through `user_mint` or
    // `user_mint_with_token`, both of which enforce `MAX_SUPPLY`.

    /// Burn tokens from caller's own balance.
    ///
    /// Blocked by the global pause: a burn while paused has to go through the
    /// M-of-N `propose_recovery_burn` / `execute_recovery` path instead. The
    /// holder must be compliant in the stored registry (security-hardening
    /// 14.4): a burn removes a holder position like any other movement, so a
    /// revoked or suspended holder cannot destroy tokens through this path.
    pub fn burn(env: Env, from: Address, amount: i128) {
        from.require_auth();
        check_not_paused(&env);
        check_nonnegative_amount(amount);
        check_not_frozen(&env, &from);
        extend_instance_ttl(&env);
        compliance::require_compliant(&env, &from);

        spend_balance(&env, &from, amount);
        decrease_total_supply(&env, amount);

        event::burn(&env, &from, amount);
    }

    /// Burn tokens from another account using allowance. Blocked when paused.
    ///
    /// The account whose balance is burned (`from`) must be compliant, exactly
    /// as in `burn`. The spender is only an authorized caller, so it is not a
    /// holder position and is not validated against the registry.
    pub fn burn_from(env: Env, spender: Address, from: Address, amount: i128) {
        spender.require_auth();
        check_not_paused(&env);
        check_nonnegative_amount(amount);
        check_not_frozen(&env, &from);
        extend_instance_ttl(&env);
        compliance::require_compliant(&env, &from);

        spend_allowance(&env, &from, &spender, amount);
        spend_balance(&env, &from, amount);
        decrease_total_supply(&env, amount);

        event::burn(&env, &from, amount);
    }

    /// Transfer tokens between accounts. Blocked when paused or accounts frozen.
    ///
    /// Both sides must be compliant in the registry stored on this contract
    /// (security-hardening 14.4): the sender is losing a holder position and the
    /// recipient is gaining one.
    pub fn transfer(env: Env, from: Address, to: Address, amount: i128) {
        from.require_auth();
        check_not_paused(&env);
        check_nonnegative_amount(amount);
        check_not_frozen(&env, &from);
        check_not_frozen(&env, &to);
        extend_instance_ttl(&env);
        compliance::require_compliant(&env, &from);
        compliance::require_compliant(&env, &to);

        spend_balance(&env, &from, amount);
        receive_balance(&env, &to, amount);

        event::transfer(&env, &from, &to, amount);
    }

    /// Transfer tokens using allowance. Blocked when paused or accounts frozen.
    ///
    /// Both sides are validated against the compliance registry, exactly as in
    /// `transfer`.
    pub fn transfer_from(env: Env, spender: Address, from: Address, to: Address, amount: i128) {
        spender.require_auth();
        check_not_paused(&env);
        check_nonnegative_amount(amount);
        check_not_frozen(&env, &from);
        check_not_frozen(&env, &to);
        extend_instance_ttl(&env);
        compliance::require_compliant(&env, &from);
        compliance::require_compliant(&env, &to);

        spend_allowance(&env, &from, &spender, amount);
        spend_balance(&env, &from, amount);
        receive_balance(&env, &to, amount);

        event::transfer(&env, &from, &to, amount);
    }

    /// Approve a spender to use tokens on behalf of the owner. Blocked when
    /// paused, so a pause cannot be worked around by pre-authorizing a spender.
    pub fn approve(
        env: Env,
        from: Address,
        spender: Address,
        amount: i128,
        expiration_ledger: u32,
    ) {
        from.require_auth();
        check_not_paused(&env);
        check_nonnegative_amount(amount);
        check_not_frozen(&env, &from);
        extend_instance_ttl(&env);

        write_allowance(&env, &from, &spender, amount, expiration_ledger);

        event::approve(&env, &from, &spender, amount, expiration_ledger);
    }

    // ============================================================
    // Pause / Unpause
    // ============================================================

    /// Pause the contract. Any single admin can pause (emergency).
    pub fn pause(env: Env, admin: Address) {
        admin.require_auth();
        require_admin(&env, &admin);
        extend_instance_ttl(&env);

        env.storage().instance().set(&DataKey::Paused, &true);

        event::paused(&env, &admin);
    }

    /// Propose unpause (requires multi-sig).
    pub fn propose_unpause(env: Env, proposer: Address) {
        admin::propose_unpause(&env, &proposer);
    }

    /// Approve an unpause proposal, bound to the reviewed proposal digest.
    pub fn approve_unpause(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        admin::approve_unpause_proposal(&env, &approver, &proposal_hash);
    }

    /// Cancel an unpause proposal.
    pub fn cancel_unpause(env: Env, caller: Address) {
        admin::cancel_unpause_proposal(&env, &caller);
    }

    /// Check if contract is paused.
    pub fn is_paused(env: Env) -> bool {
        env.storage()
            .instance()
            .get(&DataKey::Paused)
            .unwrap_or(false)
    }

    /// Get the current unpause proposal, if any.
    pub fn get_unpause_proposal(env: Env) -> Option<UnpauseProposal> {
        admin::get_unpause_proposal(&env)
    }
    /// Digest of the active unpause proposal, if any.
    pub fn get_unpause_proposal_hash(env: Env) -> Option<BytesN<32>> {
        admin::get_unpause_proposal(&env).map(|_| governance::unpause_proposal_hash(&env))
    }

    // ============================================================
    // Multi-Sig: Upgrade
    // ============================================================

    /// Propose a contract upgrade (multi-sig required).
    pub fn propose_upgrade(env: Env, proposer: Address, new_wasm_hash: BytesN<32>) {
        upgrade::propose_upgrade(&env, &proposer, &new_wasm_hash);
    }

    /// Approve a pending upgrade proposal, bound to the reviewed proposal digest.
    pub fn approve_upgrade(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        upgrade::approve_upgrade(&env, &approver, &proposal_hash);
    }

    /// Execute an approved upgrade inside its `[execute_after, expires_at]`
    /// window. Revalidates the committee, threshold, digest and preconditions.
    pub fn execute_upgrade(env: Env, caller: Address, proposal_hash: BytesN<32>) {
        upgrade::execute_upgrade(&env, &caller, &proposal_hash);
    }

    /// Cancel a pending upgrade proposal (only the proposer).
    pub fn cancel_upgrade(env: Env, caller: Address) {
        upgrade::cancel_upgrade(&env, &caller);
    }

    /// Get the current upgrade proposal, if any.
    pub fn get_upgrade_proposal(env: Env) -> Option<UpgradeProposal> {
        upgrade::get_upgrade_proposal(&env)
    }
    /// Digest of the active upgrade proposal, if any.
    pub fn get_upgrade_proposal_hash(env: Env) -> Option<BytesN<32>> {
        upgrade::get_upgrade_proposal(&env).map(|p| governance::upgrade_proposal_hash(&env, &p))
    }

    /// Delay between proposal and execution for upgrades and signer rotations.
    pub fn get_governance_timelock(env: Env) -> u64 {
        extend_instance_ttl(&env);
        read_governance_timelock(&env)
    }

    /// WASM hash recorded by the most recent successful upgrade, if any.
    pub fn get_last_executed_wasm_hash(env: Env) -> Option<BytesN<32>> {
        extend_instance_ttl(&env);
        read_last_executed_wasm_hash(&env)
    }

    /// Called after an upgrade to migrate data if needed.
    pub fn handle_upgrade(env: Env, admin: Address) {
        admin.require_auth();
        require_admin(&env, &admin);
        extend_instance_ttl(&env);
        // Future versions can add migration logic here.
    }

    // ============================================================
    // User Mint (signature-based)
    // ============================================================

    /// Propose replacing the Ed25519 public key of the trusted mint signer.
    /// Requires M-of-N approval and a timelock before it executes.
    pub fn propose_signer_rotation(env: Env, proposer: Address, new_signer: BytesN<32>) {
        signer::propose_signer_rotation(&env, &proposer, &new_signer);
    }

    /// Approve a pending signer rotation, bound to the reviewed digest.
    pub fn approve_signer_rotation(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        signer::approve_signer_rotation(&env, &approver, &proposal_hash);
    }

    /// Execute an approved signer rotation inside its window.
    pub fn execute_signer_rotation(env: Env, caller: Address, proposal_hash: BytesN<32>) {
        signer::execute_signer_rotation(&env, &caller, &proposal_hash);
    }

    /// Cancel a pending signer rotation (only the proposer).
    pub fn cancel_signer_rotation(env: Env, caller: Address) {
        signer::cancel_signer_rotation(&env, &caller);
    }

    /// Get the current signer rotation proposal, if any.
    pub fn get_signer_rotation_proposal(env: Env) -> Option<SignerRotationProposal> {
        signer::get_signer_rotation_proposal(&env)
    }

    /// Digest of the active signer rotation proposal, if any.
    pub fn get_signer_rotation_hash(env: Env) -> Option<BytesN<32>> {
        signer::get_signer_rotation_proposal(&env)
            .map(|p| governance::signer_rotation_proposal_hash(&env, &p))
    }

    /// Get the configured signer key, if any.
    pub fn get_signer_key(env: Env) -> Option<BytesN<32>> {
        extend_instance_ttl(&env);
        signer::read_signer_key(&env)
    }

    /// Get the current nonce for a wallet address.
    pub fn get_nonce(env: Env, account: Address) -> u64 {
        extend_instance_ttl(&env);
        env.storage()
            .persistent()
            .get(&DataKey::Nonce(account))
            .unwrap_or(0u64)
    }

    /// Mint tokens to the caller using a backend-issued signature.
    ///
    /// The signed message is the versioned v2 preimage (see
    /// `crate::preimage`): it binds the caller, this contract, the stored
    /// network id, this function's tag, `amount`, `total_payment`, `quote_id`,
    /// `nonce` and `expires_at`, so a signature cannot be replayed outside the
    /// context it was issued for.
    ///
    /// The `nonce` must equal the caller's current on-chain nonce; it is
    /// incremented after a successful verification and before any external
    /// call to prevent replay.
    #[allow(clippy::too_many_arguments)]
    pub fn user_mint(
        env: Env,
        caller: Address,
        amount: i128,
        total_payment: i128,
        quote_id: BytesN<16>,
        nonce: u64,
        expires_at: u64,
        signature: BytesN<64>,
    ) {
        caller.require_auth();
        check_not_paused(&env);
        check_positive_amount(amount);
        check_positive_total(total_payment);
        check_not_frozen(&env, &caller);
        // The mint has no recipient parameter: the caller is the address that
        // receives the new holder position.
        compliance::require_compliant(&env, &caller);
        check_supply_capacity(&env, amount);
        extend_instance_ttl(&env);

        let signer_key = signer::require_signer_key(&env);
        let stored_nonce = read_nonce(&env, &caller);
        if nonce != stored_nonce {
            panic!("invalid nonce");
        }
        check_quote_not_expired(&env, expires_at);

        let mint = MintPreimageV2 {
            network_id: read_network_id(&env),
            contract_id: preimage::address_key(&env, &env.current_contract_address()),
            caller: preimage::address_key(&env, &caller),
            function: MintFunction::UserMint,
            amount,
            total_payment,
            quote_id: quote_id.clone(),
            nonce,
            expires_at,
            payment_token: None,
            treasury: None,
        };
        preimage::verify_mint_signature(&env, &signer_key, &mint, &signature);

        // Advance the nonce before any external interaction.
        write_nonce(&env, &caller, stored_nonce + 1);

        receive_balance(&env, &caller, amount);
        increase_total_supply(&env, amount);

        event::user_mint(&env, &caller, amount, total_payment, &quote_id, nonce);
    }

    /// Mint tokens to the caller using a backend-issued signature, paying with
    /// an external fungible token (any SEP-41 / Stellar Asset Contract) that is
    /// on the on-chain payment-token allowlist.
    ///
    /// Before calling this method the caller MUST have called
    /// `approve(caller, this_contract, total_payment, expiration_ledger)` on the
    /// `payment_token` contract so that this contract can pull the funds.
    ///
    /// Payment moves directly from the caller to `treasury`; this contract
    /// never holds purchase payments. The treasury balance is measured before
    /// and after the transfer and must increase by exactly `total_payment`, so
    /// a fee-on-transfer, rebasing or otherwise misbehaving token fails the
    /// mint instead of under- or over-crediting the purchase.
    #[allow(clippy::too_many_arguments)]
    pub fn user_mint_with_token(
        env: Env,
        caller: Address,
        amount: i128,
        payment_token: Address,
        treasury: Address,
        total_payment: i128,
        quote_id: BytesN<16>,
        nonce: u64,
        expires_at: u64,
        signature: BytesN<64>,
    ) {
        caller.require_auth();
        check_not_paused(&env);
        check_positive_amount(amount);
        check_positive_total(total_payment);
        check_not_frozen(&env, &caller);
        // The mint has no recipient parameter: the caller is the address that
        // receives the new holder position.
        compliance::require_compliant(&env, &caller);
        check_supply_capacity(&env, amount);
        extend_instance_ttl(&env);

        // The token contract must never accumulate purchase payments.
        if treasury == env.current_contract_address() {
            panic!("treasury cannot be the token contract");
        }

        let signer_key = signer::require_signer_key(&env);
        let stored_nonce = read_nonce(&env, &caller);
        if nonce != stored_nonce {
            panic!("invalid nonce");
        }
        check_quote_not_expired(&env, expires_at);

        let mint = MintPreimageV2 {
            network_id: read_network_id(&env),
            contract_id: preimage::address_key(&env, &env.current_contract_address()),
            caller: preimage::address_key(&env, &caller),
            function: MintFunction::UserMintWithToken,
            amount,
            total_payment,
            quote_id: quote_id.clone(),
            nonce,
            expires_at,
            payment_token: Some(preimage::address_key(&env, &payment_token)),
            treasury: Some(preimage::address_key(&env, &treasury)),
        };
        preimage::verify_mint_signature(&env, &signer_key, &mint, &signature);

        // Reject unlisted tokens before touching the payment contract.
        payment::require_allowed_payment_token(&env, &payment_token);

        // Advance the nonce before the external call.
        write_nonce(&env, &caller, stored_nonce + 1);

        // Pay the treasury named in the quote, then require the exact delta.
        let treasury_before = read_payment_balance(&env, &payment_token, &treasury);
        env.invoke_contract::<()>(
            &payment_token,
            &Symbol::new(&env, "transfer_from"),
            Vec::from_array(
                &env,
                [
                    env.current_contract_address().into_val(&env),
                    caller.clone().into_val(&env),
                    treasury.clone().into_val(&env),
                    total_payment.into_val(&env),
                ],
            ),
        );
        let treasury_after = read_payment_balance(&env, &payment_token, &treasury);
        let received = treasury_after
            .checked_sub(treasury_before)
            .unwrap_or_else(|| panic!("payment balance decreased"));
        if received != total_payment {
            panic!("payment amount does not match total payment");
        }

        receive_balance(&env, &caller, amount);
        increase_total_supply(&env, amount);

        event::user_mint_with_token(
            &env,
            &caller,
            amount,
            total_payment,
            &payment_token,
            &treasury,
            &quote_id,
            nonce,
        );
    }

    // ============================================================
    // Payment Token Allowlist (M-of-N)
    // ============================================================

    /// Propose allowing a payment token (multi-sig required).
    pub fn propose_add_payment_token(env: Env, proposer: Address, token: Address) {
        payment::propose_add_payment_token(&env, &proposer, &token);
    }

    /// Propose removing a payment token (multi-sig required).
    pub fn propose_remove_payment_token(env: Env, proposer: Address, token: Address) {
        payment::propose_remove_payment_token(&env, &proposer, &token);
    }

    /// Approve a pending payment-token proposal, bound to the reviewed digest.
    pub fn approve_payment_token_proposal(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        payment::approve_payment_token_proposal(&env, &approver, &proposal_hash);
    }

    /// Cancel a pending payment-token proposal (only the proposer).
    pub fn cancel_payment_token_proposal(env: Env, caller: Address) {
        payment::cancel_payment_token_proposal(&env, &caller);
    }

    /// Get the current payment-token proposal, if any.
    pub fn get_payment_token_proposal(env: Env) -> Option<PaymentTokenProposal> {
        payment::get_payment_token_proposal(&env)
    }
    /// Digest of the active payment-token proposal, if any.
    pub fn get_payment_token_proposal_hash(env: Env) -> Option<BytesN<32>> {
        payment::get_payment_token_proposal(&env)
            .map(|p| governance::payment_token_proposal_hash(&env, &p))
    }

    /// Get the current payment-token allowlist.
    pub fn get_payment_tokens(env: Env) -> Vec<Address> {
        extend_instance_ttl(&env);
        payment::read_payment_tokens(&env)
    }

    // ============================================================
    // Compliance Registry (M-of-N)
    // ============================================================
    //
    // The registry address is what makes `transfer` / `transfer_from` and every
    // mint fail closed (14.4). Replacing it is therefore as sensitive as the
    // signer key, and only an M-of-N proposal can do it (14.5): one
    // administrator can propose, but the change needs the configured threshold
    // and the 72 h review window, and it lands only when an administrator calls
    // `execute_compliance_registry`. It emits `ComplianceRegistryChanged` with
    // the old and new addresses.

    /// The Compliant-ID registry this token consults, if configured.
    pub fn get_compliance_registry(env: Env) -> Option<Address> {
        extend_instance_ttl(&env);
        compliance::read_registry(&env)
    }

    /// The compliance level `transfer`, `transfer_from` and the mint paths
    /// require (`is_compliant(account, level)`).
    pub fn get_min_compliance_level(env: Env) -> u32 {
        extend_instance_ttl(&env);
        compliance::MIN_COMPLIANCE_LEVEL
    }

    /// Propose replacing the registry address (multi-sig required).
    pub fn propose_compliance_registry(env: Env, proposer: Address, new_registry: Address) {
        compliance::propose_registry_change(&env, &proposer, &new_registry);
    }

    /// Approve a pending registry change, bound to the reviewed digest.
    pub fn approve_compliance_registry(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        compliance::approve_registry_change(&env, &approver, &proposal_hash);
    }

    /// Execute an approved registry change inside its `[execute_after,
    /// expires_at]` window. Reaching the threshold no longer applies it.
    pub fn execute_compliance_registry(env: Env, caller: Address, proposal_hash: BytesN<32>) {
        compliance::execute_registry_change(&env, &caller, &proposal_hash);
    }

    /// Cancel a pending registry change (only the proposer).
    pub fn cancel_compliance_registry(env: Env, caller: Address) {
        compliance::cancel_registry_change(&env, &caller);
    }

    /// Get the current registry change proposal, if any.
    pub fn get_compliance_proposal(env: Env) -> Option<ComplianceRegistryProposal> {
        compliance::get_registry_proposal(&env)
    }

    /// Digest of the active registry change proposal, if any.
    pub fn get_compliance_proposal_hash(env: Env) -> Option<BytesN<32>> {
        compliance::get_registry_proposal(&env)
            .map(|p| governance::compliance_registry_proposal_hash(&env, &p))
    }

    // ============================================================
    // Multi-Sig: Admin Management
    // ============================================================

    /// Propose adding a new admin (multi-sig required).
    pub fn propose_add_admin(env: Env, proposer: Address, new_admin: Address) {
        admin::propose_add_admin_with_target(&env, &proposer, &new_admin);
    }

    /// Propose removing an admin (multi-sig required).
    pub fn propose_remove_admin(env: Env, proposer: Address, admin_to_remove: Address) {
        admin::propose_remove_admin_with_target(&env, &proposer, &admin_to_remove);
    }

    /// Approve a pending admin proposal, bound to the reviewed proposal digest.
    pub fn approve_admin_proposal(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        admin::approve_admin_proposal(&env, &approver, &proposal_hash);
    }

    /// Cancel a pending admin proposal (only the proposer).
    pub fn cancel_admin_proposal(env: Env, caller: Address) {
        admin::cancel_admin_proposal(&env, &caller);
    }

    /// Get the current admin proposal, if any.
    pub fn get_admin_proposal(env: Env) -> Option<AdminProposal> {
        admin::get_admin_proposal(&env)
    }
    /// Digest of the active admin proposal, if any.
    pub fn get_admin_proposal_hash(env: Env) -> Option<BytesN<32>> {
        admin::get_admin_proposal(&env).map(|p| governance::admin_proposal_hash(&env, &p))
    }

    /// Get all admins.
    pub fn get_admins(env: Env) -> Vec<Address> {
        admin::read_admins(&env)
    }

    /// Get the current threshold.
    pub fn get_threshold(env: Env) -> u32 {
        admin::read_threshold(&env)
    }

    // ============================================================
    // Multi-Sig: Threshold Change
    // ============================================================

    /// Propose changing the approval threshold (multi-sig required).
    pub fn propose_change_threshold(env: Env, proposer: Address, new_threshold: u32) {
        admin::propose_change_threshold(&env, &proposer, new_threshold);
    }

    /// Approve a pending threshold change proposal, bound to the reviewed digest.
    pub fn approve_threshold_proposal(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        admin::approve_threshold_proposal(&env, &approver, &proposal_hash);
    }

    /// Cancel a pending threshold change proposal (only the proposer).
    pub fn cancel_threshold_proposal(env: Env, caller: Address) {
        admin::cancel_threshold_proposal(&env, &caller);
    }

    /// Get the current threshold proposal, if any.
    pub fn get_threshold_proposal(env: Env) -> Option<ThresholdProposal> {
        admin::get_threshold_proposal(&env)
    }
    /// Digest of the active threshold-change proposal, if any.
    pub fn get_threshold_proposal_hash(env: Env) -> Option<BytesN<32>> {
        admin::get_threshold_proposal(&env).map(|p| governance::threshold_proposal_hash(&env, &p))
    }

    // ============================================================
    // Multi-Sig: Freeze / Unfreeze
    // ============================================================

    /// Propose freezing an account (multi-sig required).
    pub fn propose_freeze(env: Env, proposer: Address, target: Address) {
        freeze::propose_freeze(&env, &proposer, &target);
    }

    /// Propose unfreezing an account (multi-sig required).
    pub fn propose_unfreeze(env: Env, proposer: Address, target: Address) {
        freeze::propose_unfreeze(&env, &proposer, &target);
    }

    /// Approve a pending freeze/unfreeze proposal.
    pub fn approve_freeze_proposal(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        freeze::approve_freeze_proposal(&env, &approver, &proposal_hash);
    }

    /// Cancel a pending freeze/unfreeze proposal (only the proposer).
    pub fn cancel_freeze_proposal(env: Env, caller: Address) {
        freeze::cancel_freeze_proposal(&env, &caller);
    }

    /// Check if an account is frozen.
    pub fn is_frozen(env: Env, account: Address) -> bool {
        extend_instance_ttl(&env);
        read_frozen(&env, &account)
    }

    /// Get the current freeze proposal, if any.
    pub fn get_freeze_proposal(env: Env) -> Option<FreezeProposal> {
        freeze::get_freeze_proposal(&env)
    }
    /// Digest of the active freeze/unfreeze proposal, if any.
    pub fn get_freeze_proposal_hash(env: Env) -> Option<BytesN<32>> {
        freeze::get_freeze_proposal(&env).map(|p| governance::freeze_proposal_hash(&env, &p))
    }

    // ============================================================
    // Multi-Sig: Seizure (Embargo)
    // ============================================================

    /// Propose seizing tokens from a frozen account (multi-sig required).
    pub fn propose_seizure(
        env: Env,
        proposer: Address,
        target: Address,
        destination: Address,
        amount: i128,
    ) {
        seizure::propose_seizure(&env, &proposer, &target, &destination, amount);
    }

    /// Approve a pending seizure proposal, bound to the reviewed proposal digest.
    pub fn approve_seizure(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        seizure::approve_seizure(&env, &approver, &proposal_hash);
    }

    /// Cancel a pending seizure proposal (only the proposer).
    pub fn cancel_seizure(env: Env, caller: Address) {
        seizure::cancel_seizure(&env, &caller);
    }

    /// Get the current seizure proposal, if any.
    pub fn get_seizure_proposal(env: Env) -> Option<SeizureProposal> {
        seizure::get_seizure_proposal(&env)
    }
    /// Digest of the active seizure proposal, if any.
    pub fn get_seizure_proposal_hash(env: Env) -> Option<BytesN<32>> {
        seizure::get_seizure_proposal(&env).map(|p| governance::seizure_proposal_hash(&env, &p))
    }

    // ============================================================
    // Multi-Sig: Recovery (burn during pause, sweep residue)
    // ============================================================
    //
    // These are the only value-moving entry points available while the token is
    // paused. They need the full threshold, a review window and an explicit
    // execution call, so the emergency pause stays immediate while a value move
    // still cannot happen without the committee.

    /// Propose burning `amount` from `target`'s balance. Available while the
    /// token is paused.
    pub fn propose_recovery_burn(env: Env, proposer: Address, target: Address, amount: i128) {
        recovery::propose_recovery_burn(&env, &proposer, &target, amount);
    }

    /// Propose sweeping `amount` of this token held by the contract itself to
    /// `destination`, for residue accidentally sent to the token address.
    pub fn propose_sweep(env: Env, proposer: Address, destination: Address, amount: i128) {
        recovery::propose_sweep(&env, &proposer, &destination, amount);
    }

    /// Approve a pending recovery proposal, bound to the reviewed digest.
    pub fn approve_recovery(env: Env, approver: Address, proposal_hash: BytesN<32>) {
        recovery::approve_recovery(&env, &approver, &proposal_hash);
    }

    /// Execute an approved recovery action inside its `[execute_after,
    /// expires_at]` window. Refused while another recovery execution holds the
    /// reentrancy guard.
    pub fn execute_recovery(env: Env, caller: Address, proposal_hash: BytesN<32>) {
        recovery::execute_recovery(&env, &caller, &proposal_hash);
    }

    /// Cancel a pending recovery proposal (only the proposer).
    pub fn cancel_recovery(env: Env, caller: Address) {
        recovery::cancel_recovery(&env, &caller);
    }

    /// Get the current recovery proposal, if any.
    pub fn get_recovery_proposal(env: Env) -> Option<RecoveryProposal> {
        recovery::get_recovery_proposal(&env)
    }

    /// Digest of the active recovery proposal, if any.
    pub fn get_recovery_proposal_hash(env: Env) -> Option<BytesN<32>> {
        recovery::get_recovery_proposal(&env).map(|p| governance::recovery_proposal_hash(&env, &p))
    }
}

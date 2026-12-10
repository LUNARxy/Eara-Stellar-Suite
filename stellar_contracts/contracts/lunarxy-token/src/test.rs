#![cfg(test)]

use soroban_sdk::{
    testutils::storage::{Instance as _, Persistent as _},
    testutils::Address as _,
    testutils::Events as _,
    testutils::Ledger as _,
    vec, Address, Env, Event, IntoVal, String, Symbol,
};

use crate::contract::{LunarxyToken, LunarxyTokenClient};
use crate::governance;
use crate::storage_types::{
    AdminAction, DataKey, FreezeAction, PaymentTokenAction, RecoveryKind, SignerRotationProposal,
    MAX_SUPPLY, NONCE_BUMP_AMOUNT, OPERATIONAL_WINDOW_LEDGERS, PROPOSAL_VALIDITY,
    QUOTE_VALIDITY_LEDGERS,
};

// ============================================================
// Helpers
// ============================================================

/// Seed of the signer key the constructor installs on a test token. It is a
/// real Ed25519 key so it passes the D-09 validation the constructor applies.
const DEFAULT_SIGNER_SEED: [u8; 32] = [0x51; 32];

fn default_signer_key(env: &Env) -> BytesN<32> {
    let signing_key = SigningKey::from_bytes(&DEFAULT_SIGNER_SEED);
    BytesN::from_array(env, &signing_key.verifying_key().to_bytes())
}

/// Register a `LunarxyToken` with the full constructor, so a test can choose
/// the compliance registry, the signer key and the initial allowlist.
fn register_token<'a>(
    env: &'a Env,
    admins: soroban_sdk::Vec<Address>,
    threshold: u32,
    compliance_registry: &Address,
    signer_key: &BytesN<32>,
    payment_tokens: soroban_sdk::Vec<Address>,
) -> LunarxyTokenClient<'a> {
    let contract_id = env.register(
        LunarxyToken,
        (
            admins,
            threshold,
            String::from_str(env, "LUNARXY"),
            String::from_str(env, "LUNARXY"),
            test_network_id(env),
            compliance_registry.clone(),
            signer_key.clone(),
            payment_tokens,
        ),
    );
    LunarxyTokenClient::new(env, &contract_id)
}

fn create_token<'a>(env: &'a Env) -> (LunarxyTokenClient<'a>, [Address; 5]) {
    let admins = [
        Address::generate(env),
        Address::generate(env),
        Address::generate(env),
        Address::generate(env),
        Address::generate(env),
    ];

    let admin_vec = vec![
        env,
        admins[0].clone(),
        admins[1].clone(),
        admins[2].clone(),
        admins[3].clone(),
        admins[4].clone(),
    ];

    let registry_id = env.register(MockComplianceRegistry, (true,));
    let client = register_token(
        env,
        admin_vec,
        3,
        &registry_id,
        &default_signer_key(env),
        soroban_sdk::Vec::new(env),
    );
    (client, admins)
}

// ============================================================
// Test-only balance seeding
//
// There is no administrator mint in the contract, so fixtures that only need
// tokens in circulation write balances directly into the contract's storage.
// This is test code: it never exists in the deployed WASM.
// ============================================================

fn seed_balance(env: &Env, contract: &Address, to: &Address, amount: i128) {
    env.as_contract(contract, || {
        crate::balance::receive_balance(env, to, amount);
        crate::balance::increase_total_supply(env, amount);
    });
}

trait TestMint {
    fn mint(&self, _admin: &Address, to: &Address, amount: &i128);
}

impl<'a> TestMint for LunarxyTokenClient<'a> {
    fn mint(&self, _admin: &Address, to: &Address, amount: &i128) {
        seed_balance(&self.env, &self.address, to, *amount);
    }
}

// ============================================================
// Compliance registry fixture
//
// `transfer`, `transfer_from` and every mint consult the stored Compliant-ID
// registry (14.4), so a fixture that only cares about balances still needs a
// registry that answers. This mock stands in for `compliant-id` and lets a test
// flip an address between compliant and non-compliant, pause the registry or
// simulate an unreachable one. `create_token` passes it to the constructor,
// exactly as a deployment does, so the token is immediately usable.
// ============================================================

#[soroban_sdk::contract]
pub struct MockComplianceRegistry;

#[soroban_sdk::contracttype]
pub enum MockRegistryData {
    DefaultCompliant,
    Paused,
    Unreachable,
    Compliant(Address),
}

#[soroban_sdk::contractimpl]
impl MockComplianceRegistry {
    /// `default_compliant` lets a fixture treat everyone as compliant and opt
    /// individual addresses out; the real registry is default-deny.
    pub fn __constructor(env: Env, default_compliant: bool) {
        env.storage()
            .instance()
            .set(&MockRegistryData::DefaultCompliant, &default_compliant);
    }

    pub fn is_paused(env: Env) -> bool {
        env.storage()
            .instance()
            .get(&MockRegistryData::Paused)
            .unwrap_or(false)
    }

    pub fn is_compliant(env: Env, user: Address, _min_level: u32) -> bool {
        let unreachable: bool = env
            .storage()
            .instance()
            .get(&MockRegistryData::Unreachable)
            .unwrap_or(false);
        if unreachable {
            panic!("registry unavailable");
        }
        if Self::is_paused(env.clone()) {
            return false;
        }
        let default: bool = env
            .storage()
            .instance()
            .get(&MockRegistryData::DefaultCompliant)
            .unwrap_or(false);
        env.storage()
            .persistent()
            .get(&MockRegistryData::Compliant(user))
            .unwrap_or(default)
    }

    pub fn set_compliant(env: Env, user: Address, compliant: bool) {
        let key = MockRegistryData::Compliant(user);
        env.storage().persistent().set(&key, &compliant);
    }

    pub fn set_paused(env: Env, paused: bool) {
        env.storage()
            .instance()
            .set(&MockRegistryData::Paused, &paused);
    }

    pub fn set_unreachable(env: Env, unreachable: bool) {
        env.storage()
            .instance()
            .set(&MockRegistryData::Unreachable, &unreachable);
    }
}

/// A registry shaped like the current `compliant-id`: `is_compliant` only, no
/// `is_paused`. It pins the compatibility assumption documented in
/// `crate::compliance`: a failed pause probe must not break compliance.
#[soroban_sdk::contract]
pub struct MockLegacyComplianceRegistry;

#[soroban_sdk::contractimpl]
impl MockLegacyComplianceRegistry {
    pub fn is_compliant(env: Env, user: Address, _min_level: u32) -> bool {
        env.storage()
            .persistent()
            .get(&MockRegistryData::Compliant(user))
            .unwrap_or(true)
    }

    pub fn set_compliant(env: Env, user: Address, compliant: bool) {
        let key = MockRegistryData::Compliant(user);
        env.storage().persistent().set(&key, &compliant);
    }
}

fn set_compliance_registry(env: &Env, client: &LunarxyTokenClient, registry: &Address) {
    env.as_contract(&client.address, || {
        env.storage()
            .instance()
            .set(&DataKey::ComplianceRegistry, registry);
    });
}

fn clear_compliance_registry(env: &Env, client: &LunarxyTokenClient) {
    env.as_contract(&client.address, || {
        env.storage()
            .instance()
            .remove(&DataKey::ComplianceRegistry);
    });
}

fn compliance_registry<'a>(
    env: &'a Env,
    client: &LunarxyTokenClient,
) -> MockComplianceRegistryClient<'a> {
    let address = env.as_contract(&client.address, || {
        env.storage()
            .instance()
            .get::<DataKey, Address>(&DataKey::ComplianceRegistry)
            .unwrap()
    });
    MockComplianceRegistryClient::new(env, &address)
}

fn set_governance_timelock(env: &Env, client: &LunarxyTokenClient, seconds: u64) {
    env.as_contract(&client.address, || {
        env.storage()
            .instance()
            .set(&DataKey::GovernanceTimelock, &seconds);
    });
}

// ============================================================
// Hash-bound approval helpers
// ============================================================
//
// Every `approve_*` entry point takes the digest of the proposal the approver
// reviewed. Tests read the current digest from the contract, which is exactly
// what the governance console does before signing.

fn approve_admin_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_admin_proposal_hash().unwrap();
    c.approve_admin_proposal(approver, &hash);
}

fn approve_threshold_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_threshold_proposal_hash().unwrap();
    c.approve_threshold_proposal(approver, &hash);
}

fn approve_unpause_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_unpause_proposal_hash().unwrap();
    c.approve_unpause(approver, &hash);
}

fn approve_upgrade_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_upgrade_proposal_hash().unwrap();
    c.approve_upgrade(approver, &hash);
}

fn approve_freeze_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_freeze_proposal_hash().unwrap();
    c.approve_freeze_proposal(approver, &hash);
}

fn approve_seizure_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_seizure_proposal_hash().unwrap();
    c.approve_seizure(approver, &hash);
}

fn approve_payment_token_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_payment_token_proposal_hash().unwrap();
    c.approve_payment_token_proposal(approver, &hash);
}

fn approve_signer_rotation_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_signer_rotation_hash().unwrap();
    c.approve_signer_rotation(approver, &hash);
}

fn approve_recovery_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_recovery_proposal_hash().unwrap();
    c.approve_recovery(approver, &hash);
}

fn approve_registry_signed(c: &LunarxyTokenClient, approver: &Address) {
    let hash = c.get_compliance_proposal_hash().unwrap();
    c.approve_compliance_registry(approver, &hash);
}

/// Move the ledger to the first second at which a proposal opened at timestamp
/// 0 is executable. Tests start at timestamp 0, so the default window is
/// `[DEFAULT_GOVERNANCE_TIMELOCK, PROPOSAL_VALIDITY]`.
fn advance_past_the_timelock(env: &Env) {
    env.ledger()
        .set_timestamp(crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK);
}

// ============================================================
// Constructor Tests
// ============================================================

#[test]
fn test_initialize() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);

    assert_eq!(client.name(), String::from_str(&env, "LUNARXY"));
    assert_eq!(client.symbol(), String::from_str(&env, "LUNARXY"));
    assert_eq!(client.decimals(), 0);
    assert_eq!(client.total_supply(), 0);
    assert_eq!(client.version(), 1);
    assert!(!client.is_paused());
}

#[test]
fn test_admins_initialized() {
    let env = Env::default();
    let (client, admins) = create_token(&env);

    let stored_admins = client.get_admins();
    assert_eq!(stored_admins.len(), 5);
    assert_eq!(client.get_threshold(), 3);

    for admin in &admins {
        assert!(stored_admins.contains(admin));
    }
}

#[test]
#[should_panic(expected = "minimum 3 admins required")]
fn test_constructor_too_few_admins() {
    let env = Env::default();
    let admins = vec![&env, Address::generate(&env), Address::generate(&env)];
    register_token(
        &env,
        admins,
        2u32,
        &Address::generate(&env),
        &default_signer_key(&env),
        soroban_sdk::Vec::new(&env),
    );
}

#[test]
#[should_panic(expected = "threshold cannot exceed admin count")]
fn test_constructor_threshold_exceeds_admins() {
    let env = Env::default();
    let admins = vec![
        &env,
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
    ];
    register_token(
        &env,
        admins,
        5u32,
        &Address::generate(&env),
        &default_signer_key(&env),
        soroban_sdk::Vec::new(&env),
    );
}

#[test]
#[should_panic(expected = "duplicate admin address")]
fn test_constructor_duplicate_admins() {
    let env = Env::default();
    let dup = Address::generate(&env);
    let admins = vec![&env, dup.clone(), dup.clone(), Address::generate(&env)];
    register_token(
        &env,
        admins,
        2u32,
        &Address::generate(&env),
        &default_signer_key(&env),
        soroban_sdk::Vec::new(&env),
    );
}

fn three_admins(env: &Env) -> soroban_sdk::Vec<Address> {
    vec![
        env,
        Address::generate(env),
        Address::generate(env),
        Address::generate(env),
    ]
}

/// A freshly constructed token is fully configured: registry, signer and
/// payment allowlist come from the constructor, so `user_mint_with_token`
/// works with no proposal and no timelock.
#[test]
fn test_constructor_configures_a_usable_token() {
    let env = Env::default();
    env.mock_all_auths();

    let registry = register_second_registry(&env);
    let signing_key = SigningKey::from_bytes(&[0x71; 32]);
    let signer_key = BytesN::from_array(&env, &signing_key.verifying_key().to_bytes());

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 500;
    let total_payment: i128 = 100;
    let payment_token = register_payment_token(&env, 0, 0, &caller, total_payment);
    let allowlist = vec![&env, payment_token.address.clone()];

    let client = register_token(
        &env,
        three_admins(&env),
        2u32,
        &registry.address,
        &signer_key,
        allowlist.clone(),
    );

    assert_eq!(
        client.get_compliance_registry(),
        Some(registry.address.clone())
    );
    assert_eq!(client.get_signer_key(), Some(signer_key.clone()));
    assert_eq!(client.get_payment_tokens(), allowlist);
    assert!(client.get_compliance_proposal().is_none());
    assert!(client.get_signer_rotation_proposal().is_none());
    assert!(client.get_payment_token_proposal().is_none());

    let quote_id = BytesN::from_array(&env, &[0x71; 16]);
    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &payment_token.address,
        &treasury,
    );
    client.user_mint_with_token(
        &caller,
        &amount,
        &payment_token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert_eq!(client.balance(&caller), amount);
    assert_eq!(payment_token.balance(&treasury), total_payment);
}

#[test]
#[should_panic(expected = "invalid signer key")]
fn test_constructor_rejects_invalid_signer_key() {
    let env = Env::default();
    register_token(
        &env,
        three_admins(&env),
        2u32,
        &Address::generate(&env),
        &BytesN::from_array(&env, &[0u8; 32]),
        soroban_sdk::Vec::new(&env),
    );
}

#[test]
#[should_panic(expected = "compliance registry cannot be the token contract")]
fn test_constructor_rejects_registry_as_self() {
    let env = Env::default();
    let contract_id = Address::generate(&env);
    env.register_at(
        &contract_id,
        LunarxyToken,
        (
            three_admins(&env),
            2u32,
            String::from_str(&env, "LUNARXY"),
            String::from_str(&env, "LUNARXY"),
            test_network_id(&env),
            contract_id.clone(),
            default_signer_key(&env),
            soroban_sdk::Vec::<Address>::new(&env),
        ),
    );
}

#[test]
#[should_panic(expected = "payment token cannot be the token contract")]
fn test_constructor_rejects_payment_token_as_self() {
    let env = Env::default();
    let contract_id = Address::generate(&env);
    env.register_at(
        &contract_id,
        LunarxyToken,
        (
            three_admins(&env),
            2u32,
            String::from_str(&env, "LUNARXY"),
            String::from_str(&env, "LUNARXY"),
            test_network_id(&env),
            Address::generate(&env),
            default_signer_key(&env),
            vec![&env, contract_id.clone()],
        ),
    );
}

#[test]
#[should_panic(expected = "duplicate payment token")]
fn test_constructor_rejects_duplicate_payment_tokens() {
    let env = Env::default();
    let token = Address::generate(&env);
    register_token(
        &env,
        three_admins(&env),
        2u32,
        &Address::generate(&env),
        &default_signer_key(&env),
        vec![&env, token.clone(), token],
    );
}

// ============================================================
// Mint Tests
// ============================================================

#[test]
fn test_admin_mint_unavailable() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);

    // The production contract has no administrator-only mint entry point: an
    // administrator calling `mint` directly is rejected by the host because
    // the function does not exist in the contract spec.
    let result = env.try_invoke_contract::<(), soroban_sdk::Error>(
        &client.address,
        &Symbol::new(&env, "mint"),
        vec![
            &env,
            admins[0].into_val(&env),
            user.into_val(&env),
            1000i128.into_val(&env),
        ],
    );

    assert!(result.is_err());
    assert_eq!(client.total_supply(), 0);
    assert_eq!(client.balance(&user), 0);
}

// ============================================================
// Transfer Tests
// ============================================================

#[test]
fn test_transfer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user1 = Address::generate(&env);
    let user2 = Address::generate(&env);

    client.mint(&admins[0], &user1, &1000);
    client.transfer(&user1, &user2, &400);

    assert_eq!(client.balance(&user1), 600);
    assert_eq!(client.balance(&user2), 400);
    assert_eq!(client.total_supply(), 1000); // Total supply unchanged
}

#[test]
#[should_panic(expected = "insufficient balance")]
fn test_transfer_insufficient_balance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user1 = Address::generate(&env);
    let user2 = Address::generate(&env);

    client.mint(&admins[0], &user1, &100);
    client.transfer(&user1, &user2, &200);
}

// ============================================================
// Burn Tests
// ============================================================

#[test]
fn test_burn() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.burn(&user, &300);

    assert_eq!(client.balance(&user), 700);
    assert_eq!(client.total_supply(), 700);
}

#[test]
fn test_burn_from_with_allowance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);
    client.burn_from(&spender, &user, &200);

    assert_eq!(client.balance(&user), 800);
    assert_eq!(client.total_supply(), 800);
    assert_eq!(client.allowance(&user, &spender), 300);
}

#[test]
#[should_panic(expected = "insufficient balance")]
fn test_burn_insufficient_balance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);

    client.mint(&admins[0], &user, &100);
    client.burn(&user, &200);
}

// ============================================================
// Allowance Tests
// ============================================================

#[test]
fn test_approve_and_transfer_from() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    let recipient = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);

    assert_eq!(client.allowance(&user, &spender), 500);

    client.transfer_from(&spender, &user, &recipient, &300);

    assert_eq!(client.balance(&user), 700);
    assert_eq!(client.balance(&recipient), 300);
    assert_eq!(client.allowance(&user, &spender), 200);
}

#[test]
#[should_panic(expected = "insufficient allowance")]
fn test_transfer_from_insufficient_allowance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    let recipient = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &100, &10000);
    client.transfer_from(&spender, &user, &recipient, &200);
}

#[test]
fn test_allowance_zero_balance() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);

    // No allowance set, should return 0
    assert_eq!(client.allowance(&user, &spender), 0);
}

// ============================================================
// Pause Tests
// ============================================================

#[test]
fn test_pause_by_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    assert!(!client.is_paused());
    client.pause(&admins[0]);
    assert!(client.is_paused());
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_transfer_blocked_when_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user1 = Address::generate(&env);
    let user2 = Address::generate(&env);

    client.mint(&admins[0], &user1, &1000);
    client.pause(&admins[0]);
    client.transfer(&user1, &user2, &100);
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_transfer_from_blocked_when_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    let recipient = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);
    client.pause(&admins[0]);
    client.transfer_from(&spender, &user, &recipient, &100);
}

#[test]
fn test_unpause_requires_multisig() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.pause(&admins[0]);
    assert!(client.is_paused());

    // Propose unpause (admin0 auto-approves)
    client.propose_unpause(&admins[0]);

    // Still paused (only 1 of 3)
    assert!(client.is_paused());

    // Second approval (2 of 3)
    approve_unpause_signed(&client, &admins[1]);
    assert!(client.is_paused());

    // Third approval (3 of 3 = threshold) -> auto-executes
    approve_unpause_signed(&client, &admins[2]);
    assert!(!client.is_paused());
}

#[test]
#[should_panic(expected = "not an admin")]
fn test_pause_fails_non_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins) = create_token(&env);
    let non_admin = Address::generate(&env);

    client.pause(&non_admin);
}

// ============================================================
// Multi-Sig: Upgrade Proposal Tests
// ============================================================

#[test]
fn test_propose_upgrade() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let fake_hash = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);
    client.propose_upgrade(&admins[0], &fake_hash);

    let proposal = client.get_upgrade_proposal();
    assert!(proposal.is_some());
    let p = proposal.unwrap();
    assert_eq!(p.proposer, admins[0]);
    assert_eq!(p.approvals.len(), 1);
}

#[test]
#[should_panic(expected = "an upgrade proposal is already active")]
fn test_only_one_upgrade_proposal_at_time() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let hash1 = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);
    let hash2 = soroban_sdk::BytesN::from_array(&env, &[2u8; 32]);

    client.propose_upgrade(&admins[0], &hash1);
    client.propose_upgrade(&admins[1], &hash2); // Should panic
}

#[test]
#[should_panic(expected = "already approved this proposal")]
fn test_duplicate_upgrade_approval_fails() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let fake_hash = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);
    client.propose_upgrade(&admins[0], &fake_hash);
    approve_upgrade_signed(&client, &admins[0]); // Already approved by proposer
}

#[test]
fn test_cancel_upgrade() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let fake_hash = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);
    client.propose_upgrade(&admins[0], &fake_hash);
    assert!(client.get_upgrade_proposal().is_some());

    client.cancel_upgrade(&admins[0]);
    assert!(client.get_upgrade_proposal().is_none());
}

#[test]
#[should_panic(expected = "only the proposer can cancel")]
fn test_cancel_upgrade_non_proposer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let fake_hash = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);
    client.propose_upgrade(&admins[0], &fake_hash);
    client.cancel_upgrade(&admins[1]); // Not the proposer
}

#[test]
#[should_panic(expected = "not an admin")]
fn test_propose_upgrade_non_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins) = create_token(&env);

    let non_admin = Address::generate(&env);
    let fake_hash = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);
    client.propose_upgrade(&non_admin, &fake_hash);
}

// ============================================================
// Multi-Sig: Admin Management Tests
// ============================================================

#[test]
fn test_add_admin_multisig() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let new_admin = Address::generate(&env);

    assert_eq!(client.get_admins().len(), 5);

    // Propose (admin0 auto-approves)
    client.propose_add_admin(&admins[0], &new_admin);
    // Approve by admin1 (2/3)
    approve_admin_signed(&client, &admins[1]);
    // Approve by admin2 (3/3 = threshold) -> auto-executes
    approve_admin_signed(&client, &admins[2]);

    let stored_admins = client.get_admins();
    assert_eq!(stored_admins.len(), 6);
    assert!(stored_admins.contains(&new_admin));
}

#[test]
fn test_remove_admin_multisig() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // We have 5 admins, threshold 3, so we can remove one (5 > 3)
    client.propose_remove_admin(&admins[0], &admins[4]);
    approve_admin_signed(&client, &admins[1]);
    approve_admin_signed(&client, &admins[2]);

    let stored_admins = client.get_admins();
    assert_eq!(stored_admins.len(), 4);
    assert!(!stored_admins.contains(&admins[4]));
}

#[test]
#[should_panic(expected = "cannot remove admin: would go below threshold")]
fn test_cannot_remove_admin_below_threshold() {
    let env = Env::default();
    env.mock_all_auths();

    // Create with exactly 3 admins and threshold 3
    let admins_vec = vec![
        &env,
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
    ];
    let client = register_token(
        &env,
        admins_vec.clone(),
        3u32,
        &Address::generate(&env),
        &default_signer_key(&env),
        soroban_sdk::Vec::new(&env),
    );

    // Try to remove one: 3 admins, threshold 3 -> 3 <= 3, cannot remove
    client.propose_remove_admin(&admins_vec.get(0).unwrap(), &admins_vec.get(2).unwrap());
}

#[test]
#[should_panic(expected = "address is already an admin")]
fn test_add_duplicate_admin_fails() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_add_admin(&admins[0], &admins[1]); // admins[1] is already admin
}

#[test]
fn test_cancel_admin_proposal() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let new_admin = Address::generate(&env);

    client.propose_add_admin(&admins[0], &new_admin);
    assert!(client.get_admin_proposal().is_some());

    client.cancel_admin_proposal(&admins[0]);
    assert!(client.get_admin_proposal().is_none());
}

#[test]
#[should_panic(expected = "an admin proposal is already active")]
fn test_only_one_admin_proposal_at_time() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let new1 = Address::generate(&env);
    let new2 = Address::generate(&env);

    client.propose_add_admin(&admins[0], &new1);
    client.propose_add_admin(&admins[1], &new2); // Should panic
}

// ============================================================
// Multi-Sig: Threshold Change Tests
// ============================================================

#[test]
fn test_change_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    assert_eq!(client.get_threshold(), 3);

    // Propose change to 4 (need current threshold = 3 approvals)
    client.propose_change_threshold(&admins[0], &4);
    approve_threshold_signed(&client, &admins[1]);
    approve_threshold_signed(&client, &admins[2]);

    assert_eq!(client.get_threshold(), 4);
}

#[test]
#[should_panic(expected = "invalid threshold: must be between 1 and admin count")]
fn test_threshold_too_high() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_change_threshold(&admins[0], &6); // Only 5 admins
}

#[test]
#[should_panic(expected = "invalid threshold: must be between 1 and admin count")]
fn test_threshold_zero() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_change_threshold(&admins[0], &0);
}

#[test]
fn test_new_threshold_applies_to_next_proposals() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // Change threshold from 3 to 2
    client.propose_change_threshold(&admins[0], &2);
    approve_threshold_signed(&client, &admins[1]);
    approve_threshold_signed(&client, &admins[2]);
    assert_eq!(client.get_threshold(), 2);

    // Now add admin only needs 2 approvals
    let new_admin = Address::generate(&env);
    client.propose_add_admin(&admins[0], &new_admin);
    // Proposer already counts as 1 approval, we need 1 more
    approve_admin_signed(&client, &admins[1]);
    // Should have auto-executed at threshold 2
    assert_eq!(client.get_admins().len(), 6);
}

#[test]
fn test_cancel_threshold_proposal() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_change_threshold(&admins[0], &4);
    assert!(client.get_threshold_proposal().is_some());

    client.cancel_threshold_proposal(&admins[0]);
    assert!(client.get_threshold_proposal().is_none());
    assert_eq!(client.get_threshold(), 3); // Unchanged
}

// ============================================================
// Edge Cases and Integration Tests
// ============================================================

#[test]
fn test_decimals_is_zero() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);

    assert_eq!(client.decimals(), 0);
}

#[test]
fn test_zero_amount_transfer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user1 = Address::generate(&env);
    let user2 = Address::generate(&env);

    client.mint(&admins[0], &user1, &100);
    client.transfer(&user1, &user2, &0);

    assert_eq!(client.balance(&user1), 100);
    assert_eq!(client.balance(&user2), 0);
}

#[test]
fn test_mint_burn_supply_tracking() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    assert_eq!(client.total_supply(), 1000);

    client.burn(&user, &300);
    assert_eq!(client.total_supply(), 700);

    client.mint(&admins[1], &user, &500);
    assert_eq!(client.total_supply(), 1200);
}

#[test]
fn test_multiple_users_balances() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let users: [Address; 5] = [
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
    ];

    for (i, user) in users.iter().enumerate() {
        client.mint(&admins[0], user, &((i as i128 + 1) * 100));
    }

    assert_eq!(client.balance(&users[0]), 100);
    assert_eq!(client.balance(&users[1]), 200);
    assert_eq!(client.balance(&users[2]), 300);
    assert_eq!(client.balance(&users[3]), 400);
    assert_eq!(client.balance(&users[4]), 500);
    assert_eq!(client.total_supply(), 1500);
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_burn_blocked_when_paused() {
    // The global pause covers burn: a burn while paused must go through the
    // M-of-N recovery path (decision 30).
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);

    client.mint(&admins[0], &user, &500);
    client.pause(&admins[0]);
    assert!(client.is_paused());

    client.burn(&user, &200);
}

#[test]
fn test_version_starts_at_one() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);

    assert_eq!(client.version(), 1);
}

#[test]
fn test_handle_upgrade_by_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // Should not panic
    client.handle_upgrade(&admins[0]);
}

#[test]
#[should_panic(expected = "not an admin")]
fn test_handle_upgrade_non_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins) = create_token(&env);
    let non_admin = Address::generate(&env);

    client.handle_upgrade(&non_admin);
}

// ============================================================
// User Mint Tests
// ============================================================

use crate::preimage::{address_key, MintFunction, MintPreimageV2};
use crate::test_helpers::{mint_preimage_v2_hash, network_id_from_passphrase};
use ed25519_dalek::{Signer, SigningKey};
use soroban_sdk::xdr::ToXdr;
use soroban_sdk::{Bytes, BytesN};

/// The network the test contracts are bound to.
const TEST_PASSPHRASE: &str = "Test SDF Network ; September 2015";
/// Another network, used to prove cross-network signatures are rejected.
const OTHER_PASSPHRASE: &str = "Public Global Stellar Network ; September 2015";
/// A timestamp comfortably after the default test ledger time (0).
const EXPIRES_AT: u64 = 10_000;

fn test_network_id(env: &Env) -> BytesN<32> {
    network_id_from_passphrase(env, TEST_PASSPHRASE)
}

fn setup_user_mint<'a>(
    env: &'a Env,
) -> (LunarxyTokenClient<'a>, [Address; 5], SigningKey, BytesN<32>) {
    env.mock_all_auths();
    // `create_token` installs `DEFAULT_SIGNER_SEED`'s public key through the
    // constructor, so the fresh contract can mint without a rotation proposal.
    let (client, admins) = create_token(env);
    let signing_key = SigningKey::from_bytes(&DEFAULT_SIGNER_SEED);
    let signer_key = default_signer_key(env);

    (client, admins, signing_key, signer_key)
}

#[allow(clippy::too_many_arguments)]
fn mint_preimage(
    env: &Env,
    client: &LunarxyTokenClient,
    caller: &Address,
    function: MintFunction,
    amount: i128,
    total_payment: i128,
    quote_id: &BytesN<16>,
    nonce: u64,
    expires_at: u64,
    payment_token: Option<&Address>,
    treasury: Option<&Address>,
) -> MintPreimageV2 {
    MintPreimageV2 {
        network_id: test_network_id(env),
        contract_id: address_key(env, &client.address),
        caller: address_key(env, caller),
        function,
        amount,
        total_payment,
        quote_id: quote_id.clone(),
        nonce,
        expires_at,
        payment_token: payment_token.map(|token| address_key(env, token)),
        treasury: treasury.map(|treasury| address_key(env, treasury)),
    }
}

fn sign_preimage(env: &Env, signing_key: &SigningKey, mint: &MintPreimageV2) -> BytesN<64> {
    let digest = mint_preimage_v2_hash(env, mint);
    BytesN::from_array(env, &signing_key.sign(&digest.to_array()).to_bytes())
}

#[allow(clippy::too_many_arguments)]
fn sign_user_mint(
    env: &Env,
    client: &LunarxyTokenClient,
    signing_key: &SigningKey,
    caller: &Address,
    amount: i128,
    total_payment: i128,
    quote_id: &BytesN<16>,
    nonce: u64,
    expires_at: u64,
) -> BytesN<64> {
    let mint = mint_preimage(
        env,
        client,
        caller,
        MintFunction::UserMint,
        amount,
        total_payment,
        quote_id,
        nonce,
        expires_at,
        None,
        None,
    );
    sign_preimage(env, signing_key, &mint)
}

#[allow(clippy::too_many_arguments)]
fn sign_user_mint_with_token(
    env: &Env,
    client: &LunarxyTokenClient,
    signing_key: &SigningKey,
    caller: &Address,
    amount: i128,
    total_payment: i128,
    quote_id: &BytesN<16>,
    nonce: u64,
    expires_at: u64,
    payment_token: &Address,
    treasury: &Address,
) -> BytesN<64> {
    let mint = mint_preimage(
        env,
        client,
        caller,
        MintFunction::UserMintWithToken,
        amount,
        total_payment,
        quote_id,
        nonce,
        expires_at,
        Some(payment_token),
        Some(treasury),
    );
    sign_preimage(env, signing_key, &mint)
}

/// Build the pre-v2 layout so a test can prove the contract rejects it.
/// Layout: amount(16 LE) | price(16 LE) | nonce(8 LE) | uid(8 LE) | contract_xdr
fn build_message_legacy(
    env: &Env,
    amount: i128,
    price: i128,
    nonce: u64,
    uid: u64,
    contract_id: &Address,
) -> BytesN<32> {
    let mut msg = Bytes::new(env);
    for b in amount.to_le_bytes() {
        msg.push_back(b);
    }
    for b in price.to_le_bytes() {
        msg.push_back(b);
    }
    for b in nonce.to_le_bytes() {
        msg.push_back(b);
    }
    for b in uid.to_le_bytes() {
        msg.push_back(b);
    }
    let addr_xdr: Bytes = contract_id.to_xdr(env);
    msg.append(&addr_xdr);
    env.crypto().sha256(&msg).into()
}

#[test]
fn test_user_mint_happy_path() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 500;
    let total_payment: i128 = 100;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x11; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
    );

    assert_eq!(client.get_nonce(&caller), 0);
    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );

    assert_eq!(client.balance(&caller), 500);
    assert_eq!(client.total_supply(), 500);
    assert_eq!(client.get_nonce(&caller), 1);
}

#[test]
fn test_user_mint_nonce_increments() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x12; 16]);

    for expected_nonce in 0u64..3u64 {
        let signature = sign_user_mint(
            &env,
            &client,
            &signing_key,
            &caller,
            amount,
            total_payment,
            &quote_id,
            expected_nonce,
            EXPIRES_AT,
        );

        client.user_mint(
            &caller,
            &amount,
            &total_payment,
            &quote_id,
            &expected_nonce,
            &EXPIRES_AT,
            &signature,
        );
        assert_eq!(client.get_nonce(&caller), expected_nonce + 1);
    }

    assert_eq!(client.balance(&caller), 300);
}

#[test]
#[should_panic(expected = "invalid nonce")]
fn test_user_mint_wrong_nonce() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let wrong_nonce: u64 = 5; // expected 0
    let quote_id = BytesN::from_array(&env, &[0x13; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        wrong_nonce,
        EXPIRES_AT,
    );

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &wrong_nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic]
fn test_user_mint_invalid_signature() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, _signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    // Use a different key to produce an invalid signature.
    let evil_key = SigningKey::from_bytes(&[0x52; 32]);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x14; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &evil_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
    );

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic(expected = "invalid nonce")]
fn test_user_mint_replay_attack() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x15; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
    );

    // First call succeeds.
    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
    // Second call with the same signature/nonce must fail.
    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic(expected = "signer key not configured")]
fn test_user_mint_no_signer_key() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins) = create_token(&env);
    // The constructor configures a signer; remove it to prove the mint path
    // still fails closed when the key is absent.
    env.as_contract(&client.address, || {
        env.storage().instance().remove(&DataKey::SignerKey);
    });

    let caller = Address::generate(&env);
    let signing_key = SigningKey::from_bytes(&[0x53; 32]);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x16; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
    );

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic(expected = "not an admin")]
fn test_set_signer_key_non_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins) = create_token(&env);
    let non_admin = Address::generate(&env);
    let signing_key = SigningKey::from_bytes(&[0x54; 32]);
    let verifying_key: [u8; 32] = signing_key.verifying_key().to_bytes();
    let signer_key = BytesN::from_array(&env, &verifying_key);

    client.propose_signer_rotation(&non_admin, &signer_key);
}

#[test]
fn test_get_signer_key() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, _signing_key, signer_key) = setup_user_mint(&env);

    assert_eq!(client.get_signer_key(), Some(signer_key));
}

#[test]
fn test_get_network_id() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);

    assert_eq!(client.get_network_id(), test_network_id(&env));
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_user_mint_blocked_when_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    client.pause(&admins[0]);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x17; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
    );

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic(expected = "negative amount is not allowed")]
fn test_user_mint_negative_amount() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = -1;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x18; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
    );

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic]
fn test_v2_rejects_legacy_preimage() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let uid: u64 = 1;
    let quote_id = BytesN::from_array(&env, &[0x19; 16]);

    let legacy_hash =
        build_message_legacy(&env, amount, total_payment, nonce, uid, &client.address);
    let signature = BytesN::from_array(&env, &signing_key.sign(&legacy_hash.to_array()).to_bytes());

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
fn test_v2_rejects_cross_caller() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let alice = Address::generate(&env);
    let mallory = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x1a; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &alice,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
    );

    let result = client.try_user_mint(
        &mallory,
        &amount,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&mallory), 0);
    assert_eq!(client.get_nonce(&mallory), 0);
}

#[test]
fn test_v2_rejects_cross_contract() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);
    let other_admins = vec![
        &env,
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
    ];
    let other_contract = register_token(
        &env,
        other_admins,
        2u32,
        &Address::generate(&env),
        &default_signer_key(&env),
        soroban_sdk::Vec::new(&env),
    );

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x1b; 16]);

    let mut mint = mint_preimage(
        &env,
        &client,
        &caller,
        MintFunction::UserMint,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        None,
        None,
    );
    mint.contract_id = address_key(&env, &other_contract.address);
    let signature = sign_preimage(&env, &signing_key, &mint);

    let result = client.try_user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&caller), 0);
}

#[test]
fn test_v2_rejects_cross_network() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x1c; 16]);

    let mut mint = mint_preimage(
        &env,
        &client,
        &caller,
        MintFunction::UserMint,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        None,
        None,
    );
    mint.network_id = network_id_from_passphrase(&env, OTHER_PASSPHRASE);
    let signature = sign_preimage(&env, &signing_key, &mint);

    let result = client.try_user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&caller), 0);
}

#[test]
fn test_cross_network_signature_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x1d; 16]);

    // A payment-token mint is the other signed entry point; the stored network
    // id is checked there too.
    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);
    let treasury = Address::generate(&env);

    let mut mint = mint_preimage(
        &env,
        &client,
        &caller,
        MintFunction::UserMintWithToken,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        Some(&token.address),
        Some(&treasury),
    );
    mint.network_id = network_id_from_passphrase(&env, OTHER_PASSPHRASE);
    let signature = sign_preimage(&env, &signing_key, &mint);

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(token.balance(&treasury), 0);
}

#[test]
fn test_v2_rejects_wrong_function_tag() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x1e; 16]);
    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);
    let treasury = Address::generate(&env);

    // Signed for `user_mint`, submitted to `user_mint_with_token`.
    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
    );

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&caller), 0);
}

#[test]
fn test_v2_rejects_mutated_fields() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x1f; 16]);
    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
    );

    let mutated_quote = BytesN::from_array(&env, &[0x20; 16]);

    // amount
    assert!(client
        .try_user_mint(
            &caller,
            &(amount + 1),
            &total_payment,
            &quote_id,
            &0u64,
            &EXPIRES_AT,
            &signature,
        )
        .is_err());
    // total_payment
    assert!(client
        .try_user_mint(
            &caller,
            &amount,
            &(total_payment + 1),
            &quote_id,
            &0u64,
            &EXPIRES_AT,
            &signature,
        )
        .is_err());
    // quote_id
    assert!(client
        .try_user_mint(
            &caller,
            &amount,
            &total_payment,
            &mutated_quote,
            &0u64,
            &EXPIRES_AT,
            &signature,
        )
        .is_err());
    // nonce
    assert!(client
        .try_user_mint(
            &caller,
            &amount,
            &total_payment,
            &quote_id,
            &1u64,
            &EXPIRES_AT,
            &signature,
        )
        .is_err());
    // expires_at
    assert!(client
        .try_user_mint(
            &caller,
            &amount,
            &total_payment,
            &quote_id,
            &0u64,
            &(EXPIRES_AT + 1),
            &signature,
        )
        .is_err());

    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.get_nonce(&caller), 0);
}

#[test]
#[should_panic(expected = "quote expired")]
fn test_v2_rejects_expired_quote() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let quote_id = BytesN::from_array(&env, &[0x21; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
    );

    env.ledger().set_timestamp(EXPIRES_AT + 1);

    client.user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
}

// ============================================================
// Payment Token Tests
// ============================================================

/// A SEP-41-shaped payment token whose transfer can shave a fee or add a
/// rebasing bonus, so the contract's treasury-delta check can be exercised.
#[soroban_sdk::contract]
pub struct MockPaymentToken;

#[soroban_sdk::contracttype]
pub enum MockPaymentData {
    FeeBps,
    Bonus,
    Balance(Address),
}

#[soroban_sdk::contractimpl]
impl MockPaymentToken {
    pub fn __constructor(env: Env, fee_bps: u32, bonus: i128) {
        env.storage()
            .instance()
            .set(&MockPaymentData::FeeBps, &fee_bps);
        env.storage()
            .instance()
            .set(&MockPaymentData::Bonus, &bonus);
    }

    pub fn mint(env: Env, to: Address, amount: i128) {
        let key = MockPaymentData::Balance(to);
        let balance: i128 = env.storage().persistent().get(&key).unwrap_or(0);
        env.storage().persistent().set(&key, &(balance + amount));
    }

    pub fn balance(env: Env, account: Address) -> i128 {
        env.storage()
            .persistent()
            .get(&MockPaymentData::Balance(account))
            .unwrap_or(0)
    }

    pub fn transfer_from(env: Env, spender: Address, from: Address, to: Address, amount: i128) {
        spender.require_auth();

        let from_key = MockPaymentData::Balance(from);
        let from_balance: i128 = env.storage().persistent().get(&from_key).unwrap_or(0);
        if from_balance < amount {
            panic!("insufficient balance");
        }

        let fee_bps: u32 = env
            .storage()
            .instance()
            .get(&MockPaymentData::FeeBps)
            .unwrap_or(0);
        let bonus: i128 = env
            .storage()
            .instance()
            .get(&MockPaymentData::Bonus)
            .unwrap_or(0);
        let fee = amount * fee_bps as i128 / 10_000;

        let to_key = MockPaymentData::Balance(to);
        let to_balance: i128 = env.storage().persistent().get(&to_key).unwrap_or(0);

        env.storage()
            .persistent()
            .set(&from_key, &(from_balance - amount));
        env.storage()
            .persistent()
            .set(&to_key, &(to_balance + amount - fee + bonus));
    }
}

fn register_payment_token<'a>(
    env: &'a Env,
    fee_bps: u32,
    bonus: i128,
    holder: &Address,
    mint_amount: i128,
) -> MockPaymentTokenClient<'a> {
    let token_id = env.register(MockPaymentToken, (fee_bps, bonus));
    let token = MockPaymentTokenClient::new(env, &token_id);
    if mint_amount > 0 {
        token.mint(holder, &mint_amount);
    }
    token
}

fn allowlist_payment_token(client: &LunarxyTokenClient, admins: &[Address; 5], token: &Address) {
    client.propose_add_payment_token(&admins[0], token);
    approve_payment_token_signed(client, &admins[1]);
    approve_payment_token_signed(client, &admins[2]);
    assert!(client.get_payment_tokens().contains(token));
}

#[test]
fn test_user_mint_with_token_happy_path() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 500;
    let total_payment: i128 = 100;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x31; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    assert_eq!(client.get_nonce(&caller), 0);
    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );

    assert_eq!(client.balance(&caller), 500);
    assert_eq!(client.total_supply(), 500);
    assert_eq!(client.get_nonce(&caller), 1);
    assert_eq!(token.balance(&caller), 0);
    assert_eq!(token.balance(&treasury), total_payment);
}

#[test]
fn test_payment_routed_to_treasury() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 1000;
    let quote_id = BytesN::from_array(&env, &[0x32; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    // Paid to the treasury named in the quote, never to the token contract.
    assert_eq!(token.balance(&treasury), total_payment);
    assert_eq!(token.balance(&client.address), 0);
    assert_eq!(token.balance(&caller), 0);
    assert_eq!(client.balance(&caller), amount);
}

#[test]
fn test_non_allowlisted_token_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x33; 16]);

    // Registered but never allowlisted.
    let token = register_payment_token(&env, 0, 0, &caller, total_payment);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert!(result.is_err());
    assert_eq!(token.balance(&treasury), 0);
    assert_eq!(token.balance(&caller), total_payment);
    assert_eq!(client.balance(&caller), 0);
}

#[test]
fn test_substituted_payment_token_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x37; 16]);

    // Both tokens are allowlisted, so only the signature separates them.
    let signed_token = register_payment_token(&env, 0, 0, &caller, total_payment);
    let substituted_token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &signed_token.address);
    allowlist_payment_token(&client, &admins, &substituted_token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &signed_token.address,
        &treasury,
    );

    // Call with a different (but allowlisted) payment token.
    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &substituted_token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert!(result.is_err());
    assert_eq!(substituted_token.balance(&treasury), 0);
    assert_eq!(substituted_token.balance(&caller), total_payment);
    assert_eq!(signed_token.balance(&caller), total_payment);
    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.get_nonce(&caller), 0);
}

#[test]
fn test_substituted_treasury_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let signed_treasury = Address::generate(&env);
    let substituted_treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x38; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &signed_treasury,
    );

    // Call with a different treasury than the quote named.
    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &substituted_treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert!(result.is_err());
    assert_eq!(token.balance(&substituted_treasury), 0);
    assert_eq!(token.balance(&signed_treasury), 0);
    assert_eq!(token.balance(&caller), total_payment);
    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.get_nonce(&caller), 0);
}

#[test]
fn test_fee_on_transfer_shortfall_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x34; 16]);

    // 1% transfer fee: the treasury receives 99 for a 100 payment.
    let token = register_payment_token(&env, 100, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert!(result.is_err());
    // The whole call rolled back: no payment moved and nothing was minted.
    assert_eq!(token.balance(&treasury), 0);
    assert_eq!(token.balance(&caller), total_payment);
    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.get_nonce(&caller), 0);
}

#[test]
fn test_rebasing_token_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x35; 16]);

    // The treasury is credited one extra unit; the delta no longer matches.
    let token = register_payment_token(&env, 0, 1, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert!(result.is_err());
    assert_eq!(token.balance(&treasury), 0);
    assert_eq!(client.balance(&caller), 0);
}

#[test]
fn test_treasury_balance_delta_exact() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 7;
    let total_payment: i128 = 3_333;
    let quote_id = BytesN::from_array(&env, &[0x36; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment * 2);
    allowlist_payment_token(&client, &admins, &token.address);

    // The treasury already holds a balance; only the delta is measured.
    token.mint(&treasury, &1_000);
    let before = token.balance(&treasury);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    assert_eq!(token.balance(&treasury) - before, total_payment);
    assert_eq!(client.balance(&caller), amount);
}

// ============================================================
// Exact total_payment Tests
// ============================================================

fn mint_with_exact_total(
    env: &Env,
    client: &LunarxyTokenClient,
    admins: &[Address; 5],
    signing_key: &SigningKey,
    amount: i128,
    total_payment: i128,
) -> (Address, i128) {
    let caller = Address::generate(env);
    let treasury = Address::generate(env);
    let quote_id = BytesN::from_array(env, &[0x41; 16]);

    let token = register_payment_token(env, 0, 0, &caller, total_payment);
    allowlist_payment_token(client, admins, &token.address);

    let signature = sign_user_mint_with_token(
        env,
        client,
        signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    (caller, token.balance(&treasury))
}

#[test]
fn test_exact_total_zero_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 10;
    let total_payment: i128 = 0;
    let quote_id = BytesN::from_array(&env, &[0x42; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, 1);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&caller), 0);
}

#[test]
fn test_exact_total_single_token() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let (caller, received) = mint_with_exact_total(&env, &client, &admins, &signing_key, 1, 100);

    assert_eq!(received, 100);
    assert_eq!(client.balance(&caller), 1);
}

#[test]
fn test_exact_total_multi_token() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let (caller, received) = mint_with_exact_total(&env, &client, &admins, &signing_key, 10, 1000);

    assert_eq!(received, 1000);
    assert_eq!(client.balance(&caller), 10);
}

#[test]
fn test_exact_total_rounding_boundary() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    // 100/3 would round under a unit-price model; the contract must charge the
    // signed total exactly and never re-derive it.
    let (caller, received) = mint_with_exact_total(&env, &client, &admins, &signing_key, 3, 100);

    assert_eq!(received, 100);
    assert_eq!(client.balance(&caller), 3);
}

#[test]
fn test_supply_cap_enforced_on_signed_mint() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let quote_id = BytesN::from_array(&env, &[0x43; 16]);

    // Filling the cap exactly is allowed.
    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        MAX_SUPPLY,
        1,
        &quote_id,
        0,
        EXPIRES_AT,
    );
    client.user_mint(
        &caller,
        &MAX_SUPPLY,
        &1,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert_eq!(client.total_supply(), MAX_SUPPLY);

    // One unit more is refused and creates no supply.
    let over_quote = BytesN::from_array(&env, &[0x44; 16]);
    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        1,
        1,
        &over_quote,
        1,
        EXPIRES_AT,
    );
    let result = client.try_user_mint(&caller, &1, &1, &over_quote, &1u64, &EXPIRES_AT, &signature);
    assert!(result.is_err());
    assert_eq!(client.total_supply(), MAX_SUPPLY);
    assert_eq!(client.balance(&caller), MAX_SUPPLY);
}

#[test]
#[should_panic(expected = "invalid nonce")]
fn test_user_mint_with_token_wrong_nonce() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let wrong_nonce: u64 = 5;
    let quote_id = BytesN::from_array(&env, &[0x51; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        wrong_nonce,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &wrong_nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic]
fn test_user_mint_with_token_invalid_signature() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, _signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x52; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let evil_key = SigningKey::from_bytes(&[0x55; 32]);
    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &evil_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic(expected = "invalid nonce")]
fn test_user_mint_with_token_replay_attack() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x53; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment * 2);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    // First call succeeds.
    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
    // Replay with the same nonce/signature must fail.
    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_user_mint_with_token_blocked_when_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, signing_key, _) = setup_user_mint(&env);

    client.pause(&admins[0]);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 100;
    let total_payment: i128 = 10;
    let nonce: u64 = 0;
    let quote_id = BytesN::from_array(&env, &[0x54; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        nonce,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    client.user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &nonce,
        &EXPIRES_AT,
        &signature,
    );
}

#[test]
fn test_payment_token_allowlist_requires_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let token = Address::generate(&env);

    client.propose_add_payment_token(&admins[0], &token);
    assert!(!client.get_payment_tokens().contains(&token));
    assert!(client.get_payment_token_proposal().is_some());

    approve_payment_token_signed(&client, &admins[1]);
    assert!(!client.get_payment_tokens().contains(&token));

    approve_payment_token_signed(&client, &admins[2]);
    assert!(client.get_payment_tokens().contains(&token));
    assert!(client.get_payment_token_proposal().is_none());
}

#[test]
fn test_payment_token_removal_requires_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let token = Address::generate(&env);
    allowlist_payment_token(&client, &admins, &token);

    client.propose_remove_payment_token(&admins[0], &token);
    assert!(client.get_payment_tokens().contains(&token));

    approve_payment_token_signed(&client, &admins[1]);
    assert!(client.get_payment_tokens().contains(&token));

    approve_payment_token_signed(&client, &admins[2]);
    assert!(!client.get_payment_tokens().contains(&token));
}

// ============================================================
// Freeze Tests
// ============================================================

#[test]
fn test_propose_freeze_and_approve() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Not frozen initially
    assert!(!client.is_frozen(&user));

    // Propose freeze — admin[0] proposes
    client.propose_freeze(&admins[0], &user);
    assert!(client.get_freeze_proposal().is_some());

    // Approve by admin[1]
    approve_freeze_signed(&client, &admins[1]);

    // Approve by admin[2] — meets threshold (3)
    approve_freeze_signed(&client, &admins[2]);

    // Now frozen
    assert!(client.is_frozen(&user));
    assert!(client.get_freeze_proposal().is_none());
}

#[test]
fn test_propose_unfreeze_and_approve() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze the account first
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);
    assert!(client.is_frozen(&user));

    // Propose unfreeze
    client.propose_unfreeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Now unfrozen
    assert!(!client.is_frozen(&user));
}

#[test]
fn test_frozen_account_cannot_transfer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Transfer should fail
    let result = client.try_transfer(&user, &recipient, &100);
    assert!(result.is_err());
}

#[test]
fn test_frozen_account_cannot_receive_transfer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let sender = Address::generate(&env);
    let frozen_user = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);

    // Freeze the recipient
    client.propose_freeze(&admins[0], &frozen_user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Transfer to frozen account should fail
    let result = client.try_transfer(&sender, &frozen_user, &100);
    assert!(result.is_err());
}

#[test]
fn test_frozen_account_cannot_burn() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Burn should fail
    let result = client.try_burn(&user, &100);
    assert!(result.is_err());
}

#[test]
fn test_frozen_account_cannot_burn_from() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);

    // Freeze the user (token owner)
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // burn_from should fail
    let result = client.try_burn_from(&spender, &user, &100);
    assert!(result.is_err());
}

#[test]
fn test_frozen_account_cannot_approve() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Approve should fail
    let result = client.try_approve(&user, &spender, &500, &10000);
    assert!(result.is_err());
}

#[test]
#[should_panic(expected = "account is already frozen")]
fn test_cannot_freeze_already_frozen() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Try to freeze again
    client.propose_freeze(&admins[0], &user);
}

#[test]
#[should_panic(expected = "account is not frozen")]
fn test_cannot_unfreeze_not_frozen() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.propose_unfreeze(&admins[0], &user);
}

#[test]
#[should_panic(expected = "cannot freeze an admin address")]
fn test_cannot_freeze_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_freeze(&admins[0], &admins[1]);
}

#[test]
fn test_freeze_cancel_by_proposer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.propose_freeze(&admins[0], &user);
    assert!(client.get_freeze_proposal().is_some());

    // Cancel
    client.cancel_freeze_proposal(&admins[0]);
    assert!(client.get_freeze_proposal().is_none());
    assert!(!client.is_frozen(&user));
}

#[test]
#[should_panic(expected = "only the proposer can cancel")]
fn test_freeze_cancel_by_non_proposer_fails() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.propose_freeze(&admins[0], &user);

    // admin[1] tries to cancel — should fail
    client.cancel_freeze_proposal(&admins[1]);
}

#[test]
#[should_panic(expected = "a freeze proposal is already active")]
fn test_freeze_only_one_proposal_at_a_time() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user1 = Address::generate(&env);
    let user2 = Address::generate(&env);

    client.propose_freeze(&admins[0], &user1);
    // Second proposal should fail
    client.propose_freeze(&admins[1], &user2);
}

// ============================================================
// Seizure Tests
// ============================================================

#[test]
fn test_propose_seizure_and_approve() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze the account first
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Propose seizure
    client.propose_seizure(&admins[0], &user, &treasury, &600);
    assert!(client.get_seizure_proposal().is_some());

    // Approve
    approve_seizure_signed(&client, &admins[1]);
    approve_seizure_signed(&client, &admins[2]);

    // Executed — balances updated
    assert_eq!(client.balance(&user), 400);
    assert_eq!(client.balance(&treasury), 600);
    assert!(client.get_seizure_proposal().is_none());

    // Total supply unchanged
    assert_eq!(client.total_supply(), 1000);
}

#[test]
#[should_panic(expected = "target account is not frozen")]
fn test_seizure_requires_frozen_target() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Not frozen — should fail
    client.propose_seizure(&admins[0], &user, &treasury, &500);
}

#[test]
#[should_panic(expected = "seizure amount must be positive")]
fn test_seizure_zero_amount() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze first
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    client.propose_seizure(&admins[0], &user, &treasury, &0);
}

#[test]
#[should_panic(expected = "seizure amount exceeds target balance")]
fn test_seizure_exceeds_balance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    client.propose_seizure(&admins[0], &user, &treasury, &1001);
}

#[test]
#[should_panic(expected = "destination cannot be the frozen account")]
fn test_seizure_destination_cannot_be_target() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    client.propose_seizure(&admins[0], &user, &user, &500);
}

#[test]
fn test_seizure_cancel_by_proposer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Propose seizure and cancel
    client.propose_seizure(&admins[0], &user, &treasury, &500);
    assert!(client.get_seizure_proposal().is_some());

    client.cancel_seizure(&admins[0]);
    assert!(client.get_seizure_proposal().is_none());

    // Balance unchanged
    assert_eq!(client.balance(&user), 1000);
}

#[test]
#[should_panic(expected = "only the proposer can cancel")]
fn test_seizure_cancel_by_non_proposer_fails() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    client.propose_seizure(&admins[0], &user, &treasury, &500);
    client.cancel_seizure(&admins[1]);
}

#[test]
fn test_frozen_transfer_after_unfreeze_works() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);
    assert!(client.is_frozen(&user));

    // Cannot transfer while frozen
    let result = client.try_transfer(&user, &recipient, &100);
    assert!(result.is_err());

    // Unfreeze
    client.propose_unfreeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);
    assert!(!client.is_frozen(&user));

    // Transfer works again
    client.transfer(&user, &recipient, &100);
    assert_eq!(client.balance(&user), 900);
    assert_eq!(client.balance(&recipient), 100);
}

#[test]
fn test_seizure_full_balance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    // Seize entire balance
    client.propose_seizure(&admins[0], &user, &treasury, &1000);
    approve_seizure_signed(&client, &admins[1]);
    approve_seizure_signed(&client, &admins[2]);

    assert_eq!(client.balance(&user), 0);
    assert_eq!(client.balance(&treasury), 1000);
    assert_eq!(client.total_supply(), 1000);
}

#[test]
#[should_panic(expected = "already approved this proposal")]
fn test_freeze_double_approval_fails() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.propose_freeze(&admins[0], &user);

    // admin[0] already approved during propose — try again
    approve_freeze_signed(&client, &admins[0]);
}

#[test]
#[should_panic(expected = "already approved this proposal")]
fn test_seizure_double_approval_fails() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // Freeze
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    client.propose_seizure(&admins[0], &user, &treasury, &500);
    // admin[0] already approved during propose
    approve_seizure_signed(&client, &admins[0]);
}

// ============================================================
// Proposal-hash binding (governance console truth)
//
// Every approval carries the digest of the proposal the approver reviewed. The
// golden vectors below are shared with the console unit tests
// (`superWebAdminStellar/tests/governanceGuard.test.ts`), so a divergence
// between the two implementations shows up as a failing test on either side.
// ============================================================

fn hex32(env: &Env, value: &str) -> soroban_sdk::BytesN<32> {
    let bytes = value.as_bytes();
    assert_eq!(bytes.len(), 64, "golden vectors are 32-byte hex strings");
    let mut out = [0u8; 32];
    for i in 0..32 {
        let hi = (bytes[i * 2] as char).to_digit(16).unwrap() as u8;
        let lo = (bytes[i * 2 + 1] as char).to_digit(16).unwrap() as u8;
        out[i] = (hi << 4) | lo;
    }
    soroban_sdk::BytesN::from_array(env, &out)
}

const GOLDEN_ACCOUNT_A: &str = "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF";
const GOLDEN_ACCOUNT_B: &str = "GCEZWKCA5VLDNRLN3RPRJMRZOX3Z6G5CHCGSNFHEYVXM3XOJMDS674JZ";

#[test]
fn test_golden_proposal_digests() {
    let env = Env::default();
    let a = Address::from_string(&String::from_str(&env, GOLDEN_ACCOUNT_A));
    let b = Address::from_string(&String::from_str(&env, GOLDEN_ACCOUNT_B));
    let wasm = soroban_sdk::BytesN::from_array(&env, &[1u8; 32]);

    assert_eq!(
        governance::upgrade_hash(&env, &wasm),
        hex32(
            &env,
            "fe1753b6c7d49b4add39c10a232bc605352ab720015a3097edb94d81dd7d766b"
        ),
    );
    assert_eq!(
        governance::admin_hash(&env, &AdminAction::Add, &a),
        hex32(
            &env,
            "63c2ece874b1dfe545204c2a5a32424ef8939193c5b483b7c0812d12f4d34e4d"
        ),
    );
    assert_eq!(
        governance::admin_hash(&env, &AdminAction::Remove, &a),
        hex32(
            &env,
            "5ce6ea05a4d1605845bf19227d37f5f72fdcb3b4272238c2547496358e410bd9"
        ),
    );
    assert_eq!(
        governance::threshold_hash(&env, 2),
        hex32(
            &env,
            "fcaccae00ee1be65671cd0fa2d0c7831c6cb1afd6bac7f1e0d5f2d1ebf442e79"
        ),
    );
    assert_eq!(
        governance::unpause_hash(&env),
        hex32(
            &env,
            "0dee4189112f6c343a21100157b59ce667c4719d5606c8ced07a6338c5dd355e"
        ),
    );
    assert_eq!(
        governance::freeze_hash(&env, &FreezeAction::Freeze, &a),
        hex32(
            &env,
            "4ead815a701d678bfaa6c781562793faf115fb84c8e644d395f268a33aa4d71d"
        ),
    );
    assert_eq!(
        governance::seizure_hash(&env, &a, &b, 1000),
        hex32(
            &env,
            "97892e808c0ade3692e0ee3be9606d51bb4a23c9d83fe4bcc9f92e98fa0b67b5"
        ),
    );
    assert_eq!(
        governance::payment_token_hash(&env, &PaymentTokenAction::Add, &b),
        hex32(
            &env,
            "3eb6802013e3c280bbabe7a1e1cecc9dab0b26460b31f01e5c4229885d9fe1f0"
        ),
    );
    assert_eq!(
        governance::signer_rotation_hash(&env, &soroban_sdk::BytesN::from_array(&env, &[9u8; 32])),
        hex32(
            &env,
            "e9cab53cdc128d9dcae97ecf4bf089abcb96fa853c1ca928b0d7e4a72ae7be5b"
        ),
    );
    // Kind 10 (compliance registry): body is the new registry `Address`. The
    // console reproduces this in `proposalDigest.ts` before an approval. The
    // body is unchanged by D-10: the timelock and expiry are revalidated at
    // execution, not bound in the digest, so an existing console still matches.
    assert_eq!(
        governance::compliance_registry_hash(&env, &b),
        hex32(
            &env,
            "6e2a8b2aa401f3f003127e0f9bd7a985cddc571395b67932a587c013340bbcbf"
        ),
    );
    // Kind 9 (recovery): kind u32 (1 burn), target Address, amount i128, then
    // the execution window (execute_after u64, expires_at u64). Derived
    // independently from the documented SCVal XDR layout; the same
    // implementation reproduces kinds 6, 7 and 10 above.
    assert_eq!(
        governance::recovery_hash(&env, &RecoveryKind::Burn, &a, 1000, 259_200, 604_800),
        hex32(
            &env,
            "09b56a348a0bdfb734388d77363f409289b103b68ed674e169b4154f0e09cb17"
        ),
    );
}

#[test]
fn test_proposal_hash_is_stable_across_approvals() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let target = Address::generate(&env);
    client.propose_add_admin(&admins[0], &target);
    let before = client.get_admin_proposal_hash().unwrap();

    // Approvals are appended as the proposal advances; they are not part of the
    // digest, so a second approver sees exactly the same hash.
    approve_admin_signed(&client, &admins[1]);

    let after = client.get_admin_proposal_hash().unwrap();
    assert_eq!(before, after);
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_approve_admin_proposal_rejects_a_different_proposal() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let target = Address::generate(&env);
    client.propose_add_admin(&admins[0], &target);

    // The same target but the opposite action is a different proposal.
    let other = governance::admin_hash(&env, &AdminAction::Remove, &target);
    client.approve_admin_proposal(&admins[1], &other);
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_stale_hash_from_a_replaced_upgrade_proposal_is_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[1u8; 32]),
    );
    let reviewed = client.get_upgrade_proposal_hash().unwrap();

    client.cancel_upgrade(&admins[0]);
    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[2u8; 32]),
    );
    assert!(client.get_upgrade_proposal_hash().unwrap() != reviewed);

    client.approve_upgrade(&admins[1], &reviewed);
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_approve_unpause_rejects_a_wrong_hash() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.pause(&admins[0]);
    client.propose_unpause(&admins[0]);

    client.approve_unpause(&admins[1], &hex32(&env, &"aa".repeat(32)));
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_approve_threshold_proposal_rejects_a_wrong_hash() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_change_threshold(&admins[0], &3);

    client.approve_threshold_proposal(&admins[1], &governance::threshold_hash(&env, 2));
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_approve_freeze_proposal_rejects_the_opposite_action() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let target = Address::generate(&env);
    client.propose_freeze(&admins[0], &target);

    let unfreeze = governance::freeze_hash(&env, &FreezeAction::Unfreeze, &target);
    client.approve_freeze_proposal(&admins[1], &unfreeze);
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_approve_seizure_rejects_a_different_amount() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);

    client.propose_seizure(&admins[0], &user, &treasury, &500);

    // One token of difference is a different seizure.
    let larger = governance::seizure_hash(&env, &user, &treasury, 501);
    client.approve_seizure(&admins[1], &larger);
}

#[test]
#[should_panic(expected = "proposal hash mismatch")]
fn test_approve_payment_token_proposal_rejects_the_opposite_action() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let token = Address::generate(&env);
    client.propose_add_payment_token(&admins[0], &token);

    let remove = governance::payment_token_hash(&env, &PaymentTokenAction::Remove, &token);
    client.approve_payment_token_proposal(&admins[1], &remove);
}

// ============================================================
// Governance completion: signer rotation, execution revalidation,
// timelocked upgrades
// ============================================================

// -- D-09: the contract validates the Ed25519 key, not only the backend ------

/// A structurally valid signer key derived from a seed, so the fixture is
/// reproducible and is a real Ed25519 public key rather than 32 arbitrary
/// bytes.
fn signer_key_from_seed(env: &Env, seed: u8) -> BytesN<32> {
    let signing_key = SigningKey::from_bytes(&[seed; 32]);
    BytesN::from_array(env, &signing_key.verifying_key().to_bytes())
}

fn assert_signer_key_refused(client: &LunarxyTokenClient, admins: &[Address; 5], key: &BytesN<32>) {
    let result = client.try_propose_signer_rotation(&admins[0], key);
    assert!(result.is_err(), "key accepted: {:?}", key.to_array());
    assert!(client.get_signer_rotation_proposal().is_none());
    assert_eq!(
        client.get_signer_key(),
        Some(default_signer_key(&client.env))
    );
}

#[test]
fn test_signer_key_from_a_seed_is_accepted() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let key = signer_key_from_seed(&env, 0x60);
    client.propose_signer_rotation(&admins[0], &key);

    assert_eq!(
        client.get_signer_rotation_proposal().unwrap().new_signer,
        key
    );
}

#[test]
fn test_invalid_signer_key_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // The all-zero value is not a valid Ed25519 public key.
    assert_signer_key_refused(&client, &admins, &BytesN::from_array(&env, &[0u8; 32]));
}

#[test]
fn test_small_order_signer_keys_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // The eight points of order 1, 2, 4 and 8, compressed with the same
    // Ed25519 encoding the contract sees. Taking them from the curve library
    // keeps the vectors from depending on hand-copied bytes.
    let mut seen = [[0u8; 32]; 8];
    let mut count = 0usize;
    for point in curve25519_dalek::constants::EIGHT_TORSION.iter() {
        let encoded = point.compress().to_bytes();
        if seen[..count].contains(&encoded) {
            continue;
        }
        seen[count] = encoded;
        count += 1;
        assert_signer_key_refused(&client, &admins, &BytesN::from_array(&env, &encoded));
    }
    assert_eq!(count, 8);

    // The best-known encodings, spelled out so a regression in the library
    // vectors cannot silently weaken the test.
    let mut identity = [0u8; 32];
    identity[0] = 1;
    assert!(seen[..count].contains(&identity));

    let mut order_two = [0xffu8; 32];
    order_two[0] = 0xec;
    order_two[31] = 0x7f;
    assert!(seen[..count].contains(&order_two));
    assert!(seen[..count].contains(&[0u8; 32]));
}

#[test]
fn test_canonical_large_order_signer_key_is_accepted() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // y = 3 is a canonical encoding of a valid point that is not small order,
    // so it is accepted; the next test uses the same point in a non-canonical
    // encoding.
    let mut y_three = [0u8; 32];
    y_three[0] = 3;
    let point = curve25519_dalek::edwards::CompressedEdwardsY(y_three)
        .decompress()
        .expect("y = 3 decompresses");
    assert!(!point.is_small_order());

    let key = BytesN::from_array(&env, &y_three);
    client.propose_signer_rotation(&admins[0], &key);
    assert_eq!(
        client.get_signer_rotation_proposal().unwrap().new_signer,
        key
    );
}

#[test]
fn test_non_canonical_signer_key_encoding_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // p + 3 = 2^255 - 16. This is the y = 3 point written with a y coordinate
    // at or above the field prime. A permissive verifier reduces it and
    // accepts the same point, so the contract has to reject the encoding.
    let mut non_canonical = [0xffu8; 32];
    non_canonical[0] = 0xf0;
    non_canonical[31] = 0x7f;

    assert_signer_key_refused(&client, &admins, &BytesN::from_array(&env, &non_canonical));
}

#[test]
fn test_off_curve_signer_key_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // y = 2 has no matching x coordinate on the twisted Edwards curve.
    let mut y_two = [0u8; 32];
    y_two[0] = 2;
    assert!(curve25519_dalek::edwards::CompressedEdwardsY(y_two)
        .decompress()
        .is_none());

    assert_signer_key_refused(&client, &admins, &BytesN::from_array(&env, &y_two));
}

#[test]
fn test_execute_revalidates_the_stored_signer_key() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    set_governance_timelock(&env, &client, 0);

    // The propose path refuses this key, so install the proposal directly to
    // prove execution validates the key again instead of trusting storage.
    // The identity encoding is non-zero, canonical and decompresses, so it is
    // refused by the curve check rather than the all-zero shortcut.
    let mut identity = [0u8; 32];
    identity[0] = 1;
    let bad_key = BytesN::from_array(&env, &identity);
    env.as_contract(&client.address, || {
        let proposal = SignerRotationProposal {
            new_signer: bad_key.clone(),
            proposer: admins[0].clone(),
            approvals: vec![
                &env,
                admins[0].clone(),
                admins[1].clone(),
                admins[2].clone(),
            ],
            execute_after: 0,
            expires_at: env.ledger().timestamp() + PROPOSAL_VALIDITY,
            threshold_snapshot: 3,
            committee_epoch: crate::admin::read_governance_epoch(&env),
        };
        env.storage()
            .instance()
            .set(&DataKey::SignerRotationProposal, &proposal);
    });

    let hash = governance::signer_rotation_hash(&env, &bad_key);
    let result = client.try_execute_signer_rotation(&admins[0], &hash);

    assert!(result.is_err());
    assert_eq!(client.get_signer_key(), Some(default_signer_key(&env)));
}

#[test]
fn test_signer_rotation_single_admin_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    // Remove the timelock from the failure condition: a single administrator
    // must be refused on approvals alone.
    set_governance_timelock(&env, &client, 0);

    let new_key = signer_key_from_seed(&env, 0x61);
    client.propose_signer_rotation(&admins[0], &new_key);
    let hash = client.get_signer_rotation_hash().unwrap();

    let result = client.try_execute_signer_rotation(&admins[0], &hash);

    assert!(result.is_err());
    assert_eq!(client.get_signer_key(), Some(default_signer_key(&env)));
    assert!(client.get_signer_rotation_proposal().is_some());
}

#[test]
fn test_signer_rotation_still_requires_the_timelock_after_construction() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let initial = client.get_signer_key().unwrap();
    let new_key = signer_key_from_seed(&env, 0x72);

    client.propose_signer_rotation(&admins[0], &new_key);
    approve_signer_rotation_signed(&client, &admins[1]);
    approve_signer_rotation_signed(&client, &admins[2]);
    let hash = client.get_signer_rotation_hash().unwrap();

    // Full threshold reached, but the 72 h review window has not elapsed.
    assert!(client
        .try_execute_signer_rotation(&admins[0], &hash)
        .is_err());
    assert_eq!(client.get_signer_key(), Some(initial));

    advance_past_the_timelock(&env);
    client.execute_signer_rotation(&admins[0], &hash);
    assert_eq!(client.get_signer_key(), Some(new_key));
}

#[test]
fn test_signer_key_rotated_event_contents() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    set_governance_timelock(&env, &client, 0);

    // Pretend an upgrade already executed so the event can carry the code
    // identity that authorized the rotation.
    let wasm_hash = BytesN::from_array(&env, &[0xab; 32]);
    env.as_contract(&client.address, || {
        env.storage()
            .instance()
            .set(&DataKey::LastExecutedWasmHash, &wasm_hash);
    });

    let new_key = signer_key_from_seed(&env, 0x62);
    client.propose_signer_rotation(&admins[0], &new_key);
    let proposal_id = client.get_signer_rotation_hash().unwrap();
    approve_signer_rotation_signed(&client, &admins[1]);
    approve_signer_rotation_signed(&client, &admins[2]);

    // Reaching the threshold does not rotate anything: execution is explicit.
    assert_eq!(client.get_signer_key(), Some(default_signer_key(&env)));

    client.execute_signer_rotation(&admins[0], &proposal_id);

    // Read the events immediately: the test host keeps only the events of the
    // last contract invocation.
    let expected = crate::event::SignerKeyRotated {
        old_signer: Some(default_signer_key(&env)),
        new_signer: new_key.clone(),
        proposal_id,
        approvals: vec![
            &env,
            admins[0].clone(),
            admins[1].clone(),
            admins[2].clone(),
        ],
        effective_at: 0,
        wasm_hash: Some(wasm_hash),
    };
    let events = env.events().all();
    assert_eq!(
        events.events().last().unwrap(),
        &expected.to_xdr(&env, &client.address)
    );

    assert_eq!(client.get_signer_key(), Some(new_key));
}

#[test]
fn test_changed_proposal_cannot_execute_with_old_approvals() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    set_governance_timelock(&env, &client, 0);

    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[1u8; 32]),
    );
    let reviewed = client.get_upgrade_proposal_hash().unwrap();
    client.cancel_upgrade(&admins[0]);

    // A different target replaces the proposal. The old digest is stale.
    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[2u8; 32]),
    );
    let current = client.get_upgrade_proposal_hash().unwrap();
    assert_ne!(reviewed, current);

    approve_upgrade_signed(&client, &admins[1]);
    approve_upgrade_signed(&client, &admins[2]);

    let result = client.try_execute_upgrade(&admins[0], &reviewed);
    assert!(result.is_err());
    assert_eq!(client.version(), 1);
    assert!(client.get_upgrade_proposal().is_some());
}

#[test]
fn test_substituted_proposal_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let target_a = Address::generate(&env);
    client.propose_add_admin(&admins[0], &target_a);
    let reviewed = client.get_admin_proposal_hash().unwrap();
    client.cancel_admin_proposal(&admins[0]);

    let target_b = Address::generate(&env);
    client.propose_add_admin(&admins[0], &target_b);
    assert_ne!(client.get_admin_proposal_hash().unwrap(), reviewed);

    // The approval refers to a proposal that no longer exists.
    let result = client.try_approve_admin_proposal(&admins[1], &reviewed);
    assert!(result.is_err());
    assert_eq!(client.get_admins().len(), 5);
}

#[test]
fn test_threshold_change_invalidates_open_approvals() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[0x11; 32]),
    );
    let upgrade_hash = client.get_upgrade_proposal_hash().unwrap();

    // Change the threshold while the upgrade proposal is open.
    client.propose_change_threshold(&admins[0], &2);
    approve_threshold_signed(&client, &admins[1]);
    approve_threshold_signed(&client, &admins[2]);
    assert_eq!(client.get_threshold(), 2);

    // The approval from the old committee generation is refused.
    let result = client.try_approve_upgrade(&admins[1], &upgrade_hash);
    assert!(result.is_err());
    assert!(client.get_upgrade_proposal().is_some());
}

#[test]
fn test_execution_rechecks_preconditions() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let treasury = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    client.propose_freeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);
    assert!(client.is_frozen(&user));

    // Propose a seizure while the target is frozen...
    client.propose_seizure(&admins[0], &user, &treasury, &500);
    let seizure_hash = client.get_seizure_proposal_hash().unwrap();

    // ...then unfreeze it before the seizure gathers enough approvals.
    client.propose_unfreeze(&admins[0], &user);
    approve_freeze_signed(&client, &admins[1]);
    approve_freeze_signed(&client, &admins[2]);
    assert!(!client.is_frozen(&user));

    // Two more approvals reach the threshold; the second one would execute,
    // but execution revalidates the frozen precondition and refuses to move
    // funds.
    client.approve_seizure(&admins[1], &seizure_hash);
    let result = client.try_approve_seizure(&admins[2], &seizure_hash);
    assert!(result.is_err());
    assert_eq!(client.balance(&user), 1000);
    assert_eq!(client.balance(&treasury), 0);
}

#[test]
fn test_concurrent_governance_changes_serialized() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let new_admin = Address::generate(&env);

    // Two governance changes are open at once (different proposal slots).
    client.propose_add_admin(&admins[0], &new_admin);
    let admin_hash = client.get_admin_proposal_hash().unwrap();
    client.propose_change_threshold(&admins[0], &2);
    let threshold_hash = client.get_threshold_proposal_hash().unwrap();

    // A second proposal of the same kind cannot coexist.
    let another = Address::generate(&env);
    assert!(client.try_propose_add_admin(&admins[1], &another).is_err());

    // The admin change commits first and bumps the committee generation.
    client.approve_admin_proposal(&admins[1], &admin_hash);
    client.approve_admin_proposal(&admins[2], &admin_hash);
    assert_eq!(client.get_admins().len(), 6);

    // The threshold proposal opened under the old committee cannot commit.
    let result = client.try_approve_threshold_proposal(&admins[1], &threshold_hash);
    assert!(result.is_err());
    assert_eq!(client.get_threshold(), 3);
    assert!(client.get_threshold_proposal().is_some());
}

#[test]
fn test_upgrade_before_window_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[0x21; 32]),
    );
    let hash = client.get_upgrade_proposal_hash().unwrap();
    approve_upgrade_signed(&client, &admins[1]);
    approve_upgrade_signed(&client, &admins[2]);

    let proposal = client.get_upgrade_proposal().unwrap();
    assert_eq!(
        proposal.execute_after,
        crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK
    );
    assert_eq!(proposal.approvals.len(), 3);

    let result = client.try_execute_upgrade(&admins[0], &hash);
    assert!(result.is_err());
    assert_eq!(client.version(), 1);
    assert!(client.get_upgrade_proposal().is_some());
}

#[test]
fn test_expired_upgrade_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    set_governance_timelock(&env, &client, 0);

    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[0x22; 32]),
    );
    let hash = client.get_upgrade_proposal_hash().unwrap();
    approve_upgrade_signed(&client, &admins[1]);
    approve_upgrade_signed(&client, &admins[2]);

    env.ledger().set_timestamp(PROPOSAL_VALIDITY + 1);

    let result = client.try_execute_upgrade(&admins[0], &hash);
    assert!(result.is_err());
    assert_eq!(client.version(), 1);
    assert!(client.get_upgrade_proposal().is_some());
}

#[test]
fn test_emergency_pause_independent_of_upgrade() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.propose_upgrade(
        &admins[0],
        &soroban_sdk::BytesN::from_array(&env, &[0x23; 32]),
    );
    let hash = client.get_upgrade_proposal_hash().unwrap();
    approve_upgrade_signed(&client, &admins[1]);
    approve_upgrade_signed(&client, &admins[2]);

    // Pause is immediate: it does not wait for the upgrade timelock.
    client.pause(&admins[0]);
    assert!(client.is_paused());

    // Pausing does not authorize the upgrade: the window is still closed and
    // the proposal remains pending.
    let result = client.try_execute_upgrade(&admins[0], &hash);
    assert!(result.is_err());
    assert_eq!(client.version(), 1);
    assert!(client.get_upgrade_proposal().is_some());
    assert!(client.is_paused());
}

// ============================================================
// Global pause covers every value-moving entry point (decision 30)
// ============================================================

fn create_token_with<'a>(
    env: &'a Env,
    admin_count: u32,
    threshold: u32,
) -> (LunarxyTokenClient<'a>, soroban_sdk::Vec<Address>) {
    let mut admins = soroban_sdk::Vec::new(env);
    for _ in 0..admin_count {
        admins.push_back(Address::generate(env));
    }
    let registry_id = env.register(MockComplianceRegistry, (true,));
    let client = register_token(
        env,
        admins.clone(),
        threshold,
        &registry_id,
        &default_signer_key(env),
        soroban_sdk::Vec::new(env),
    );
    (client, admins)
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_burn_from_blocked_when_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);
    client.pause(&admins[0]);

    client.burn_from(&spender, &user, &100);
}

#[test]
#[should_panic(expected = "contract is paused")]
fn test_approve_blocked_when_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    let spender = Address::generate(&env);

    client.mint(&admins[0], &user, &1000);
    client.pause(&admins[0]);

    client.approve(&user, &spender, &500, &10000);
}

#[test]
fn test_governance_still_available_while_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    client.pause(&admins[0]);
    assert!(client.is_paused());

    // Reads, proposals and approvals stay available: only value moves stop.
    assert_eq!(client.get_admins().len(), 5);
    assert_eq!(client.get_threshold(), 3);
    client.propose_freeze(&admins[0], &Address::generate(&env));
    assert!(client.get_freeze_proposal().is_some());
    assert!(client.get_freeze_proposal_hash().is_some());
    client.propose_upgrade(&admins[0], &BytesN::from_array(&env, &[0x41; 32]));
    assert!(client.get_upgrade_proposal().is_some());
    assert!(client.is_paused());
}

#[test]
fn test_recovery_burn_while_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);

    client.mint(&admins[0], &user, &500);
    client.pause(&admins[0]);

    // The ordinary burn path is closed; recovery is the explicit M-of-N route.
    assert!(client.try_burn(&user, &200).is_err());
    assert_eq!(client.balance(&user), 500);

    client.propose_recovery_burn(&admins[0], &user, &200);
    let hash = client.get_recovery_proposal_hash().unwrap();
    let proposal = client.get_recovery_proposal().unwrap();
    assert_eq!(
        proposal.execute_after,
        crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK
    );
    assert_eq!(proposal.expires_at, crate::storage_types::PROPOSAL_VALIDITY);
    approve_recovery_signed(&client, &admins[1]);

    // Reaching the threshold does not burn: execution is a separate step.
    approve_recovery_signed(&client, &admins[2]);
    assert_eq!(client.balance(&user), 500);

    // And it waits for the timelock even with the full threshold.
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&user), 500);

    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);

    assert_eq!(client.balance(&user), 300);
    assert_eq!(client.total_supply(), 300);
    assert!(client.get_recovery_proposal().is_none());
    assert!(client.is_paused());
}

#[test]
fn test_recovery_burn_available_while_not_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);
    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);

    assert_eq!(client.balance(&user), 400);
}

// ============================================================
// M-of-N sweep of accidental residue (decision 18, task 13.9)
// ============================================================

#[test]
fn test_sweep_residue_executes_with_threshold_and_event() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let destination = Address::generate(&env);

    // Residue: tokens transferred to the token contract itself by mistake.
    seed_balance(&env, &client.address, &client.address, 777);
    assert_eq!(client.balance(&client.address), 777);

    client.propose_sweep(&admins[0], &destination, &500);
    let hash = client.get_recovery_proposal_hash().unwrap();

    // One approval is not enough, and execution refuses an unapproved action.
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&destination), 0);

    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);
    assert_eq!(client.balance(&destination), 0);

    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);

    // Read the events immediately: the test host keeps only the events of the
    // last contract invocation.
    let expected = crate::event::RecoveryExecuted {
        target: destination.clone(),
        kind: soroban_sdk::String::from_str(&env, "sweep"),
        amount: 500,
        approvals: vec![
            &env,
            admins[0].clone(),
            admins[1].clone(),
            admins[2].clone(),
        ],
    };
    let events = env.events().all();
    assert_eq!(
        events.events().last().unwrap(),
        &expected.to_xdr(&env, &client.address)
    );

    assert_eq!(client.balance(&destination), 500);
    assert_eq!(client.balance(&client.address), 277);
    assert_eq!(client.total_supply(), 777);
    assert!(client.get_recovery_proposal().is_none());
}

#[test]
fn test_sweep_unauthorized_call_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let destination = Address::generate(&env);
    let outsider = Address::generate(&env);

    seed_balance(&env, &client.address, &client.address, 400);
    client.propose_sweep(&admins[0], &destination, &400);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);

    // A non-administrator cannot execute the approved action.
    assert!(client.try_execute_recovery(&outsider, &hash).is_err());
    assert_eq!(client.balance(&destination), 0);
    assert_eq!(client.balance(&client.address), 400);
    assert!(client.get_recovery_proposal().is_some());
}

#[test]
fn test_recovery_reentrant_execution_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let destination = Address::generate(&env);

    seed_balance(&env, &client.address, &client.address, 250);
    client.propose_sweep(&admins[0], &destination, &250);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);

    // Simulate an execution that is already in flight: the guard is set.
    env.as_contract(&client.address, || {
        env.storage().instance().set(&DataKey::RecoveryLock, &true);
    });
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&destination), 0);
    assert_eq!(client.balance(&client.address), 250);
    assert!(client.get_recovery_proposal().is_some());

    // Releasing the guard lets the same approved action execute exactly once.
    env.as_contract(&client.address, || {
        env.storage().instance().set(&DataKey::RecoveryLock, &false);
    });
    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);
    assert_eq!(client.balance(&destination), 250);
    assert!(client.get_recovery_proposal().is_none());
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
}

#[test]
fn test_sweep_destination_cannot_be_the_contract() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    seed_balance(&env, &client.address, &client.address, 100);

    let result = client.try_propose_sweep(&admins[0], &client.address, &100);
    assert!(result.is_err());
    assert!(client.get_recovery_proposal().is_none());
}

#[test]
fn test_recovery_approval_binds_to_the_reviewed_digest() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);

    // A different amount is a different proposal.
    let proposal = client.get_recovery_proposal().unwrap();
    let other = governance::recovery_hash(
        &env,
        &RecoveryKind::Burn,
        &user,
        101,
        proposal.execute_after,
        proposal.expires_at,
    );
    assert!(client.try_approve_recovery(&admins[1], &other).is_err());
    assert_eq!(client.get_recovery_proposal().unwrap().approvals.len(), 1);

    // A different execution window is also a different proposal: the digest
    // binds the timelock and the expiry an approver reviewed.
    let shifted = governance::recovery_hash(
        &env,
        &RecoveryKind::Burn,
        &user,
        100,
        proposal.execute_after + 1,
        proposal.expires_at,
    );
    assert!(client.try_approve_recovery(&admins[1], &shifted).is_err());
    assert_eq!(client.get_recovery_proposal().unwrap().approvals.len(), 1);
}

#[test]
fn test_recovery_before_the_timelock_is_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);

    // One second before the window opens the burn is refused.
    env.ledger()
        .set_timestamp(crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK - 1);
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&user), 500);
    assert!(client.get_recovery_proposal().is_some());

    // The first second of the window is enough.
    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);
    assert_eq!(client.balance(&user), 400);
}

#[test]
fn test_expired_recovery_is_refused_and_can_be_replaced() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);

    env.ledger()
        .set_timestamp(crate::storage_types::PROPOSAL_VALIDITY + 1);

    // Past the expiry the action authorizes nothing.
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&user), 500);
    assert!(client.get_recovery_proposal().is_some());

    // The expired slot does not block a new proposal from scratch.
    client.propose_recovery_burn(&admins[0], &user, &50);
    let proposal = client.get_recovery_proposal().unwrap();
    assert_eq!(proposal.amount, 50);
    assert_eq!(
        proposal.execute_after,
        crate::storage_types::PROPOSAL_VALIDITY
            + 1
            + crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK
    );
}

#[test]
fn test_recovery_approval_rejected_after_expiry() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();

    env.ledger()
        .set_timestamp(crate::storage_types::PROPOSAL_VALIDITY + 1);

    // A closed window records no consent: the approval is refused and the
    // stored approval set is unchanged.
    assert!(client.try_approve_recovery(&admins[1], &hash).is_err());
    assert_eq!(client.get_recovery_proposal().unwrap().approvals.len(), 1);
}

#[test]
fn test_expired_recovery_replacement_emits_superseded_event() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let stale_hash = client.get_recovery_proposal_hash().unwrap();

    env.ledger()
        .set_timestamp(crate::storage_types::PROPOSAL_VALIDITY + 1);
    client.propose_recovery_burn(&admins[0], &user, &50);

    // The replaced proposal stays in the audit trail with its proposer and the
    // digest an approver would have reviewed.
    let expected = crate::event::RecoveryProposalSuperseded {
        previous_proposer: admins[0].clone(),
        previous_proposal_hash: stale_hash,
    };
    let events = env.events().all();
    assert!(events
        .events()
        .iter()
        .any(|event| *event == expected.to_xdr(&env, &client.address)));
    assert_eq!(client.get_recovery_proposal().unwrap().amount, 50);
}

#[test]
fn test_recovery_requires_the_whole_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);

    // Two of three approvals and an open window: still refused.
    advance_past_the_timelock(&env);
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&user), 500);
    assert_eq!(client.get_recovery_proposal().unwrap().approvals.len(), 2);
}

#[test]
fn test_recovery_stale_committee_is_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);

    // A committee change bumps the generation, so the approvals collected
    // under the old one no longer authorize the burn.
    client.propose_add_admin(&admins[0], &Address::generate(&env));
    let admin_hash = client.get_admin_proposal_hash().unwrap();
    client.approve_admin_proposal(&admins[1], &admin_hash);
    client.approve_admin_proposal(&admins[2], &admin_hash);

    advance_past_the_timelock(&env);
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&user), 500);
    assert!(client.get_recovery_proposal().is_some());
}

#[test]
fn test_recovery_executes_exactly_once() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);

    client.propose_recovery_burn(&admins[0], &user, &100);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);

    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);
    assert_eq!(client.balance(&user), 400);
    assert!(client.get_recovery_proposal().is_none());

    // The slot is cleared, so replaying the same digest finds no proposal.
    assert!(client.try_execute_recovery(&admins[0], &hash).is_err());
    assert_eq!(client.balance(&user), 400);
    assert_eq!(client.total_supply(), 400);
}

// ============================================================
// Unified TTL policy (decision 42, task 13.7)
// ============================================================

fn instance_ttl(env: &Env, contract: &Address) -> u32 {
    env.as_contract(contract, || env.storage().instance().get_ttl())
}

fn nonce_ttl(env: &Env, contract: &Address, account: &Address) -> u32 {
    env.as_contract(contract, || {
        env.storage()
            .persistent()
            .get_ttl(&DataKey::Nonce(account.clone()))
    })
}

#[test]
fn test_instance_ttl_started_in_constructor() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);

    assert!(
        instance_ttl(&env, &client.address) >= crate::storage_types::INSTANCE_LIFETIME_THRESHOLD
    );
}

#[test]
fn test_nonce_ttl_covers_quote_validity_and_operational_window() {
    let env = Env::default();
    let (client, _admins, signing_key, _signer_key) = setup_user_mint(&env);
    let caller = Address::generate(&env);
    let quote_id = BytesN::from_array(&env, &[0x51; 16]);

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        100,
        100,
        &quote_id,
        0,
        EXPIRES_AT,
    );
    client.user_mint(
        &caller,
        &100,
        &100,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );

    let ttl = nonce_ttl(&env, &client.address, &caller);
    assert_eq!(ttl, NONCE_BUMP_AMOUNT);
    assert!(ttl >= QUOTE_VALIDITY_LEDGERS + OPERATIONAL_WINDOW_LEDGERS);
}

#[test]
fn test_admin_write_extends_instance_ttl() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // Leave the instance 100 ledgers from archival but still live.
    env.ledger()
        .set_sequence_number(crate::storage_types::INSTANCE_BUMP_AMOUNT - 100);
    assert_eq!(instance_ttl(&env, &client.address), 100);

    let new_admin = Address::generate(&env);
    client.propose_add_admin(&admins[0], &new_admin);
    approve_admin_signed(&client, &admins[1]);
    approve_admin_signed(&client, &admins[2]);
    assert_eq!(client.get_admins().len(), 6);

    assert!(instance_ttl(&env, &client.address) >= crate::storage_types::INSTANCE_BUMP_AMOUNT);
}

#[test]
fn test_archived_and_restored_nonce_cannot_replay() {
    let env = Env::default();
    let (client, _admins, signing_key, _signer_key) = setup_user_mint(&env);
    let caller = Address::generate(&env);
    let quote_id = BytesN::from_array(&env, &[0x52; 16]);
    // Expiry is deliberately far away: it must not be what stops the replay.
    let expires_at = u64::MAX;

    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        100,
        100,
        &quote_id,
        0,
        expires_at,
    );
    client.user_mint(
        &caller,
        &100,
        &100,
        &quote_id,
        &0u64,
        &expires_at,
        &signature,
    );
    assert_eq!(client.get_nonce(&caller), 1);

    // Advance past the nonce TTL. The entry is archived; the test host restores
    // it (with its stored value) the next time it is read, which is exactly the
    // state a restore transaction would leave behind.
    env.ledger().set_sequence_number(NONCE_BUMP_AMOUNT + 10);
    assert_eq!(client.get_nonce(&caller), 1);
    // The restored entry is live again (the host restores it with at least the
    // minimum persistent TTL).
    assert!(nonce_ttl(&env, &client.address, &caller) > 0);

    // The restored nonce still refuses the consumed signature.
    let replay = client.try_user_mint(
        &caller,
        &100,
        &100,
        &quote_id,
        &0u64,
        &expires_at,
        &signature,
    );
    assert!(replay.is_err());
    assert_eq!(client.balance(&caller), 100);
    assert_eq!(client.get_nonce(&caller), 1);
}

// ============================================================
// Administrator set bounds (decision 45, task 13.8)
// ============================================================

#[test]
#[should_panic(expected = "maximum 10 admins allowed")]
fn test_constructor_eleven_admins_rejected() {
    let env = Env::default();
    let (client, _admins) = create_token_with(&env, 11, 3);
    let _ = client.get_admins();
}

#[test]
#[should_panic(expected = "maximum 10 admins allowed")]
fn test_eleventh_admin_proposal_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token_with(&env, 10, 3);

    let eleventh = Address::generate(&env);
    client.propose_add_admin(&admins.get(0).unwrap(), &eleventh);
}

#[test]
fn test_admin_set_at_maximum_is_accepted() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token_with(&env, 9, 3);

    let tenth = Address::generate(&env);
    client.propose_add_admin(&admins.get(0).unwrap(), &tenth);
    approve_admin_signed(&client, &admins.get(1).unwrap());
    approve_admin_signed(&client, &admins.get(2).unwrap());

    assert_eq!(client.get_admins().len(), 10);
}

#[test]
#[should_panic(expected = "minimum 3 admins required")]
fn test_admin_removal_below_minimum_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    // Threshold 1 so the size check, not the quorum check, is what refuses.
    let (client, admins) = create_token_with(&env, 3, 1);

    client.propose_remove_admin(&admins.get(0).unwrap(), &admins.get(2).unwrap());
}

#[test]
fn test_admin_execution_rechecks_the_bound() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token_with(&env, 9, 3);

    let tenth = Address::generate(&env);
    client.propose_add_admin(&admins.get(0).unwrap(), &tenth);
    let hash = client.get_admin_proposal_hash().unwrap();

    // The committee grows behind the open proposal without the epoch bumping
    // (test-only direct write). Execution must catch the resulting 11.
    let mut grown = client.get_admins();
    grown.push_back(Address::generate(&env));
    env.as_contract(&client.address, || {
        crate::admin::write_admins(&env, &grown);
    });
    assert_eq!(client.get_admins().len(), 10);

    approve_admin_signed(&client, &admins.get(1).unwrap());
    let result = client.try_approve_admin_proposal(&admins.get(2).unwrap(), &hash);
    assert!(result.is_err());
    assert_eq!(client.get_admins().len(), 10);
    assert!(client.get_admin_proposal().is_some());
}

#[test]
fn test_admin_change_emits_event() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let new_admin = Address::generate(&env);

    client.propose_add_admin(&admins[0], &new_admin);
    approve_admin_signed(&client, &admins[1]);
    approve_admin_signed(&client, &admins[2]);

    let expected = crate::event::AdminAdded {
        new_admin: new_admin.clone(),
        approvals: vec![
            &env,
            admins[0].clone(),
            admins[1].clone(),
            admins[2].clone(),
        ],
    };
    let events = env.events().all();
    assert_eq!(
        events.events().last().unwrap(),
        &expected.to_xdr(&env, &client.address)
    );
}

// ============================================================
// Compliance registry enforcement (security-hardening 14.4)
//
// `transfer`, `transfer_from` and both mint paths consult the registry stored
// on the token. Non-compliant, paused, unreadable and unset registries all
// deny the action before any balance, supply or nonce changes.
// ============================================================

#[test]
fn test_transfer_to_non_compliant_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let sender = Address::generate(&env);
    let blocked = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);
    registry.set_compliant(&blocked, &false);

    let result = client.try_transfer(&sender, &blocked, &100);
    assert!(result.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.balance(&blocked), 0);
}

#[test]
fn test_transfer_by_non_compliant_holder_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let sender = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);
    registry.set_compliant(&sender, &false);

    let result = client.try_transfer(&sender, &recipient, &100);
    assert!(result.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.balance(&recipient), 0);
}

#[test]
fn test_transfer_from_non_compliant_sender_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let sender = Address::generate(&env);
    let spender = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);
    client.approve(&sender, &spender, &500, &10000);
    registry.set_compliant(&sender, &false);

    let result = client.try_transfer_from(&spender, &sender, &recipient, &100);
    assert!(result.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.balance(&recipient), 0);
    assert_eq!(client.allowance(&sender, &spender), 500);
}

#[test]
fn test_transfer_from_non_compliant_recipient_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let sender = Address::generate(&env);
    let spender = Address::generate(&env);
    let blocked = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);
    client.approve(&sender, &spender, &500, &10000);
    registry.set_compliant(&blocked, &false);

    let result = client.try_transfer_from(&spender, &sender, &blocked, &100);
    assert!(result.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.allowance(&sender, &spender), 500);
}

#[test]
fn test_mint_to_non_compliant_refused() {
    let env = Env::default();
    let (client, _admins, signing_key, _) = setup_user_mint(&env);
    let registry = compliance_registry(&env, &client);

    let caller = Address::generate(&env);
    registry.set_compliant(&caller, &false);

    let amount: i128 = 500;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x61; 16]);
    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
    );

    let result = client.try_user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.total_supply(), 0);
    assert_eq!(client.get_nonce(&caller), 0);
}

#[test]
fn test_mint_with_token_to_non_compliant_refused() {
    let env = Env::default();
    let (client, admins, signing_key, _) = setup_user_mint(&env);
    let registry = compliance_registry(&env, &client);

    let caller = Address::generate(&env);
    let treasury = Address::generate(&env);
    let amount: i128 = 500;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x62; 16]);

    let token = register_payment_token(&env, 0, 0, &caller, total_payment);
    allowlist_payment_token(&client, &admins, &token.address);
    registry.set_compliant(&caller, &false);

    let signature = sign_user_mint_with_token(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
        &token.address,
        &treasury,
    );

    let result = client.try_user_mint_with_token(
        &caller,
        &amount,
        &token.address,
        &treasury,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(result.is_err());
    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.total_supply(), 0);
    assert_eq!(client.get_nonce(&caller), 0);
    // The payment never moved: compliance is checked before the transfer.
    assert_eq!(token.balance(&caller), total_payment);
    assert_eq!(token.balance(&treasury), 0);
}

#[test]
fn test_registry_pause_blocks_token_movement() {
    let env = Env::default();
    let (client, admins, signing_key, _) = setup_user_mint(&env);
    let registry = compliance_registry(&env, &client);

    let sender = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);
    let caller = Address::generate(&env);

    registry.set_paused(&true);

    let transfer = client.try_transfer(&sender, &recipient, &100);
    assert!(transfer.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.balance(&recipient), 0);

    let amount: i128 = 500;
    let total_payment: i128 = 100;
    let quote_id = BytesN::from_array(&env, &[0x63; 16]);
    let signature = sign_user_mint(
        &env,
        &client,
        &signing_key,
        &caller,
        amount,
        total_payment,
        &quote_id,
        0,
        EXPIRES_AT,
    );
    let mint = client.try_user_mint(
        &caller,
        &amount,
        &total_payment,
        &quote_id,
        &0u64,
        &EXPIRES_AT,
        &signature,
    );
    assert!(mint.is_err());
    assert_eq!(client.balance(&caller), 0);
    assert_eq!(client.get_nonce(&caller), 0);
}

#[test]
fn test_registry_unreachable_denies_movement() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let sender = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);

    // A registry whose read reverts must deny, not approve.
    registry.set_unreachable(&true);
    let reverting = client.try_transfer(&sender, &recipient, &100);
    assert!(reverting.is_err());
    assert_eq!(client.balance(&sender), 1000);

    // Same outcome for an address that is not a deployed contract at all.
    registry.set_unreachable(&false);
    set_compliance_registry(&env, &client, &Address::generate(&env));
    let absent = client.try_transfer(&sender, &recipient, &100);
    assert!(absent.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.balance(&recipient), 0);
}

#[test]
fn test_registry_not_configured_denies_movement() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let sender = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);

    clear_compliance_registry(&env, &client);
    assert_eq!(client.get_compliance_registry(), None);

    let result = client.try_transfer(&sender, &recipient, &100);
    assert!(result.is_err());
    assert_eq!(client.balance(&sender), 1000);
    assert_eq!(client.balance(&recipient), 0);
}

#[test]
fn test_registry_without_pause_entry_point_still_enforces_compliance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    // The current `compliant-id` exposes only `is_compliant`; a failed pause
    // probe must not be mistaken for a denial or for approval.
    let registry_id = env.register(MockLegacyComplianceRegistry, ());
    let registry = MockLegacyComplianceRegistryClient::new(&env, &registry_id);
    set_compliance_registry(&env, &client, &registry_id);

    let sender = Address::generate(&env);
    let recipient = Address::generate(&env);
    client.mint(&admins[0], &sender, &1000);

    client.transfer(&sender, &recipient, &100);
    assert_eq!(client.balance(&recipient), 100);

    registry.set_compliant(&recipient, &false);
    let blocked = client.try_transfer(&sender, &recipient, &100);
    assert!(blocked.is_err());
    assert_eq!(client.balance(&recipient), 100);
}

#[test]
fn test_min_compliance_level_is_one() {
    let env = Env::default();
    let (client, _admins) = create_token(&env);
    assert_eq!(client.get_min_compliance_level(), 1);
}

#[test]
fn test_burn_by_compliant_holder_succeeds() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    client.burn(&user, &300);

    assert_eq!(client.balance(&user), 700);
    assert_eq!(client.total_supply(), 700);
}

#[test]
fn test_burn_by_non_compliant_holder_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    registry.set_compliant(&user, &false);

    let result = client.try_burn(&user, &300);
    assert!(result.is_err());
    assert_eq!(client.balance(&user), 1000);
    assert_eq!(client.total_supply(), 1000);
}

#[test]
fn test_burn_from_by_non_compliant_holder_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);
    registry.set_compliant(&user, &false);

    let result = client.try_burn_from(&spender, &user, &200);
    assert!(result.is_err());
    assert_eq!(client.balance(&user), 1000);
    assert_eq!(client.total_supply(), 1000);
    // The allowance is untouched: compliance is checked before spending it.
    assert_eq!(client.allowance(&user, &spender), 500);
}

#[test]
fn test_burn_from_by_compliant_holder_succeeds() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);

    client.burn_from(&spender, &user, &200);

    assert_eq!(client.balance(&user), 800);
    assert_eq!(client.total_supply(), 800);
    assert_eq!(client.allowance(&user, &spender), 300);
}

#[test]
fn test_burn_denied_when_registry_paused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let user = Address::generate(&env);
    let spender = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    client.approve(&user, &spender, &500, &10000);

    registry.set_paused(&true);

    assert!(client.try_burn(&user, &300).is_err());
    assert!(client.try_burn_from(&spender, &user, &200).is_err());
    assert_eq!(client.balance(&user), 1000);
    assert_eq!(client.total_supply(), 1000);
    assert_eq!(client.allowance(&user, &spender), 500);
}

#[test]
fn test_burn_denied_when_registry_unreachable() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);
    let registry = compliance_registry(&env, &client);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    // A registry whose read reverts must deny the burn.
    registry.set_unreachable(&true);
    assert!(client.try_burn(&user, &300).is_err());
    assert_eq!(client.balance(&user), 1000);

    // Same outcome for an address that is not a deployed contract at all.
    registry.set_unreachable(&false);
    set_compliance_registry(&env, &client, &Address::generate(&env));
    assert!(client.try_burn(&user, &300).is_err());
    assert_eq!(client.balance(&user), 1000);
    assert_eq!(client.total_supply(), 1000);
}

#[test]
fn test_burn_denied_when_registry_not_configured() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);

    clear_compliance_registry(&env, &client);
    assert_eq!(client.get_compliance_registry(), None);

    assert!(client.try_burn(&user, &300).is_err());
    assert_eq!(client.balance(&user), 1000);
    assert_eq!(client.total_supply(), 1000);
}

#[test]
fn test_token_pause_still_blocks_a_compliant_burn() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &1000);
    client.pause(&admins[0]);

    // The registry reports the holder compliant, but the token pause wins.
    assert!(client.try_burn(&user, &300).is_err());
    assert_eq!(client.balance(&user), 1000);

    client.propose_unpause(&admins[0]);
    approve_unpause_signed(&client, &admins[1]);
    approve_unpause_signed(&client, &admins[2]);
    assert!(!client.is_paused());

    client.burn(&user, &300);
    assert_eq!(client.balance(&user), 700);
}

#[test]
fn test_recovery_burn_is_exempt_from_compliance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let user = Address::generate(&env);
    client.mint(&admins[0], &user, &500);
    client.pause(&admins[0]);

    // No registry at all: the ordinary path fails closed, the committee path
    // still works, because recovery must not depend on an external contract.
    clear_compliance_registry(&env, &client);
    assert!(client.try_burn(&user, &200).is_err());

    client.propose_recovery_burn(&admins[0], &user, &200);
    let hash = client.get_recovery_proposal_hash().unwrap();
    approve_recovery_signed(&client, &admins[1]);
    approve_recovery_signed(&client, &admins[2]);
    advance_past_the_timelock(&env);
    client.execute_recovery(&admins[0], &hash);

    assert_eq!(client.balance(&user), 300);
    assert_eq!(client.total_supply(), 300);
}

// ============================================================
// Compliance registry change (security-hardening 14.5, D-10)
//
// The registry address is configuration, so it changes only through the same
// M-of-N flow as the payment-token allowlist, plus the governance review
// window: one administrator can open a proposal, the threshold records consent,
// and an explicit `execute_compliance_registry` lands the change between
// `execute_after` and `expires_at`.
// ============================================================

fn register_second_registry<'a>(env: &'a Env) -> MockComplianceRegistryClient<'a> {
    let registry_id = env.register(MockComplianceRegistry, (true,));
    MockComplianceRegistryClient::new(env, &registry_id)
}

#[test]
fn test_registry_address_change_requires_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);

    // One administrator alone cannot change it: the proposer's approval is
    // recorded, the proposal stays open and the configured address is intact.
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    assert_eq!(client.get_compliance_registry(), Some(current.clone()));
    assert_eq!(client.get_compliance_proposal().unwrap().approvals.len(), 1);

    approve_registry_signed(&client, &admins[1]);
    assert_eq!(client.get_compliance_registry(), Some(current.clone()));

    // The threshold is reached; the address still does not change.
    approve_registry_signed(&client, &admins[2]);
    assert_eq!(client.get_compliance_registry(), Some(current.clone()));
    let proposal = client.get_compliance_proposal().unwrap();
    assert_eq!(proposal.approvals.len(), 3);
    assert_eq!(
        proposal.execute_after,
        crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK
    );
    assert_eq!(proposal.expires_at, crate::storage_types::PROPOSAL_VALIDITY);

    // ... and it still waits for the timelock.
    let hash = client.get_compliance_proposal_hash().unwrap();
    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
    assert_eq!(client.get_compliance_registry(), Some(current.clone()));

    advance_past_the_timelock(&env);
    client.execute_compliance_registry(&admins[0], &hash);

    // Read the events before any other contract call: the test host keeps only
    // the events of the last invocation.
    let expected = crate::event::ComplianceRegistryChanged {
        old_registry: Some(current.clone()),
        new_registry: new_registry.address.clone(),
        approvals: vec![
            &env,
            admins[0].clone(),
            admins[1].clone(),
            admins[2].clone(),
        ],
    };
    let events = env.events().all();
    assert_eq!(
        events.events().last().unwrap(),
        &expected.to_xdr(&env, &client.address)
    );

    assert_eq!(
        client.get_compliance_registry(),
        Some(new_registry.address.clone())
    );
    assert!(client.get_compliance_proposal().is_none());
}

#[test]
fn test_registry_change_approval_binds_to_the_digest() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);

    let other_registry = register_second_registry(&env);
    let wrong = governance::compliance_registry_hash(&env, &other_registry.address);
    assert!(client
        .try_approve_compliance_registry(&admins[1], &wrong)
        .is_err());
    assert_eq!(client.get_compliance_registry(), Some(current.clone()));

    approve_registry_signed(&client, &admins[1]);
    approve_registry_signed(&client, &admins[2]);
    assert_eq!(client.get_compliance_registry(), Some(current.clone()));

    advance_past_the_timelock(&env);
    let hash = client.get_compliance_proposal_hash().unwrap();
    client.execute_compliance_registry(&admins[0], &hash);
    assert_eq!(
        client.get_compliance_registry(),
        Some(new_registry.address.clone())
    );
}

#[test]
fn test_registry_change_requires_the_whole_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    approve_registry_signed(&client, &admins[1]);

    // Two of three approvals, and the window is open: still refused.
    advance_past_the_timelock(&env);
    let hash = client.get_compliance_proposal_hash().unwrap();
    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
    assert_eq!(client.get_compliance_registry(), Some(current));
    assert_eq!(client.get_compliance_proposal().unwrap().approvals.len(), 2);
}

#[test]
fn test_registry_change_expires() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    approve_registry_signed(&client, &admins[1]);
    approve_registry_signed(&client, &admins[2]);
    let hash = client.get_compliance_proposal_hash().unwrap();

    env.ledger()
        .set_timestamp(crate::storage_types::PROPOSAL_VALIDITY + 1);

    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
    assert_eq!(client.get_compliance_registry(), Some(current));
    assert!(client.get_compliance_proposal().is_some());

    // An expired proposal authorizes nothing, so a fresh one may replace it.
    let third = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &third.address);
    assert_eq!(
        client.get_compliance_proposal().unwrap().new_registry,
        third.address
    );
}

#[test]
fn test_registry_change_executes_once_and_requires_an_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    approve_registry_signed(&client, &admins[1]);
    approve_registry_signed(&client, &admins[2]);
    advance_past_the_timelock(&env);
    let hash = client.get_compliance_proposal_hash().unwrap();

    let outsider = Address::generate(&env);
    assert!(client
        .try_execute_compliance_registry(&outsider, &hash)
        .is_err());
    assert_eq!(client.get_compliance_proposal().unwrap().approvals.len(), 3);

    client.execute_compliance_registry(&admins[0], &hash);
    assert_eq!(
        client.get_compliance_registry(),
        Some(new_registry.address.clone())
    );
    assert!(client.get_compliance_proposal().is_none());

    // The slot is gone: a second execution has nothing to execute.
    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
}

#[test]
fn test_registry_change_stale_committee_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    approve_registry_signed(&client, &admins[1]);
    approve_registry_signed(&client, &admins[2]);
    let hash = client.get_compliance_proposal_hash().unwrap();

    // The committee changes after the proposal was approved: the change opened
    // under the old generation can no longer be executed, even inside its
    // window.
    client.propose_add_admin(&admins[0], &Address::generate(&env));
    let admin_hash = client.get_admin_proposal_hash().unwrap();
    client.approve_admin_proposal(&admins[1], &admin_hash);
    client.approve_admin_proposal(&admins[2], &admin_hash);

    advance_past_the_timelock(&env);
    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
    assert_eq!(client.get_compliance_registry(), Some(current));
    assert!(client.get_compliance_proposal().is_some());
}

#[test]
fn test_registry_change_revalidates_the_target_at_execution() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    approve_registry_signed(&client, &admins[1]);
    approve_registry_signed(&client, &admins[2]);
    let hash = client.get_compliance_proposal_hash().unwrap();

    // The proposed registry stops answering between proposal and execution:
    // writing it would freeze every movement, so execution refuses it.
    new_registry.set_unreachable(&true);

    advance_past_the_timelock(&env);
    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
    assert_eq!(client.get_compliance_registry(), Some(current));
    assert!(client.get_compliance_proposal().is_some());
}

#[test]
#[should_panic(expected = "not an admin")]
fn test_registry_change_requires_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins) = create_token(&env);

    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&Address::generate(&env), &new_registry.address);
}

#[test]
fn test_registry_approval_rejected_after_expiry() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let current = client.get_compliance_registry().unwrap();
    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    let hash = client.get_compliance_proposal_hash().unwrap();

    env.ledger()
        .set_timestamp(crate::storage_types::PROPOSAL_VALIDITY + 1);

    // A closed window records no consent: the approval is refused, the stored
    // approval set is unchanged and the configured registry is untouched.
    assert!(client
        .try_approve_compliance_registry(&admins[1], &hash)
        .is_err());
    assert_eq!(client.get_compliance_proposal().unwrap().approvals.len(), 1);
    assert_eq!(client.get_compliance_registry(), Some(current));
}

#[test]
fn test_expired_registry_replacement_emits_superseded_event() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);
    let stale_hash = client.get_compliance_proposal_hash().unwrap();

    env.ledger()
        .set_timestamp(crate::storage_types::PROPOSAL_VALIDITY + 1);
    let replacement = register_second_registry(&env);
    client.propose_compliance_registry(&admins[1], &replacement.address);

    // The replaced proposal stays in the audit trail with its proposer and the
    // digest an approver would have reviewed.
    let expected = crate::event::ComplianceProposalSuperseded {
        previous_proposer: admins[0].clone(),
        previous_proposal_hash: stale_hash,
    };
    let events = env.events().all();
    assert!(events
        .events()
        .iter()
        .any(|event| *event == expected.to_xdr(&env, &client.address)));
    assert_eq!(
        client.get_compliance_proposal().unwrap().new_registry,
        replacement.address
    );
}

/// A freshly constructed token is fully configured: the constructor stores the
/// registry, so `transfer` works with no proposal and no timelock. A later
/// registry change still needs the M-of-N flow and the 72 h review window.
#[test]
fn test_constructor_configures_registry_and_later_change_is_timelocked() {
    let env = Env::default();
    env.mock_all_auths();

    let admins = [
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
    ];
    let registry = register_second_registry(&env);
    let client = register_token(
        &env,
        vec![
            &env,
            admins[0].clone(),
            admins[1].clone(),
            admins[2].clone(),
            admins[3].clone(),
            admins[4].clone(),
        ],
        3u32,
        &registry.address,
        &default_signer_key(&env),
        soroban_sdk::Vec::new(&env),
    );

    // No bootstrap proposal: the constructor already wired the registry.
    assert_eq!(
        client.get_compliance_registry(),
        Some(registry.address.clone())
    );
    assert!(client.get_compliance_proposal().is_none());

    let holder = Address::generate(&env);
    let recipient = Address::generate(&env);
    seed_balance(&env, &client.address, &holder, 500);

    client.transfer(&holder, &recipient, &10);
    assert_eq!(client.balance(&recipient), 10);

    // A later registry change is not instant: threshold reached is not applied
    // until the timelock elapses and an administrator executes it.
    let replacement = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &replacement.address);
    approve_registry_signed(&client, &admins[1]);
    approve_registry_signed(&client, &admins[2]);

    let hash = client.get_compliance_proposal_hash().unwrap();
    assert!(client
        .try_execute_compliance_registry(&admins[0], &hash)
        .is_err());
    assert_eq!(
        client.get_compliance_registry(),
        Some(registry.address.clone())
    );

    advance_past_the_timelock(&env);
    client.execute_compliance_registry(&admins[0], &hash);

    assert_eq!(
        client.get_compliance_registry(),
        Some(replacement.address.clone())
    );
    assert!(client.get_compliance_proposal().is_none());
}

#[test]
fn test_registry_change_cancel_only_by_proposer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins) = create_token(&env);

    let new_registry = register_second_registry(&env);
    client.propose_compliance_registry(&admins[0], &new_registry.address);

    assert!(client.try_cancel_compliance_registry(&admins[1]).is_err());
    client.cancel_compliance_registry(&admins[0]);
    assert!(client.get_compliance_proposal().is_none());
    assert_ne!(
        client.get_compliance_registry(),
        Some(new_registry.address.clone())
    );
}

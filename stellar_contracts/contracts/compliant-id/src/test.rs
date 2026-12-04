#![cfg(test)]

use super::*;
use contract::CompliantIdClient;
use soroban_sdk::{
    testutils::{Address as _, Events as _, Ledger as _},
    Address, BytesN, Env, Event, String, Symbol, Vec,
};
use storage_types::{
    AdminAction, ComplianceStatus, CompliantIdError, DataKey, IssuerAction, PauseAction,
    PROPOSAL_VALIDITY,
};

// ============================================================
// Test Helpers
// ============================================================

const THRESHOLD: u32 = 2;
const FUTURE_TIMESTAMP: u64 = 1_000_000_000;
const PAST_TIMESTAMP: u64 = 100;

struct Fixture<'a> {
    client: CompliantIdClient<'a>,
    contract_id: Address,
    admins: Vec<Address>,
}

fn set_timelock(env: &Env, contract_id: &Address, seconds: u64) {
    env.as_contract(contract_id, || {
        env.storage()
            .instance()
            .set(&DataKey::GovernanceTimelock, &seconds);
    });
}

fn setup(env: &Env) -> Fixture<'_> {
    let admins = Vec::from_array(
        env,
        [
            Address::generate(env),
            Address::generate(env),
            Address::generate(env),
        ],
    );
    let contract_id = env.register(CompliantId, (admins.clone(), THRESHOLD));
    let client = CompliantIdClient::new(env, &contract_id);
    set_timelock(env, &contract_id, 0);

    Fixture {
        client,
        contract_id,
        admins,
    }
}

fn setup_with_issuer<'a>(env: &'a Env) -> (CompliantIdClient<'a>, Vec<Address>, Address) {
    let fixture = setup(env);
    let issuer = Address::generate(env);
    fixture.client.propose_issuer_change(
        &fixture.admins.get(0).unwrap(),
        &IssuerAction::Add,
        &issuer,
    );
    let hash = issuer_hash(&fixture.client);
    fixture
        .client
        .approve_issuer_change(&fixture.admins.get(1).unwrap(), &hash);
    fixture
        .client
        .execute_issuer_change(&fixture.admins.get(0).unwrap(), &hash);
    (fixture.client, fixture.admins, issuer)
}

fn default_country(env: &Env) -> Symbol {
    Symbol::new(env, "US")
}

fn admin_hash(client: &CompliantIdClient) -> BytesN<32> {
    client.get_admin_proposal_hash().unwrap()
}

fn rotation_hash(client: &CompliantIdClient) -> BytesN<32> {
    client.get_rotation_proposal_hash().unwrap()
}

fn pause_hash(client: &CompliantIdClient) -> BytesN<32> {
    client.get_pause_proposal_hash().unwrap()
}

fn upgrade_hash(client: &CompliantIdClient) -> BytesN<32> {
    client.get_upgrade_proposal_hash().unwrap()
}

fn issuer_hash(client: &CompliantIdClient) -> BytesN<32> {
    client.get_issuer_proposal_hash().unwrap()
}

// ============================================================
// Constructor Tests
// ============================================================

#[test]
fn test_constructor() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);

    assert_eq!(fixture.client.get_admins().len(), 3);
    assert_eq!(fixture.client.get_threshold(), THRESHOLD);
    // Legacy read ABI: the first administrator.
    assert_eq!(fixture.client.get_admin(), fixture.admins.get(0).unwrap());
    assert!(!fixture.client.is_paused());
}

#[test]
#[should_panic(expected = "administrator set must contain 3 to 5 addresses")]
fn test_constructor_rejects_too_few_admins() {
    let env = Env::default();
    let admins = Vec::from_array(&env, [Address::generate(&env), Address::generate(&env)]);
    env.register(CompliantId, (admins, 1u32));
}

#[test]
#[should_panic(expected = "administrator set must contain 3 to 5 addresses")]
fn test_constructor_rejects_too_many_admins() {
    let env = Env::default();
    let admins = Vec::from_array(
        &env,
        [
            Address::generate(&env),
            Address::generate(&env),
            Address::generate(&env),
            Address::generate(&env),
            Address::generate(&env),
            Address::generate(&env),
        ],
    );
    env.register(CompliantId, (admins, 1u32));
}

#[test]
#[should_panic(expected = "threshold must be between 1 and the administrator count")]
fn test_constructor_rejects_zero_threshold() {
    let env = Env::default();
    let admins = Vec::from_array(
        &env,
        [
            Address::generate(&env),
            Address::generate(&env),
            Address::generate(&env),
        ],
    );
    env.register(CompliantId, (admins, 0u32));
}

#[test]
#[should_panic(expected = "duplicate administrator address")]
fn test_constructor_rejects_duplicate_admins() {
    let env = Env::default();
    let duplicate = Address::generate(&env);
    let admins = Vec::from_array(
        &env,
        [duplicate.clone(), duplicate, Address::generate(&env)],
    );
    env.register(CompliantId, (admins, 1u32));
}

// ============================================================
// Trusted Issuer Management Tests (M-of-N governance)
// ============================================================

#[test]
fn test_issuer_change_adds_after_threshold_and_emits() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let issuer = Address::generate(&env);

    fixture.client.propose_issuer_change(
        &fixture.admins.get(0).unwrap(),
        &IssuerAction::Add,
        &issuer,
    );
    assert_eq!(
        fixture.client.get_issuer_proposal().unwrap().action,
        IssuerAction::Add
    );

    let hash = issuer_hash(&fixture.client);
    let events_before = env.events().all().events().len();
    fixture
        .client
        .approve_issuer_change(&fixture.admins.get(1).unwrap(), &hash);
    fixture
        .client
        .execute_issuer_change(&fixture.admins.get(0).unwrap(), &hash);

    // Read the event buffer before any other view call resets it.
    assert!(env.events().all().events().len() > events_before);
    assert!(fixture.client.is_trusted_issuer(&issuer));
    // The slot is cleared after execution.
    assert!(fixture.client.get_issuer_proposal().is_none());
}

#[test]
fn test_issuer_change_requires_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let issuer = Address::generate(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &issuer);
    let hash = issuer_hash(&fixture.client);

    // One approval (the proposer's) is below the threshold of two.
    let result = fixture.client.try_execute_issuer_change(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::InsufficientApprovals)));
    assert!(!fixture.client.is_trusted_issuer(&issuer));
}

#[test]
fn test_issuer_change_timelocked() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    set_timelock(&env, &fixture.contract_id, 100);
    env.ledger().set_timestamp(1_000);

    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();
    let issuer = Address::generate(&env);

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &issuer);
    let hash = issuer_hash(&fixture.client);
    fixture.client.approve_issuer_change(&approver, &hash);

    let result = fixture.client.try_execute_issuer_change(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::TimelockNotElapsed)));

    env.ledger().set_timestamp(1_100);
    fixture.client.execute_issuer_change(&proposer, &hash);
    assert!(fixture.client.is_trusted_issuer(&issuer));
}

#[test]
fn test_issuer_change_expires() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);

    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();
    let issuer = Address::generate(&env);

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &issuer);
    let hash = issuer_hash(&fixture.client);
    fixture.client.approve_issuer_change(&approver, &hash);

    env.ledger().set_timestamp(PROPOSAL_VALIDITY + 1);
    let result = fixture.client.try_execute_issuer_change(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalExpired)));
    assert!(!fixture.client.is_trusted_issuer(&issuer));
}

#[test]
fn test_issuer_change_stale_committee_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();

    let issuer = Address::generate(&env);
    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &issuer);
    let issuer_change_hash = issuer_hash(&fixture.client);

    // A rotation executes with timelock 0 and bumps the governance epoch.
    let replacement = Address::generate(&env);
    fixture
        .client
        .propose_rotation(&proposer, &fixture.admins.get(2).unwrap(), &replacement);
    let rotation_hash = rotation_hash(&fixture.client);
    fixture
        .client
        .approve_rotation_proposal(&approver, &rotation_hash);
    fixture
        .client
        .execute_rotation_proposal(&proposer, &rotation_hash);

    let result = fixture
        .client
        .try_approve_issuer_change(&approver, &issuer_change_hash);
    assert_eq!(result, Err(Ok(CompliantIdError::GovernanceChanged)));
    assert!(!fixture.client.is_trusted_issuer(&issuer));
}

#[test]
fn test_issuer_change_hash_mismatch_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));
    let wrong_hash = BytesN::from_array(&env, &[7u8; 32]);

    let result = fixture
        .client
        .try_approve_issuer_change(&fixture.admins.get(1).unwrap(), &wrong_hash);
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalHashMismatch)));
}

#[test]
fn test_issuer_change_duplicate_approval_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));
    let hash = issuer_hash(&fixture.client);

    let result = fixture.client.try_approve_issuer_change(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::AlreadyApproved)));
}

#[test]
fn test_issuer_change_proposal_slot_is_single() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));
    let result = fixture.client.try_propose_issuer_change(
        &proposer,
        &IssuerAction::Add,
        &Address::generate(&env),
    );
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalActive)));
}

#[test]
fn test_propose_issuer_change_not_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let not_admin = Address::generate(&env);
    let issuer = Address::generate(&env);

    let result = fixture
        .client
        .try_propose_issuer_change(&not_admin, &IssuerAction::Add, &issuer);
    assert_eq!(result, Err(Ok(CompliantIdError::NotAdmin)));
}

#[test]
fn test_propose_add_existing_issuer_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);

    let result =
        client.try_propose_issuer_change(&admins.get(0).unwrap(), &IssuerAction::Add, &issuer);
    assert_eq!(result, Err(Ok(CompliantIdError::AlreadyTrustedIssuer)));
}

#[test]
fn test_propose_remove_missing_issuer_refused() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let issuer = Address::generate(&env);

    let result = fixture.client.try_propose_issuer_change(
        &fixture.admins.get(0).unwrap(),
        &IssuerAction::Remove,
        &issuer,
    );
    assert_eq!(result, Err(Ok(CompliantIdError::IssuerNotFound)));
}

#[test]
fn test_issuer_change_revalidated_at_execution() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();
    let issuer = Address::generate(&env);

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &issuer);
    let hash = issuer_hash(&fixture.client);
    fixture.client.approve_issuer_change(&approver, &hash);

    // The issuer is trusted by the time the proposal executes (as if another
    // path had added it): the stale add must be refused, not applied twice.
    env.as_contract(&fixture.contract_id, || {
        let mut issuers: Vec<Address> = env
            .storage()
            .instance()
            .get(&DataKey::TrustedIssuers)
            .unwrap_or(Vec::new(&env));
        issuers.push_back(issuer.clone());
        env.storage()
            .instance()
            .set(&DataKey::TrustedIssuers, &issuers);
    });

    let result = fixture.client.try_execute_issuer_change(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::AlreadyTrustedIssuer)));
}

#[test]
fn test_remove_issuer_change_revalidated_at_execution() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);

    client.propose_issuer_change(&admins.get(0).unwrap(), &IssuerAction::Remove, &issuer);
    let hash = issuer_hash(&client);
    client.approve_issuer_change(&admins.get(1).unwrap(), &hash);

    // The issuer is already gone at execution time.
    env.as_contract(&client.address, || {
        let issuers: Vec<Address> = Vec::new(&env);
        env.storage()
            .instance()
            .set(&DataKey::TrustedIssuers, &issuers);
    });

    let result = client.try_execute_issuer_change(&admins.get(0).unwrap(), &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::IssuerNotFound)));
}

#[test]
fn test_cancel_issuer_change_only_by_proposer() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));

    // A different administrator may not withdraw a live proposal.
    let result = fixture
        .client
        .try_cancel_issuer_change(&fixture.admins.get(1).unwrap());
    assert_eq!(result, Err(Ok(CompliantIdError::NotProposer)));

    fixture.client.cancel_issuer_change(&proposer);
    assert!(fixture.client.get_issuer_proposal().is_none());
}

#[test]
fn test_cancel_expired_issuer_change_by_any_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));

    // Once the window closes the proposal no longer authorizes anything, so any
    // administrator can clear the slot instead of waiting for the proposer.
    env.ledger().set_timestamp(PROPOSAL_VALIDITY + 1);
    fixture
        .client
        .cancel_issuer_change(&fixture.admins.get(1).unwrap());
    assert!(fixture.client.get_issuer_proposal().is_none());
}

#[test]
fn test_expired_issuer_proposal_can_be_replaced_and_executed() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();
    let successor = fixture.admins.get(1).unwrap();
    let approver = fixture.admins.get(2).unwrap();
    let stale_issuer = Address::generate(&env);
    let new_issuer = Address::generate(&env);

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &stale_issuer);
    let stale_hash = issuer_hash(&fixture.client);

    env.ledger().set_timestamp(PROPOSAL_VALIDITY + 1);

    // Regression: an expired proposal must not own the slot forever. With the
    // old code this call failed with `ProposalActive`, freezing issuer
    // governance until the original proposer cancelled.
    fixture
        .client
        .propose_issuer_change(&successor, &IssuerAction::Add, &new_issuer);
    let new_hash = issuer_hash(&fixture.client);
    assert_ne!(stale_hash, new_hash);

    // The superseded proposal's digest no longer matches the stored one.
    let result = fixture
        .client
        .try_approve_issuer_change(&approver, &stale_hash);
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalHashMismatch)));

    fixture.client.approve_issuer_change(&approver, &new_hash);
    fixture.client.execute_issuer_change(&successor, &new_hash);

    assert!(fixture.client.is_trusted_issuer(&new_issuer));
    assert!(!fixture.client.is_trusted_issuer(&stale_issuer));
}

#[test]
fn test_issuer_approval_rejected_after_expiry() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));
    let hash = issuer_hash(&fixture.client);

    env.ledger().set_timestamp(PROPOSAL_VALIDITY + 1);

    // No approval is recorded for a proposal whose window already closed.
    let result = fixture
        .client
        .try_approve_issuer_change(&fixture.admins.get(1).unwrap(), &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalExpired)));
    assert_eq!(
        fixture
            .client
            .get_issuer_proposal()
            .unwrap()
            .approvals
            .len(),
        1
    );
}

#[test]
fn test_issuer_proposal_created_emits_window_and_snapshot() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    set_timelock(&env, &fixture.contract_id, 100);
    env.ledger().set_timestamp(1_000);

    let proposer = fixture.admins.get(0).unwrap();
    let issuer = Address::generate(&env);

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &issuer);

    let expected = crate::event::IssuerProposalCreated {
        proposer: proposer.clone(),
        issuer: issuer.clone(),
        action: String::from_str(&env, "add"),
        execute_after: 1_100,
        expires_at: 1_000 + PROPOSAL_VALIDITY,
        threshold_snapshot: THRESHOLD,
        committee_epoch: 1,
    };
    let events = env.events().all();
    assert_eq!(
        events.events().last().unwrap(),
        &expected.to_xdr(&env, &fixture.contract_id)
    );
}

#[test]
fn test_expired_issuer_proposal_replacement_emits_superseded_event() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_issuer_change(&proposer, &IssuerAction::Add, &Address::generate(&env));
    let stale_hash = issuer_hash(&fixture.client);

    env.ledger().set_timestamp(PROPOSAL_VALIDITY + 1);
    fixture.client.propose_issuer_change(
        &fixture.admins.get(1).unwrap(),
        &IssuerAction::Add,
        &Address::generate(&env),
    );

    // Audit trail: the superseded proposal is announced before it is dropped.
    let expected = crate::event::IssuerProposalSuperseded {
        previous_proposer: proposer,
        previous_proposal_hash: stale_hash,
    };
    let events = env.events().all();
    assert!(events
        .events()
        .iter()
        .any(|event| *event == expected.to_xdr(&env, &fixture.contract_id)));
}

#[test]
fn test_remove_issuer_through_governance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);

    assert!(client.is_trusted_issuer(&issuer));
    client.propose_issuer_change(&admins.get(0).unwrap(), &IssuerAction::Remove, &issuer);
    let hash = issuer_hash(&client);
    client.approve_issuer_change(&admins.get(1).unwrap(), &hash);
    client.execute_issuer_change(&admins.get(0).unwrap(), &hash);

    assert!(!client.is_trusted_issuer(&issuer));
}

#[test]
fn test_is_trusted_issuer_false() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let random = Address::generate(&env);

    assert!(!fixture.client.is_trusted_issuer(&random));
}

// ============================================================
// Compliance Record Tests
// ============================================================

#[test]
fn test_set_compliance() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    let record = client.get_compliance(&user);
    assert_eq!(record.status, ComplianceStatus::Verified);
    assert_eq!(record.level, 2);
    assert_eq!(record.expires_at, FUTURE_TIMESTAMP);
    assert_eq!(record.country_code, default_country(&env));
    assert_eq!(record.issuer, issuer);
    assert_eq!(record.epoch, 0);
}

#[test]
fn test_set_compliance_not_trusted_issuer() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let not_issuer = Address::generate(&env);
    let user = Address::generate(&env);

    let result = fixture.client.try_set_compliance(
        &not_issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert_eq!(result, Err(Ok(CompliantIdError::NotTrustedIssuer)));
}

#[test]
fn test_set_compliance_invalid_level() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    let result = client.try_set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &0u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert_eq!(result, Err(Ok(CompliantIdError::InvalidLevel)));
}

#[test]
fn test_set_compliance_invalid_expiration() {
    let env = Env::default();
    env.mock_all_auths();
    env.ledger().set_timestamp(1000);
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    let result = client.try_set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &PAST_TIMESTAMP,
        &default_country(&env),
    );
    assert_eq!(result, Err(Ok(CompliantIdError::InvalidExpiration)));
}

#[test]
fn test_set_compliance_update_existing() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &3u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    let record = client.get_compliance(&user);
    assert_eq!(record.level, 3);
    // Updating a live certificate does not advance the epoch.
    assert_eq!(record.epoch, 0);
}

// ============================================================
// Suspend / Revoke Tests
// ============================================================

#[test]
fn test_suspend_user() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    client.suspend_user(&issuer, &user);

    let record = client.get_compliance(&user);
    assert_eq!(record.status, ComplianceStatus::Suspended);
    assert_eq!(record.level, 2);
    assert_eq!(record.expires_at, FUTURE_TIMESTAMP);
    assert_eq!(record.country_code, default_country(&env));
}

#[test]
fn test_suspend_user_not_found() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    let result = client.try_suspend_user(&issuer, &user);
    assert_eq!(result, Err(Ok(CompliantIdError::UserNotFound)));
}

#[test]
fn test_suspend_user_not_trusted_issuer() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);
    let not_issuer = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    let result = client.try_suspend_user(&not_issuer, &user);
    assert_eq!(result, Err(Ok(CompliantIdError::NotTrustedIssuer)));
}

#[test]
fn test_revoke_user() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    client.revoke_user(&issuer, &user);

    let record = client.get_compliance(&user);
    assert_eq!(record.status, ComplianceStatus::Revoked);
    assert_eq!(record.level, 2);
    // Revocation advanced the epoch.
    assert_eq!(record.epoch, 1);
    assert_eq!(client.get_subject_epoch(&user), 1);
}

#[test]
fn test_revoke_user_not_found() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    let result = client.try_revoke_user(&issuer, &user);
    assert_eq!(result, Err(Ok(CompliantIdError::UserNotFound)));
}

// ============================================================
// is_compliant Tests
// ============================================================

#[test]
fn test_is_compliant_verified() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    assert!(client.is_compliant(&user, &1u32));
    assert!(client.is_compliant(&user, &2u32));
    assert!(!client.is_compliant(&user, &3u32));
}

#[test]
fn test_is_compliant_not_verified() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Suspended,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    assert!(!client.is_compliant(&user, &1u32));
}

#[test]
fn test_is_compliant_no_record() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let user = Address::generate(&env);

    assert!(!fixture.client.is_compliant(&user, &1u32));
}

#[test]
fn test_is_compliant_expired() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &500u64,
        &default_country(&env),
    );
    env.ledger().set_timestamp(1000);

    assert!(!client.is_compliant(&user, &1u32));
}

// ============================================================
// get_compliance Tests
// ============================================================

#[test]
fn test_get_compliance_not_found() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let user = Address::generate(&env);

    let result = fixture.client.try_get_compliance(&user);
    assert_eq!(result, Err(Ok(CompliantIdError::UserNotFound)));
}

// ============================================================
// Country Restriction Tests
// ============================================================

#[test]
fn test_add_restricted_country() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let country = Symbol::new(&env, "KP");

    fixture
        .client
        .add_restricted_country(&fixture.admins.get(0).unwrap(), &country);
    assert!(fixture.client.is_country_restricted(&country));
}

#[test]
fn test_add_restricted_country_duplicate() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let admin = fixture.admins.get(0).unwrap();
    let country = Symbol::new(&env, "KP");

    fixture.client.add_restricted_country(&admin, &country);
    let result = fixture.client.try_add_restricted_country(&admin, &country);
    assert_eq!(result, Err(Ok(CompliantIdError::CountryAlreadyRestricted)));
}

#[test]
fn test_add_restricted_country_not_admin() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let not_admin = Address::generate(&env);
    let country = Symbol::new(&env, "KP");

    let result = fixture
        .client
        .try_add_restricted_country(&not_admin, &country);
    assert_eq!(result, Err(Ok(CompliantIdError::NotAdmin)));
}

#[test]
fn test_remove_restricted_country() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let admin = fixture.admins.get(0).unwrap();
    let country = Symbol::new(&env, "KP");

    fixture.client.add_restricted_country(&admin, &country);
    assert!(fixture.client.is_country_restricted(&country));

    fixture.client.remove_restricted_country(&admin, &country);
    assert!(!fixture.client.is_country_restricted(&country));
}

#[test]
fn test_remove_restricted_country_not_found() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let country = Symbol::new(&env, "KP");

    let result = fixture
        .client
        .try_remove_restricted_country(&fixture.admins.get(0).unwrap(), &country);
    assert_eq!(result, Err(Ok(CompliantIdError::CountryNotRestricted)));
}

#[test]
fn test_is_country_restricted_false() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let country = Symbol::new(&env, "US");

    assert!(!fixture.client.is_country_restricted(&country));
}

// ============================================================
// check_compliance_with_country Tests
// ============================================================

#[test]
fn test_check_compliance_with_country_pass() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    assert!(client.check_compliance_with_country(&user, &1u32));
}

#[test]
fn test_check_compliance_with_country_restricted() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);
    let country = Symbol::new(&env, "KP");

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &country,
    );
    client.add_restricted_country(&admins.get(0).unwrap(), &country);

    assert!(!client.check_compliance_with_country(&user, &1u32));
}

#[test]
fn test_check_compliance_with_country_not_compliant() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Suspended,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    assert!(!client.check_compliance_with_country(&user, &1u32));
}

#[test]
fn test_check_compliance_with_country_no_record() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let user = Address::generate(&env);

    assert!(!fixture.client.check_compliance_with_country(&user, &1u32));
}

#[test]
fn test_check_compliance_with_country_expired() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &500u64,
        &default_country(&env),
    );
    env.ledger().set_timestamp(1000);

    assert!(!client.check_compliance_with_country(&user, &1u32));
}

// ============================================================
// Multiple Issuers Test
// ============================================================

#[test]
fn test_multiple_issuers() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let admin = fixture.admins.get(0).unwrap();
    let issuer_a = Address::generate(&env);
    let issuer_b = Address::generate(&env);

    for issuer in [issuer_a.clone(), issuer_b.clone()] {
        fixture
            .client
            .propose_issuer_change(&admin, &IssuerAction::Add, &issuer);
        let hash = issuer_hash(&fixture.client);
        fixture
            .client
            .approve_issuer_change(&fixture.admins.get(1).unwrap(), &hash);
        fixture.client.execute_issuer_change(&admin, &hash);
    }

    assert!(fixture.client.is_trusted_issuer(&issuer_a));
    assert!(fixture.client.is_trusted_issuer(&issuer_b));

    let user = Address::generate(&env);

    fixture.client.set_compliance(
        &issuer_a,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    let record = fixture.client.get_compliance(&user);
    assert_eq!(record.issuer, issuer_a);

    fixture.client.set_compliance(
        &issuer_b,
        &user,
        &ComplianceStatus::Verified,
        &3u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    let record = fixture.client.get_compliance(&user);
    assert_eq!(record.issuer, issuer_b);
    assert_eq!(record.level, 3);
}

// ============================================================
// Full Lifecycle Test
// ============================================================

#[test]
fn test_full_lifecycle() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    assert!(!client.is_compliant(&user, &1u32));

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert!(client.is_compliant(&user, &1u32));
    assert!(client.is_compliant(&user, &2u32));
    assert!(client.check_compliance_with_country(&user, &1u32));

    client.add_restricted_country(&admins.get(0).unwrap(), &default_country(&env));
    assert!(client.is_compliant(&user, &1u32));
    assert!(!client.check_compliance_with_country(&user, &1u32));

    client.remove_restricted_country(&admins.get(0).unwrap(), &default_country(&env));
    assert!(client.check_compliance_with_country(&user, &1u32));

    client.suspend_user(&issuer, &user);
    assert!(!client.is_compliant(&user, &1u32));

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert!(client.is_compliant(&user, &1u32));

    client.revoke_user(&issuer, &user);
    assert!(!client.is_compliant(&user, &1u32));
    let record = client.get_compliance(&user);
    assert_eq!(record.status, ComplianceStatus::Revoked);
}

// ============================================================
// Governance — Single-admin rejection
// ============================================================

#[test]
fn test_single_admin_cannot_change_registry() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();
    let new_admin = Address::generate(&env);

    fixture.client.propose_add_admin(&proposer, &new_admin);
    let hash = admin_hash(&fixture.client);

    // One approval is below the threshold of two.
    let result = fixture.client.try_execute_admin_proposal(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::InsufficientApprovals)));

    assert_eq!(fixture.client.get_admins().len(), 3);
    assert!(!fixture.client.get_admins().contains(&new_admin));
}

#[test]
fn test_admin_change_timelocked_and_emitted() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    set_timelock(&env, &fixture.contract_id, 100);
    env.ledger().set_timestamp(1_000);

    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();
    let new_admin = Address::generate(&env);

    fixture.client.propose_add_admin(&proposer, &new_admin);
    let hash = admin_hash(&fixture.client);
    fixture.client.approve_admin_proposal(&approver, &hash);

    // Threshold is met, but the timelock has not elapsed.
    let result = fixture.client.try_execute_admin_proposal(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::TimelockNotElapsed)));

    env.ledger().set_timestamp(1_100);
    let events_before = env.events().all().events().len();
    fixture.client.execute_admin_proposal(&proposer, &hash);

    assert!(env.events().all().events().len() > events_before);
    let admins = fixture.client.get_admins();
    assert_eq!(admins.len(), 4);
    assert!(admins.contains(&new_admin));
    // Execution advanced the committee epoch.
    assert_eq!(fixture.client.get_governance_epoch(), 2);
}

#[test]
fn test_remove_admin_respects_minimum_set() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();

    // Removing from a set of three would leave two, below the minimum.
    let result = fixture
        .client
        .try_propose_remove_admin(&proposer, &fixture.admins.get(2).unwrap());
    assert_eq!(result, Err(Ok(CompliantIdError::InvalidAdminSet)));

    // Add a fourth administrator, then removal leaves three and is allowed.
    let fourth = Address::generate(&env);
    fixture.client.propose_add_admin(&proposer, &fourth);
    let add_hash = admin_hash(&fixture.client);
    fixture.client.approve_admin_proposal(&approver, &add_hash);
    fixture.client.execute_admin_proposal(&proposer, &add_hash);
    assert_eq!(fixture.client.get_admins().len(), 4);

    let target = fixture.admins.get(2).unwrap();
    fixture.client.propose_remove_admin(&proposer, &target);
    let hash = admin_hash(&fixture.client);
    fixture.client.approve_admin_proposal(&approver, &hash);
    fixture.client.execute_admin_proposal(&proposer, &hash);

    let admins = fixture.client.get_admins();
    assert_eq!(admins.len(), 3);
    assert!(!admins.contains(&target));
    assert!(admins.contains(&fourth));

    // A further removal would leave two and must be refused at proposal time.
    let result = fixture
        .client
        .try_propose_remove_admin(&proposer, &fixture.admins.get(1).unwrap());
    assert_eq!(result, Err(Ok(CompliantIdError::InvalidAdminSet)));
}

// ============================================================
// Governance — Recovery of a lost administrator (rotation)
// ============================================================

#[test]
fn test_lost_administrator_recovery() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    set_timelock(&env, &fixture.contract_id, 100);
    env.ledger().set_timestamp(1_000);

    let survivor_a = fixture.admins.get(0).unwrap();
    let survivor_b = fixture.admins.get(1).unwrap();
    let lost = fixture.admins.get(2).unwrap();
    let replacement = Address::generate(&env);

    fixture
        .client
        .propose_rotation(&survivor_a, &lost, &replacement);
    let hash = rotation_hash(&fixture.client);
    fixture.client.approve_rotation_proposal(&survivor_b, &hash);

    let result = fixture
        .client
        .try_execute_rotation_proposal(&survivor_a, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::TimelockNotElapsed)));

    env.ledger().set_timestamp(1_100);
    fixture.client.execute_rotation_proposal(&survivor_a, &hash);

    let admins = fixture.client.get_admins();
    assert!(admins.contains(&replacement));
    assert!(!admins.contains(&lost));
    assert_eq!(admins.len(), 3);

    // The replacement is a fully functional administrator: it can open an
    // issuer change, which then runs through the same M-of-N machine.
    let issuer = Address::generate(&env);
    fixture
        .client
        .propose_issuer_change(&replacement, &IssuerAction::Add, &issuer);
    let hash = issuer_hash(&fixture.client);
    fixture.client.approve_issuer_change(&survivor_a, &hash);
    // This fixture uses a 100 s timelock; the proposal opened at t=1100.
    env.ledger().set_timestamp(1_200);
    fixture.client.execute_issuer_change(&replacement, &hash);
    assert!(fixture.client.is_trusted_issuer(&issuer));
}

// ============================================================
// Governance — Committee changes invalidate open proposals
// ============================================================

#[test]
fn test_committee_change_invalidates_open_proposals() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();

    let add_target = Address::generate(&env);
    fixture.client.propose_add_admin(&proposer, &add_target);
    let add_hash = admin_hash(&fixture.client);

    // A rotation executes with timelock 0 and bumps the governance epoch.
    let rotate_target = Address::generate(&env);
    fixture
        .client
        .propose_rotation(&proposer, &fixture.admins.get(2).unwrap(), &rotate_target);
    let rotate_hash = rotation_hash(&fixture.client);
    fixture
        .client
        .approve_rotation_proposal(&approver, &rotate_hash);
    fixture
        .client
        .execute_rotation_proposal(&proposer, &rotate_hash);

    // The earlier admin proposal now belongs to a dead committee.
    let result = fixture
        .client
        .try_approve_admin_proposal(&approver, &add_hash);
    assert_eq!(result, Err(Ok(CompliantIdError::GovernanceChanged)));
}

// ============================================================
// Governance — Hash binding and duplicate approvals
// ============================================================

#[test]
fn test_proposal_hash_mismatch_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_add_admin(&proposer, &Address::generate(&env));
    let wrong_hash = BytesN::from_array(&env, &[7u8; 32]);

    let result = fixture
        .client
        .try_approve_admin_proposal(&fixture.admins.get(1).unwrap(), &wrong_hash);
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalHashMismatch)));
}

#[test]
fn test_duplicate_approval_rejected() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let proposer = fixture.admins.get(0).unwrap();

    fixture
        .client
        .propose_add_admin(&proposer, &Address::generate(&env));
    let hash = admin_hash(&fixture.client);

    let result = fixture.client.try_approve_admin_proposal(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::AlreadyApproved)));
}

// ============================================================
// Governance — Pause
// ============================================================

#[test]
fn test_pause_and_unpause_require_threshold() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert!(client.is_compliant(&user, &1u32));

    client.propose_pause(&admins.get(0).unwrap());
    let hash = pause_hash(&client);
    // One approval is not enough.
    let result = client.try_execute_pause_proposal(&admins.get(0).unwrap(), &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::InsufficientApprovals)));

    client.approve_pause_proposal(&admins.get(1).unwrap(), &hash);
    client.execute_pause_proposal(&admins.get(0).unwrap(), &hash);

    assert!(client.is_paused());
    // Fail closed: compliance reads deny while paused.
    assert!(!client.is_compliant(&user, &1u32));
    assert!(!client.check_compliance_with_country(&user, &1u32));
    // Issuance is blocked while paused.
    let result = client.try_set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert_eq!(result, Err(Ok(CompliantIdError::Paused)));

    // Unpause through the same M-of-N machine.
    client.propose_unpause(&admins.get(0).unwrap());
    let hash = pause_hash(&client);
    client.approve_pause_proposal(&admins.get(1).unwrap(), &hash);
    client.execute_pause_proposal(&admins.get(0).unwrap(), &hash);

    assert!(!client.is_paused());
    assert!(client.is_compliant(&user, &1u32));
}

#[test]
fn test_unpause_requires_paused_state() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);

    let result = fixture
        .client
        .try_propose_unpause(&fixture.admins.get(0).unwrap());
    assert_eq!(result, Err(Ok(CompliantIdError::NotPaused)));
}

// ============================================================
// Governance — Upgrade
// ============================================================

#[test]
fn test_upgrade_is_timelocked_and_hash_bound() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    set_timelock(&env, &fixture.contract_id, 100);
    env.ledger().set_timestamp(1_000);

    let proposer = fixture.admins.get(0).unwrap();
    let approver = fixture.admins.get(1).unwrap();
    let wasm_hash = BytesN::from_array(&env, &[3u8; 32]);

    fixture.client.propose_upgrade(&proposer, &wasm_hash);
    let hash = upgrade_hash(&fixture.client);

    let wrong_hash = BytesN::from_array(&env, &[9u8; 32]);
    let result = fixture.client.try_approve_upgrade(&approver, &wrong_hash);
    assert_eq!(result, Err(Ok(CompliantIdError::ProposalHashMismatch)));

    fixture.client.approve_upgrade(&approver, &hash);
    let result = fixture.client.try_execute_upgrade(&proposer, &hash);
    assert_eq!(result, Err(Ok(CompliantIdError::TimelockNotElapsed)));
}

// ============================================================
// Certificates — Removed issuer is ignored (14.2)
// ============================================================

#[test]
fn test_removed_issuer_certificate_ignored() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert!(client.is_compliant(&user, &1u32));
    assert!(client.check_compliance_with_country(&user, &1u32));

    // The certificate is still stored, but reads fail closed once the issuer
    // loses authority. Removal is a governed change: propose, approve, execute.
    client.propose_issuer_change(&admins.get(0).unwrap(), &IssuerAction::Remove, &issuer);
    let hash = issuer_hash(&client);
    client.approve_issuer_change(&admins.get(1).unwrap(), &hash);
    client.execute_issuer_change(&admins.get(0).unwrap(), &hash);

    let record = client.get_compliance(&user);
    assert_eq!(record.status, ComplianceStatus::Verified);
    assert_eq!(record.issuer, issuer);

    assert!(!client.is_compliant(&user, &1u32));
    assert!(!client.check_compliance_with_country(&user, &1u32));
}

// ============================================================
// Certificates — Epoch advance invalidates earlier certificates (14.3)
// ============================================================

#[test]
fn test_epoch_advance_invalidates_certificates() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);
    let user = Address::generate(&env);

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    let old_certificate = client.get_compliance(&user);
    assert_eq!(old_certificate.epoch, 0);

    // Revoke, then re-admit. Each step advances the subject epoch.
    client.revoke_user(&issuer, &user);
    assert_eq!(client.get_subject_epoch(&user), 1);
    assert!(!client.is_compliant(&user, &1u32));

    client.set_compliance(
        &issuer,
        &user,
        &ComplianceStatus::Verified,
        &2u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );
    assert_eq!(client.get_subject_epoch(&user), 2);
    assert!(client.is_compliant(&user, &1u32));

    // Reinstate the physical record from epoch 0: the read must reject it
    // because the subject epoch has advanced, without scanning anything.
    env.as_contract(&client.address, || {
        env.storage()
            .persistent()
            .set(&DataKey::Compliance(user.clone()), &old_certificate);
    });

    assert!(!client.is_compliant(&user, &1u32));
    assert!(!client.check_compliance_with_country(&user, &1u32));
}

#[test]
fn test_epoch_advance_o1_with_many_records() {
    let env = Env::default();
    env.mock_all_auths();
    let (client, _admins, issuer) = setup_with_issuer(&env);

    // Seed many live certificates. Invalidation must not depend on their count.
    let record_count: u32 = 100;
    let mut users = Vec::new(&env);
    for _ in 0..record_count {
        let user = Address::generate(&env);
        client.set_compliance(
            &issuer,
            &user,
            &ComplianceStatus::Verified,
            &1u32,
            &FUTURE_TIMESTAMP,
            &default_country(&env),
        );
        users.push_back(user);
    }

    let subject = users.get(0).unwrap();
    let untouched = users.get(1).unwrap();
    let old_certificate = client.get_compliance(&subject);

    client.revoke_user(&issuer, &subject);
    client.set_compliance(
        &issuer,
        &subject,
        &ComplianceStatus::Verified,
        &1u32,
        &FUTURE_TIMESTAMP,
        &default_country(&env),
    );

    // Only the subject's epoch key moved.
    assert_eq!(client.get_subject_epoch(&subject), 2);
    assert_eq!(client.get_subject_epoch(&untouched), 0);
    assert!(client.is_compliant(&untouched, &1u32));

    // A stale certificate for the revoked subject fails closed.
    env.as_contract(&client.address, || {
        env.storage()
            .persistent()
            .set(&DataKey::Compliance(subject.clone()), &old_certificate);
    });
    assert!(!client.is_compliant(&subject, &1u32));
    assert!(client.is_compliant(&untouched, &1u32));
}

// ============================================================
// View Function Tests
// ============================================================

#[test]
fn test_get_trusted_issuers_empty() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);

    let issuers = fixture.client.get_trusted_issuers();
    assert_eq!(issuers.len(), 0);
}

#[test]
fn test_get_trusted_issuers() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let admin = fixture.admins.get(0).unwrap();
    let issuer_a = Address::generate(&env);
    let issuer_b = Address::generate(&env);

    for issuer in [issuer_a.clone(), issuer_b.clone()] {
        fixture
            .client
            .propose_issuer_change(&admin, &IssuerAction::Add, &issuer);
        let hash = issuer_hash(&fixture.client);
        fixture
            .client
            .approve_issuer_change(&fixture.admins.get(1).unwrap(), &hash);
        fixture.client.execute_issuer_change(&admin, &hash);
    }

    let issuers = fixture.client.get_trusted_issuers();
    assert_eq!(issuers.len(), 2);
    assert_eq!(issuers.get(0).unwrap(), issuer_a);
    assert_eq!(issuers.get(1).unwrap(), issuer_b);
}

#[test]
fn test_get_restricted_countries_empty() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);

    let countries = fixture.client.get_restricted_countries();
    assert_eq!(countries.len(), 0);
}

#[test]
fn test_get_restricted_countries() {
    let env = Env::default();
    env.mock_all_auths();
    let fixture = setup(&env);
    let admin = fixture.admins.get(0).unwrap();
    let kp = Symbol::new(&env, "KP");
    let ir = Symbol::new(&env, "IR");

    fixture.client.add_restricted_country(&admin, &kp);
    fixture.client.add_restricted_country(&admin, &ir);

    let countries = fixture.client.get_restricted_countries();
    assert_eq!(countries.len(), 2);
    assert_eq!(countries.get(0).unwrap(), kp);
    assert_eq!(countries.get(1).unwrap(), ir);
}

// ============================================================
// Governance digest parity with the admin console
// ============================================================

// Golden vectors shared with
// `superWebAdminStellar/tests/compliantIdGovernance.test.ts`. They pin the
// `CID-GOV` kind 5 preimage:
//
//     sha256("CID-GOV" | layout_version:u8 | kind:u8 |
//            action:u32 (SCVal) | issuer:Address (SCVal))
//
// The admin console rebuilds that digest off-chain before an approval or an
// execution is signed. If the contract layout changes, these four hashes stop
// matching and this test fails, which is the point: a console built for the
// old layout would otherwise fail closed only at signing time.
const ISSUER_ADD_A: [u8; 32] = [
    0xa8, 0xc2, 0xa0, 0xf7, 0x66, 0x08, 0x36, 0x65, 0x7d, 0x3d, 0x1c, 0x28, 0x46, 0xa9, 0x07, 0xc7,
    0x32, 0xd7, 0x43, 0x32, 0x48, 0xc1, 0x92, 0x55, 0xf7, 0xbe, 0x21, 0x31, 0xee, 0x35, 0x2a, 0xfb,
];
const ISSUER_ADD_B: [u8; 32] = [
    0x58, 0xba, 0xdf, 0x60, 0x17, 0xcc, 0x49, 0x47, 0xfd, 0x78, 0x16, 0xd8, 0x45, 0xdb, 0xab, 0x97,
    0x8a, 0x9b, 0x2d, 0x48, 0xf2, 0x0c, 0xc1, 0x5f, 0x35, 0x59, 0x53, 0x6f, 0x4d, 0x18, 0x7d, 0xf0,
];
const ISSUER_REMOVE_A: [u8; 32] = [
    0x6f, 0x14, 0x31, 0x31, 0xeb, 0xed, 0x89, 0x2d, 0xb3, 0x0b, 0xd3, 0x4a, 0x23, 0x16, 0xb0, 0x5a,
    0x95, 0xb5, 0x3e, 0x13, 0x18, 0x1e, 0xef, 0x6e, 0x63, 0xd3, 0xfa, 0x8e, 0x23, 0x50, 0x75, 0x79,
];
const ISSUER_REMOVE_B: [u8; 32] = [
    0xbc, 0xe1, 0x8f, 0x05, 0x7d, 0x67, 0x01, 0x6f, 0x0b, 0x17, 0xfd, 0xf2, 0x73, 0x3f, 0xab, 0xb5,
    0x80, 0x3e, 0x06, 0x21, 0x54, 0xb6, 0xd5, 0xb4, 0x13, 0x19, 0x63, 0x6b, 0x95, 0x29, 0xeb, 0xfe,
];

fn account(env: &Env, strkey: &str) -> Address {
    Address::from_string(&String::from_str(env, strkey))
}

#[test]
fn test_issuer_digest_matches_the_console_golden_vectors() {
    // Pin the framing bytes the console also asserts. A version or kind change
    // is a digest change even when the body layout is untouched.
    assert_eq!(governance::LAYOUT_VERSION, 1);
    assert_eq!(governance::KIND_ISSUER, 5);

    let env = Env::default();
    // ACCOUNT_A decodes to 32 zero bytes; ACCOUNT_B is the account used by the
    // LunarXY kind-10 golden vector.
    let account_a = account(
        &env,
        "GAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAWHF",
    );
    let account_b = account(
        &env,
        "GCEZWKCA5VLDNRLN3RPRJMRZOX3Z6G5CHCGSNFHEYVXM3XOJMDS674JZ",
    );

    let vectors = [
        (IssuerAction::Add, account_a.clone(), ISSUER_ADD_A),
        (IssuerAction::Add, account_b.clone(), ISSUER_ADD_B),
        (IssuerAction::Remove, account_a.clone(), ISSUER_REMOVE_A),
        (IssuerAction::Remove, account_b.clone(), ISSUER_REMOVE_B),
    ];

    for (action, issuer, expected) in vectors {
        let digest = governance::issuer_hash(&env, &action, &issuer);
        assert_eq!(digest, BytesN::from_array(&env, &expected));
    }

    // The action and the issuer are both bound: add and remove of the same
    // address, and two different addresses under the same action, must differ.
    assert_ne!(
        governance::issuer_hash(&env, &IssuerAction::Add, &account_a),
        governance::issuer_hash(&env, &IssuerAction::Remove, &account_a),
    );
    assert_ne!(
        governance::issuer_hash(&env, &IssuerAction::Add, &account_a),
        governance::issuer_hash(&env, &IssuerAction::Add, &account_b),
    );
}

// Keep a reference to the enums used by the digest documentation so the
// compiler checks their variants exist in this build.
#[allow(dead_code)]
fn _digest_tags(_admin: AdminAction, _pause: PauseAction) {}

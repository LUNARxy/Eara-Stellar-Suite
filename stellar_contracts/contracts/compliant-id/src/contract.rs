use soroban_sdk::{contract, contractimpl, Address, BytesN, Env, Symbol, Vec};

use crate::admin;
use crate::event;
use crate::governance;
use crate::storage_types::{
    AdminProposal, ComplianceStatus, CompliantIdError, DataKey, PauseProposal, RotationProposal,
    UpgradeProposal, UserComplianceRecord, COMPLIANCE_BUMP_AMOUNT, COMPLIANCE_LIFETIME_THRESHOLD,
    MAX_ADMINS, MIN_ADMINS,
};
use crate::upgrade;

#[contract]
pub struct CompliantId;

// --- Internal helpers ---

fn extend_compliance_ttl(env: &Env, key: &DataKey) {
    env.storage().persistent().extend_ttl(
        key,
        COMPLIANCE_LIFETIME_THRESHOLD,
        COMPLIANCE_BUMP_AMOUNT,
    );
}

fn read_trusted_issuers(env: &Env) -> Vec<Address> {
    env.storage()
        .instance()
        .get(&DataKey::TrustedIssuers)
        .unwrap_or(Vec::new(env))
}

fn write_trusted_issuers(env: &Env, issuers: &Vec<Address>) {
    env.storage()
        .instance()
        .set(&DataKey::TrustedIssuers, issuers);
}

fn require_trusted_issuer(env: &Env, addr: &Address) -> Result<(), CompliantIdError> {
    let issuers = read_trusted_issuers(env);
    if issuers.contains(addr) {
        return Ok(());
    }
    Err(CompliantIdError::NotTrustedIssuer)
}

fn read_restricted_countries(env: &Env) -> Vec<Symbol> {
    env.storage()
        .instance()
        .get(&DataKey::RestrictedCountries)
        .unwrap_or(Vec::new(env))
}

fn write_restricted_countries(env: &Env, countries: &Vec<Symbol>) {
    env.storage()
        .instance()
        .set(&DataKey::RestrictedCountries, countries);
}

fn read_subject_epoch(env: &Env, user: &Address) -> u32 {
    let key = DataKey::SubjectEpoch(user.clone());
    let epoch = env.storage().persistent().get(&key).unwrap_or(0);
    // Keep the epoch entry alive while it is being consulted. If it were allowed
    // to archive, it would read back as 0 and could resurrect an old
    // certificate.
    if env.storage().persistent().has(&key) {
        extend_compliance_ttl(env, &key);
    }
    epoch
}

fn write_subject_epoch(env: &Env, user: &Address, epoch: u32) {
    let key = DataKey::SubjectEpoch(user.clone());
    env.storage().persistent().set(&key, &epoch);
    extend_compliance_ttl(env, &key);
}

fn bump_subject_epoch(env: &Env, user: &Address) -> u32 {
    let next = read_subject_epoch(env, user) + 1;
    write_subject_epoch(env, user, next);
    next
}

/// A certificate only satisfies a compliance read when all of these hold:
/// the registry is running, the status is `Verified`, the level is high
/// enough, it has not expired, it belongs to the subject's current epoch, and
/// the issuing authority is still authorized. Both the epoch and the issuer
/// checks are O(1): removing an issuer or advancing the epoch invalidates
/// earlier certificates without scanning any record.
fn certificate_is_valid(
    env: &Env,
    user: &Address,
    record: &UserComplianceRecord,
    min_level: u32,
) -> bool {
    if admin::read_paused(env) {
        return false;
    }
    if record.status != ComplianceStatus::Verified
        || record.level < min_level
        || record.expires_at <= env.ledger().timestamp()
    {
        return false;
    }
    if record.epoch != read_subject_epoch(env, user) {
        return false;
    }
    require_trusted_issuer(env, &record.issuer).is_ok()
}

#[contractimpl]
impl CompliantId {
    // ============================================================
    // Constructor
    // ============================================================

    /// `admins` must contain 3..=5 distinct addresses and `threshold` must be
    /// between 1 and `admins.len()`. The administrator set itself is the only
    /// authority; there is no separate single-admin key.
    pub fn __constructor(env: Env, admins: Vec<Address>, threshold: u32) {
        if !(MIN_ADMINS..=MAX_ADMINS).contains(&admins.len()) {
            panic!("administrator set must contain 3 to 5 addresses");
        }
        if threshold < 1 || threshold > admins.len() {
            panic!("threshold must be between 1 and the administrator count");
        }
        for i in 0..admins.len() {
            let admin = admins.get(i).unwrap();
            for j in (i + 1)..admins.len() {
                if admins.get(j).unwrap() == admin {
                    panic!("duplicate administrator address");
                }
            }
        }

        admin::write_admins(&env, &admins);
        admin::write_threshold(&env, threshold);
        env.storage().instance().set(&DataKey::Paused, &false);
        env.storage()
            .instance()
            .set(&DataKey::GovernanceEpoch, &1u32);
        env.storage().instance().set(
            &DataKey::GovernanceTimelock,
            &crate::storage_types::DEFAULT_GOVERNANCE_TIMELOCK,
        );
        env.storage().instance().set(&DataKey::Version, &1u32);

        let empty_issuers: Vec<Address> = Vec::new(&env);
        write_trusted_issuers(&env, &empty_issuers);
        let empty_countries: Vec<Symbol> = Vec::new(&env);
        write_restricted_countries(&env, &empty_countries);

        admin::extend_instance_ttl(&env);
    }

    // ============================================================
    // Administrator governance
    // ============================================================

    /// Propose adding an administrator. Timelocked; explicit execution.
    pub fn propose_add_admin(
        env: Env,
        proposer: Address,
        new_admin: Address,
    ) -> Result<(), CompliantIdError> {
        admin::propose_add_admin(&env, &proposer, &new_admin)
    }

    /// Propose removing an administrator. Timelocked; explicit execution.
    pub fn propose_remove_admin(
        env: Env,
        proposer: Address,
        admin_to_remove: Address,
    ) -> Result<(), CompliantIdError> {
        admin::propose_remove_admin(&env, &proposer, &admin_to_remove)
    }

    pub fn approve_admin_proposal(
        env: Env,
        approver: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        admin::approve_admin_proposal(&env, &approver, &proposal_hash)
    }

    /// Execute an approved add/remove proposal inside its window.
    pub fn execute_admin_proposal(
        env: Env,
        caller: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        admin::execute_admin_proposal(&env, &caller, &proposal_hash)
    }

    pub fn cancel_admin_proposal(env: Env, caller: Address) -> Result<(), CompliantIdError> {
        admin::cancel_admin_proposal(&env, &caller)
    }

    pub fn get_admin_proposal(env: Env) -> Option<AdminProposal> {
        admin::get_admin_proposal(&env)
    }

    pub fn get_admin_proposal_hash(env: Env) -> Option<BytesN<32>> {
        admin::get_admin_proposal(&env)
            .map(|p| governance::admin_proposal_hash(&env, &p.action, &p.target))
    }

    /// Propose replacing one administrator with another. This is the recovery
    /// path for a lost administrator: the remaining members approve and execute
    /// after the timelock. Timelocked; explicit execution.
    pub fn propose_rotation(
        env: Env,
        proposer: Address,
        old_admin: Address,
        new_admin: Address,
    ) -> Result<(), CompliantIdError> {
        admin::propose_rotation(&env, &proposer, &old_admin, &new_admin)
    }

    pub fn approve_rotation_proposal(
        env: Env,
        approver: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        admin::approve_rotation_proposal(&env, &approver, &proposal_hash)
    }

    pub fn execute_rotation_proposal(
        env: Env,
        caller: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        admin::execute_rotation_proposal(&env, &caller, &proposal_hash)
    }

    pub fn cancel_rotation_proposal(env: Env, caller: Address) -> Result<(), CompliantIdError> {
        admin::cancel_rotation_proposal(&env, &caller)
    }

    pub fn get_rotation_proposal(env: Env) -> Option<RotationProposal> {
        admin::get_rotation_proposal(&env)
    }

    pub fn get_rotation_proposal_hash(env: Env) -> Option<BytesN<32>> {
        admin::get_rotation_proposal(&env)
            .map(|p| governance::rotation_proposal_hash(&env, &p.old_admin, &p.new_admin))
    }

    // ============================================================
    // Pause governance
    // ============================================================

    /// Propose pausing the registry. Threshold-gated, not timelocked.
    pub fn propose_pause(env: Env, proposer: Address) -> Result<(), CompliantIdError> {
        admin::propose_pause(&env, &proposer)
    }

    /// Propose unpausing the registry. Threshold-gated, not timelocked.
    pub fn propose_unpause(env: Env, proposer: Address) -> Result<(), CompliantIdError> {
        admin::propose_unpause(&env, &proposer)
    }

    pub fn approve_pause_proposal(
        env: Env,
        approver: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        admin::approve_pause_proposal(&env, &approver, &proposal_hash)
    }

    pub fn execute_pause_proposal(
        env: Env,
        caller: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        admin::execute_pause_proposal(&env, &caller, &proposal_hash)
    }

    pub fn cancel_pause_proposal(env: Env, caller: Address) -> Result<(), CompliantIdError> {
        admin::cancel_pause_proposal(&env, &caller)
    }

    pub fn get_pause_proposal(env: Env) -> Option<PauseProposal> {
        admin::get_pause_proposal(&env)
    }

    pub fn get_pause_proposal_hash(env: Env) -> Option<BytesN<32>> {
        admin::get_pause_proposal(&env).map(|p| governance::pause_proposal_hash(&env, &p.action))
    }

    pub fn is_paused(env: Env) -> bool {
        admin::read_paused(&env)
    }

    // ============================================================
    // Upgrade governance
    // ============================================================

    pub fn propose_upgrade(
        env: Env,
        proposer: Address,
        new_wasm_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        upgrade::propose_upgrade(&env, &proposer, &new_wasm_hash)
    }

    pub fn approve_upgrade(
        env: Env,
        approver: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        upgrade::approve_upgrade(&env, &approver, &proposal_hash)
    }

    pub fn execute_upgrade(
        env: Env,
        caller: Address,
        proposal_hash: BytesN<32>,
    ) -> Result<(), CompliantIdError> {
        upgrade::execute_upgrade(&env, &caller, &proposal_hash)
    }

    pub fn cancel_upgrade(env: Env, caller: Address) -> Result<(), CompliantIdError> {
        upgrade::cancel_upgrade(&env, &caller)
    }

    pub fn get_upgrade_proposal(env: Env) -> Option<UpgradeProposal> {
        upgrade::get_upgrade_proposal(&env)
    }

    pub fn get_upgrade_proposal_hash(env: Env) -> Option<BytesN<32>> {
        upgrade::get_upgrade_proposal(&env)
            .map(|p| governance::upgrade_proposal_hash(&env, &p.wasm_hash))
    }

    // ============================================================
    // Governance views
    // ============================================================

    pub fn get_admins(env: Env) -> Vec<Address> {
        admin::extend_instance_ttl(&env);
        admin::read_admins(&env)
    }

    /// Kept for read-ABI compatibility with the single-admin surface. Returns
    /// the first administrator; use `get_admins` for the full set.
    pub fn get_admin(env: Env) -> Address {
        admin::extend_instance_ttl(&env);
        admin::read_admins(&env)
            .get(0)
            .expect("administrator set is empty")
    }

    pub fn get_threshold(env: Env) -> u32 {
        admin::extend_instance_ttl(&env);
        admin::read_threshold(&env)
    }

    pub fn get_governance_epoch(env: Env) -> u32 {
        admin::extend_instance_ttl(&env);
        admin::read_governance_epoch(&env)
    }

    pub fn get_governance_timelock(env: Env) -> u64 {
        admin::extend_instance_ttl(&env);
        admin::read_governance_timelock(&env)
    }

    pub fn get_version(env: Env) -> u32 {
        admin::read_version(&env)
    }

    pub fn get_last_executed_wasm_hash(env: Env) -> Option<BytesN<32>> {
        admin::extend_instance_ttl(&env);
        admin::read_last_executed_wasm_hash(&env)
    }

    // ============================================================
    // Admin — Trusted Issuer Management
    // ============================================================

    /// Add a trusted issuer. Any current administrator can call this.
    pub fn add_trusted_issuer(
        env: Env,
        admin: Address,
        issuer: Address,
    ) -> Result<(), CompliantIdError> {
        admin.require_auth();
        admin::extend_instance_ttl(&env);
        admin::require_admin(&env, &admin)?;

        let mut issuers = read_trusted_issuers(&env);
        if issuers.contains(&issuer) {
            return Err(CompliantIdError::AlreadyTrustedIssuer);
        }

        issuers.push_back(issuer.clone());
        write_trusted_issuers(&env, &issuers);

        event::trusted_issuer_added(&env, &issuer);
        Ok(())
    }

    /// Remove a trusted issuer. Any current administrator can call this.
    /// Certificates the issuer already wrote stop satisfying reads immediately,
    /// because every read re-checks the issuer against this set.
    pub fn remove_trusted_issuer(
        env: Env,
        admin: Address,
        issuer: Address,
    ) -> Result<(), CompliantIdError> {
        admin.require_auth();
        admin::extend_instance_ttl(&env);
        admin::require_admin(&env, &admin)?;

        let issuers = read_trusted_issuers(&env);
        let mut found = false;
        let mut new_issuers: Vec<Address> = Vec::new(&env);
        for i in 0..issuers.len() {
            let existing = issuers.get(i).unwrap();
            if existing == issuer {
                found = true;
            } else {
                new_issuers.push_back(existing);
            }
        }

        if !found {
            return Err(CompliantIdError::IssuerNotFound);
        }

        write_trusted_issuers(&env, &new_issuers);

        event::trusted_issuer_removed(&env, &issuer);
        Ok(())
    }

    /// Check if an address is an authorized issuer. Configuration read; it is
    /// not gated by the pause state.
    pub fn is_trusted_issuer(env: Env, issuer: Address) -> bool {
        admin::extend_instance_ttl(&env);
        require_trusted_issuer(&env, &issuer).is_ok()
    }

    // ============================================================
    // Trusted Issuer — Compliance Record Management
    // ============================================================

    /// Set or update a user's compliance certificate. Only trusted issuers can
    /// call. The certificate records the issuer and the current subject epoch.
    /// Revoking and re-admitting bump the epoch, invalidating earlier
    /// certificates in O(1).
    pub fn set_compliance(
        env: Env,
        issuer: Address,
        user: Address,
        status: ComplianceStatus,
        level: u32,
        expires_at: u64,
        country_code: Symbol,
    ) -> Result<(), CompliantIdError> {
        issuer.require_auth();
        admin::extend_instance_ttl(&env);

        if admin::read_paused(&env) {
            return Err(CompliantIdError::Paused);
        }
        require_trusted_issuer(&env, &issuer)?;

        if level == 0 {
            return Err(CompliantIdError::InvalidLevel);
        }
        if expires_at <= env.ledger().timestamp() {
            return Err(CompliantIdError::InvalidExpiration);
        }

        let key = DataKey::Compliance(user.clone());
        let previous: Option<UserComplianceRecord> = env.storage().persistent().get(&key);
        let previous_revoked =
            matches!(previous, Some(ref record) if record.status == ComplianceStatus::Revoked);

        let revoking = status == ComplianceStatus::Revoked && !previous_revoked;
        let re_admitting = status == ComplianceStatus::Verified && previous_revoked;

        let epoch = if revoking || re_admitting {
            bump_subject_epoch(&env, &user)
        } else {
            read_subject_epoch(&env, &user)
        };

        let record = UserComplianceRecord {
            status: status.clone(),
            level,
            expires_at,
            country_code,
            issuer: issuer.clone(),
            epoch,
        };

        env.storage().persistent().set(&key, &record);
        extend_compliance_ttl(&env, &key);

        event::compliance_updated(&env, &user, &issuer, status, level, epoch);
        Ok(())
    }

    /// Suspend a user. Preserves level/expiry/country and the current epoch.
    pub fn suspend_user(env: Env, issuer: Address, user: Address) -> Result<(), CompliantIdError> {
        issuer.require_auth();
        admin::extend_instance_ttl(&env);
        require_trusted_issuer(&env, &issuer)?;

        let key = DataKey::Compliance(user.clone());
        let mut record: UserComplianceRecord = env
            .storage()
            .persistent()
            .get(&key)
            .ok_or(CompliantIdError::UserNotFound)?;

        record.status = ComplianceStatus::Suspended;
        record.issuer = issuer.clone();
        record.epoch = read_subject_epoch(&env, &user);

        env.storage().persistent().set(&key, &record);
        extend_compliance_ttl(&env, &key);

        event::compliance_updated(
            &env,
            &user,
            &issuer,
            ComplianceStatus::Suspended,
            record.level,
            record.epoch,
        );
        Ok(())
    }

    /// Revoke a user and advance the subject epoch, invalidating every earlier
    /// certificate without scanning other records.
    pub fn revoke_user(env: Env, issuer: Address, user: Address) -> Result<(), CompliantIdError> {
        issuer.require_auth();
        admin::extend_instance_ttl(&env);
        require_trusted_issuer(&env, &issuer)?;

        let key = DataKey::Compliance(user.clone());
        let mut record: UserComplianceRecord = env
            .storage()
            .persistent()
            .get(&key)
            .ok_or(CompliantIdError::UserNotFound)?;

        if record.status != ComplianceStatus::Revoked {
            record.epoch = bump_subject_epoch(&env, &user);
        }
        record.status = ComplianceStatus::Revoked;
        record.issuer = issuer.clone();

        env.storage().persistent().set(&key, &record);
        extend_compliance_ttl(&env, &key);

        event::compliance_updated(
            &env,
            &user,
            &issuer,
            ComplianceStatus::Revoked,
            record.level,
            record.epoch,
        );
        Ok(())
    }

    // ============================================================
    // Query Functions
    // ============================================================

    /// Get the full compliance record for a user. This is the raw stored
    /// certificate; use `is_compliant` / `check_compliance_with_country` for a
    /// decision, because those also require the issuer to still be authorized
    /// and the epoch to be current.
    pub fn get_compliance(
        env: Env,
        user: Address,
    ) -> Result<UserComplianceRecord, CompliantIdError> {
        admin::extend_instance_ttl(&env);
        let key = DataKey::Compliance(user);
        let record: UserComplianceRecord = env
            .storage()
            .persistent()
            .get(&key)
            .ok_or(CompliantIdError::UserNotFound)?;
        extend_compliance_ttl(&env, &key);
        Ok(record)
    }

    /// Current certificate epoch for a subject. Bumped on revoke/re-admit.
    pub fn get_subject_epoch(env: Env, user: Address) -> u32 {
        admin::extend_instance_ttl(&env);
        read_subject_epoch(&env, &user)
    }

    /// Check if a user is compliant: status == Verified, level >= min_level,
    /// not expired, certificate epoch current, issuer still authorized, and the
    /// registry not paused.
    pub fn is_compliant(env: Env, user: Address, min_level: u32) -> bool {
        admin::extend_instance_ttl(&env);
        let key = DataKey::Compliance(user.clone());
        if let Some(record) = env
            .storage()
            .persistent()
            .get::<DataKey, UserComplianceRecord>(&key)
        {
            extend_compliance_ttl(&env, &key);
            certificate_is_valid(&env, &user, &record, min_level)
        } else {
            false
        }
    }

    /// Combined check: `is_compliant` AND the user's country is not restricted.
    pub fn check_compliance_with_country(env: Env, user: Address, min_level: u32) -> bool {
        admin::extend_instance_ttl(&env);
        let key = DataKey::Compliance(user.clone());
        if let Some(record) = env
            .storage()
            .persistent()
            .get::<DataKey, UserComplianceRecord>(&key)
        {
            extend_compliance_ttl(&env, &key);
            if !certificate_is_valid(&env, &user, &record, min_level) {
                return false;
            }
            let countries = read_restricted_countries(&env);
            for i in 0..countries.len() {
                if countries.get(i).unwrap() == record.country_code {
                    return false;
                }
            }
            true
        } else {
            false
        }
    }

    // ============================================================
    // Admin — Country Restriction Management
    // ============================================================

    /// Add a restricted country code. Any current administrator can call this.
    pub fn add_restricted_country(
        env: Env,
        admin: Address,
        country_code: Symbol,
    ) -> Result<(), CompliantIdError> {
        admin.require_auth();
        admin::extend_instance_ttl(&env);
        admin::require_admin(&env, &admin)?;

        let mut countries = read_restricted_countries(&env);
        if countries.contains(&country_code) {
            return Err(CompliantIdError::CountryAlreadyRestricted);
        }

        countries.push_back(country_code.clone());
        write_restricted_countries(&env, &countries);

        event::country_restricted(&env, &country_code);
        Ok(())
    }

    /// Remove a restricted country code. Any current administrator can call this.
    pub fn remove_restricted_country(
        env: Env,
        admin: Address,
        country_code: Symbol,
    ) -> Result<(), CompliantIdError> {
        admin.require_auth();
        admin::extend_instance_ttl(&env);
        admin::require_admin(&env, &admin)?;

        let countries = read_restricted_countries(&env);
        let mut found = false;
        let mut new_countries: Vec<Symbol> = Vec::new(&env);
        for i in 0..countries.len() {
            let existing = countries.get(i).unwrap();
            if existing == country_code {
                found = true;
            } else {
                new_countries.push_back(existing);
            }
        }

        if !found {
            return Err(CompliantIdError::CountryNotRestricted);
        }

        write_restricted_countries(&env, &new_countries);

        event::country_unrestricted(&env, &country_code);
        Ok(())
    }

    /// Check if a country code is restricted.
    pub fn is_country_restricted(env: Env, country_code: Symbol) -> bool {
        admin::extend_instance_ttl(&env);
        let countries = read_restricted_countries(&env);
        countries.contains(&country_code)
    }

    /// Get all trusted issuers.
    pub fn get_trusted_issuers(env: Env) -> Vec<Address> {
        admin::extend_instance_ttl(&env);
        read_trusted_issuers(&env)
    }

    /// Get all restricted country codes.
    pub fn get_restricted_countries(env: Env) -> Vec<Symbol> {
        admin::extend_instance_ttl(&env);
        read_restricted_countries(&env)
    }
}

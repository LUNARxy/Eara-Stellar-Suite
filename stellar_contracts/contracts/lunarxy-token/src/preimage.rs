//! Canonical versioned preimage for signed mint authorizations.
//!
//! The layout is fixed by `openspec/changes/security-hardening/design.md`:
//!
//! ```text
//! "EARA_MINT_V2" || network_id(32) || contract_id(32) || caller(32)
//!   || function_tag(u8: user_mint=1, user_mint_with_token=2)
//!   || amount(i128 LE) || total_payment(i128 LE)
//!   || quote_id(16) || nonce(u64 LE) || expires_at(u64 LE)
//!   || payment_token(32) || treasury(32)   // user_mint_with_token only
//! ```
//!
//! Addresses are raw 32-byte keys (a contract hash or an account public key),
//! not StrKey strings and not XDR, so the encoding cannot drift between the
//! contract and the backend. All integers are fixed-width little-endian, and
//! the value signed by Ed25519 is the SHA-256 digest of the preimage.
//!
//! The payment fields are a suffix appended only for `user_mint_with_token`,
//! the only entry point that carries a payment token and a treasury. The
//! function tag is part of the digest, so the two lengths cannot be confused
//! and a custodial signature can never be replayed as a payment authorization.
//!
//! This module is compiled into the contract and is the single implementation
//! of the preimage; the test helpers and the backend must reproduce it
//! byte-for-byte.

use soroban_sdk::{Address, Bytes, BytesN, Env};
use stellar_strkey::Strkey;

/// Version tag that domain-separates the v2 layout from v1 signatures.
pub const MINT_PREIMAGE_PREFIX_V2: &[u8] = b"EARA_MINT_V2";

/// Length of a custodial (`user_mint`) v2 preimage:
/// 12 + 32 + 32 + 32 + 1 + 16 + 16 + 16 + 8 + 8.
pub const MINT_PREIMAGE_V2_CUSTODIAL_LEN: u32 = 173;

/// Length of a payment (`user_mint_with_token`) v2 preimage:
/// the custodial layout plus `payment_token(32) || treasury(32)`.
pub const MINT_PREIMAGE_V2_PAYMENT_LEN: u32 = 237;

/// Which signed-mint entry point an authorization targets.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum MintFunction {
    /// `user_mint` (custodial issuance, no on-chain payment).
    UserMint,
    /// `user_mint_with_token` (payment pulled from an allowance).
    UserMintWithToken,
}

impl MintFunction {
    /// The single-byte function tag bound into the preimage.
    pub fn tag(self) -> u8 {
        match self {
            MintFunction::UserMint => 1,
            MintFunction::UserMintWithToken => 2,
        }
    }
}

/// Every value bound by a v2 mint authorization.
///
/// `payment_token` and `treasury` are `Some` for `UserMintWithToken` and `None`
/// for `UserMint`; the builder rejects any other combination so a field can
/// never be silently dropped from the digest.
#[derive(Clone, Debug)]
pub struct MintPreimageV2 {
    pub network_id: BytesN<32>,
    pub contract_id: BytesN<32>,
    pub caller: BytesN<32>,
    pub function: MintFunction,
    pub amount: i128,
    pub total_payment: i128,
    pub quote_id: BytesN<16>,
    pub nonce: u64,
    pub expires_at: u64,
    pub payment_token: Option<BytesN<32>>,
    pub treasury: Option<BytesN<32>>,
}

/// Extract the raw 32-byte key of an `Address`.
///
/// The host exposes an address as a StrKey string; decoding it yields the
/// contract hash or Ed25519 public key the backend can also derive. The
/// strkey checksum is verified during decoding, so a malformed address panics
/// instead of contributing unverified bytes to the preimage.
pub fn address_key(env: &Env, address: &Address) -> BytesN<32> {
    let encoded = address.to_string();
    let mut buffer = [0u8; 56];
    let len = encoded.len() as usize;
    encoded.copy_into_slice(&mut buffer[..len]);

    match Strkey::from_slice(&buffer[..len]) {
        Ok(Strkey::PublicKeyEd25519(key)) => BytesN::from_array(env, &key.0),
        Ok(Strkey::Contract(contract)) => BytesN::from_array(env, &contract.0),
        _ => panic!("unsupported address type in mint authorization"),
    }
}

/// Build the unhashed v2 preimage, in the exact field order the contract and
/// the backend must agree on.
pub fn build_mint_preimage_v2(env: &Env, mint: &MintPreimageV2) -> Bytes {
    let mut preimage = Bytes::from_slice(env, MINT_PREIMAGE_PREFIX_V2);

    preimage.append(&Bytes::from(mint.network_id.clone()));
    preimage.append(&Bytes::from(mint.contract_id.clone()));
    preimage.append(&Bytes::from(mint.caller.clone()));

    preimage.push_back(mint.function.tag());

    for byte in mint.amount.to_le_bytes() {
        preimage.push_back(byte);
    }
    for byte in mint.total_payment.to_le_bytes() {
        preimage.push_back(byte);
    }
    for byte in mint.quote_id.clone().into_iter() {
        preimage.push_back(byte);
    }
    for byte in mint.nonce.to_le_bytes() {
        preimage.push_back(byte);
    }
    for byte in mint.expires_at.to_le_bytes() {
        preimage.push_back(byte);
    }

    match mint.function {
        MintFunction::UserMint => {
            if mint.payment_token.is_some() || mint.treasury.is_some() {
                panic!("custodial mint preimage cannot bind payment addresses");
            }
            debug_assert_eq!(preimage.len(), MINT_PREIMAGE_V2_CUSTODIAL_LEN);
        }
        MintFunction::UserMintWithToken => {
            let payment_token = mint
                .payment_token
                .as_ref()
                .unwrap_or_else(|| panic!("payment token missing from mint preimage"));
            let treasury = mint
                .treasury
                .as_ref()
                .unwrap_or_else(|| panic!("treasury missing from mint preimage"));

            preimage.append(&Bytes::from(payment_token.clone()));
            preimage.append(&Bytes::from(treasury.clone()));

            debug_assert_eq!(preimage.len(), MINT_PREIMAGE_V2_PAYMENT_LEN);
        }
    }

    preimage
}

/// The 32-byte digest that Ed25519 signs and verifies for a v2 authorization.
pub fn mint_preimage_v2_hash(env: &Env, mint: &MintPreimageV2) -> BytesN<32> {
    env.crypto()
        .sha256(&build_mint_preimage_v2(env, mint))
        .into()
}

/// Verify the Ed25519 signature over the v2 preimage digest.
pub fn verify_mint_signature(
    env: &Env,
    signer_key: &BytesN<32>,
    mint: &MintPreimageV2,
    signature: &BytesN<64>,
) {
    env.crypto().ed25519_verify(
        signer_key,
        &mint_preimage_v2_hash(env, mint).into(),
        signature,
    );
}

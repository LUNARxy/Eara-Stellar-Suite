#![cfg(test)]

//! Test-only helpers for the versioned signed-mint authorization.
//!
//! The v2 preimage is the canonical, domain-separated byte string defined in
//! `openspec/changes/security-hardening/design.md`:
//!
//! ```text
//! "EARA_MINT_V2" || network_id(32) || contract_id(32) || caller(32)
//!   || function_tag(u8: user_mint=1, user_mint_with_token=2)
//!   || amount(i128 LE) || total_payment(i128 LE)
//!   || quote_id(16) || nonce(u64 LE) || expires_at(u64 LE)
//!   || payment_token(32) || treasury(32)   // user_mint_with_token only
//! ```
//!
//! The payment suffix exists only for `user_mint_with_token`; the function tag
//! is inside the digest, so a 173-byte custodial preimage and a 237-byte
//! payment preimage can never be confused.
//!
//! Addresses are raw 32-byte keys (a contract hash or an account public key),
//! not StrKey strings and not XDR, so the encoding cannot drift between the
//! contract and the backend. All integers are fixed-width little-endian.
//!
//! The value signed by Ed25519 is the SHA-256 digest of the preimage, matching
//! the existing contract-side `sha256` + `ed25519_verify` flow.
//!
//! Nothing in this module is compiled into the contract; the byte layout
//! itself lives in `crate::preimage` so the contract and this helper share one
//! implementation.

use ed25519_dalek::{Signer, SigningKey};
use soroban_sdk::{Bytes, BytesN, Env};

pub use crate::preimage::{MintFunction, MintPreimageV2};

/// Version tag that domain-separates the v2 layout from v1 signatures.
pub use crate::preimage::MINT_PREIMAGE_PREFIX_V2;

/// Length of a custodial (`user_mint`) v2 preimage (173 bytes).
pub use crate::preimage::MINT_PREIMAGE_V2_CUSTODIAL_LEN;

/// Length of a payment (`user_mint_with_token`) v2 preimage (237 bytes).
pub use crate::preimage::MINT_PREIMAGE_V2_PAYMENT_LEN;

/// Build the unhashed v2 preimage, in the exact field order the contract and
/// the backend must agree on.
///
/// This delegates to the contract-side implementation so the helper can never
/// drift from what `user_mint` / `user_mint_with_token` verify.
pub fn build_mint_preimage_v2(env: &Env, mint: &MintPreimageV2) -> Bytes {
    crate::preimage::build_mint_preimage_v2(env, mint)
}

/// The 32-byte digest that Ed25519 signs and verifies for a v2 authorization.
pub fn mint_preimage_v2_hash(env: &Env, mint: &MintPreimageV2) -> BytesN<32> {
    crate::preimage::mint_preimage_v2_hash(env, mint)
}

/// Derive the on-chain `network_id` from a Stellar network passphrase.
pub fn network_id_from_passphrase(env: &Env, passphrase: &str) -> BytesN<32> {
    env.crypto()
        .sha256(&Bytes::from_slice(env, passphrase.as_bytes()))
        .into()
}

/// An Ed25519 keypair used as the contract's trusted mint signer.
///
/// Use [`FixtureSigner::from_seed`] when a test needs a stable key, and
/// [`FixtureSigner::public_key`] to register it through a signer-rotation
/// proposal.
pub struct FixtureSigner {
    signing_key: SigningKey,
    public_key: BytesN<32>,
}

impl FixtureSigner {
    /// Build a deterministic fixture signer from a 32-byte seed.
    pub fn from_seed(env: &Env, seed: [u8; 32]) -> Self {
        Self::from_signing_key(env, SigningKey::from_bytes(&seed))
    }

    fn from_signing_key(env: &Env, signing_key: SigningKey) -> Self {
        let public_key = BytesN::from_array(env, &signing_key.verifying_key().to_bytes());
        Self {
            signing_key,
            public_key,
        }
    }

    /// The 32-byte Ed25519 public key to register as `SignerKey`.
    pub fn public_key(&self) -> BytesN<32> {
        self.public_key.clone()
    }

    /// Sign a preimage digest, producing the 64-byte signature the contract
    /// verifies.
    pub fn sign_hash(&self, payload_hash: &BytesN<32>) -> BytesN<64> {
        let signature = self.signing_key.sign(&payload_hash.to_array());
        BytesN::from_array(payload_hash.env(), &signature.to_bytes())
    }

    /// Hash a v2 preimage and sign the digest.
    pub fn sign_preimage(&self, env: &Env, mint: &MintPreimageV2) -> BytesN<64> {
        self.sign_hash(&mint_preimage_v2_hash(env, mint))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture_preimage(env: &Env) -> MintPreimageV2 {
        MintPreimageV2 {
            network_id: BytesN::from_array(env, &[0x11; 32]),
            contract_id: BytesN::from_array(env, &[0x22; 32]),
            caller: BytesN::from_array(env, &[0x33; 32]),
            function: MintFunction::UserMintWithToken,
            amount: 0x0102_0304_0506_0708_090a_0b0c_0d0e_0f10i128,
            total_payment: 0x1112_1314_1516_1718_191a_1b1c_1d1e_1f20i128,
            quote_id: BytesN::from_array(env, &[0x44; 16]),
            nonce: 0x0102_0304_0506_0708u64,
            expires_at: 0x1112_1314_1516_1718u64,
            payment_token: Some(BytesN::from_array(env, &[0x55; 32])),
            treasury: Some(BytesN::from_array(env, &[0x66; 32])),
        }
    }

    fn assert_bytes_at(preimage: &Bytes, offset: u32, expected: &[u8]) {
        for (i, want) in expected.iter().enumerate() {
            let at = offset + i as u32;
            assert_eq!(preimage.get(at), Some(*want), "mismatch at byte {at}");
        }
    }

    #[test]
    fn prefix_is_the_v2_version_tag() {
        assert_eq!(MINT_PREIMAGE_PREFIX_V2, b"EARA_MINT_V2");
        assert_ne!(MINT_PREIMAGE_PREFIX_V2, b"EARA_MINT_V1");
    }

    #[test]
    fn preimage_length_is_frozen() {
        let env = Env::default();
        let preimage = build_mint_preimage_v2(&env, &fixture_preimage(&env));

        assert_eq!(preimage.len(), MINT_PREIMAGE_V2_PAYMENT_LEN);
        assert_eq!(MINT_PREIMAGE_V2_PAYMENT_LEN, 237);
        assert_eq!(MINT_PREIMAGE_V2_CUSTODIAL_LEN, 173);
    }

    #[test]
    fn preimage_field_offsets_match_the_design() {
        let env = Env::default();
        let mint = fixture_preimage(&env);
        let preimage = build_mint_preimage_v2(&env, &mint);

        // "EARA_MINT_V2" | network_id | contract_id | caller
        assert_bytes_at(&preimage, 0, MINT_PREIMAGE_PREFIX_V2);
        assert_bytes_at(&preimage, 12, &mint.network_id.to_array());
        assert_bytes_at(&preimage, 44, &mint.contract_id.to_array());
        assert_bytes_at(&preimage, 76, &mint.caller.to_array());

        // function_tag(u8) | amount(i128 LE) | total_payment(i128 LE)
        assert_eq!(
            preimage.get(108),
            Some(MintFunction::UserMintWithToken.tag())
        );
        assert_bytes_at(&preimage, 109, &mint.amount.to_le_bytes());
        assert_bytes_at(&preimage, 125, &mint.total_payment.to_le_bytes());

        // quote_id(16) | nonce(u64 LE) | expires_at(u64 LE)
        assert_bytes_at(&preimage, 141, &mint.quote_id.to_array());
        assert_bytes_at(&preimage, 157, &mint.nonce.to_le_bytes());
        assert_bytes_at(&preimage, 165, &mint.expires_at.to_le_bytes());

        // payment_token(32) | treasury(32)
        assert_bytes_at(
            &preimage,
            173,
            &mint.payment_token.as_ref().unwrap().to_array(),
        );
        assert_bytes_at(&preimage, 205, &mint.treasury.as_ref().unwrap().to_array());
    }

    #[test]
    fn function_tags_are_fixed_and_change_the_digest() {
        let env = Env::default();
        let mut mint = fixture_preimage(&env);
        mint.function = MintFunction::UserMint;
        mint.payment_token = None;
        mint.treasury = None;

        let user_mint = build_mint_preimage_v2(&env, &mint);
        let user_mint_hash = mint_preimage_v2_hash(&env, &mint);

        mint.function = MintFunction::UserMintWithToken;
        mint.payment_token = Some(BytesN::from_array(&env, &[0x55; 32]));
        mint.treasury = Some(BytesN::from_array(&env, &[0x66; 32]));
        let with_token = build_mint_preimage_v2(&env, &mint);
        let with_token_hash = mint_preimage_v2_hash(&env, &mint);

        assert_eq!(MintFunction::UserMint.tag(), 1);
        assert_eq!(MintFunction::UserMintWithToken.tag(), 2);
        assert_eq!(user_mint.get(108), Some(1));
        assert_eq!(with_token.get(108), Some(2));
        assert_eq!(user_mint.len(), MINT_PREIMAGE_V2_CUSTODIAL_LEN);
        assert_eq!(with_token.len(), MINT_PREIMAGE_V2_PAYMENT_LEN);
        assert_ne!(user_mint_hash, with_token_hash);
    }

    #[test]
    fn every_field_changes_the_digest() {
        let env = Env::default();
        let base = fixture_preimage(&env);
        let base_hash = mint_preimage_v2_hash(&env, &base);

        let mut mint = base.clone();
        mint.network_id = BytesN::from_array(&env, &[0x91; 32]);
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.contract_id = BytesN::from_array(&env, &[0x92; 32]);
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.caller = BytesN::from_array(&env, &[0x93; 32]);
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.function = MintFunction::UserMint;
        mint.payment_token = None;
        mint.treasury = None;
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.amount += 1;
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.total_payment += 1;
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.quote_id = BytesN::from_array(&env, &[0x94; 16]);
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.nonce += 1;
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.expires_at += 1;
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.payment_token = Some(BytesN::from_array(&env, &[0x95; 32]));
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);

        let mut mint = base.clone();
        mint.treasury = Some(BytesN::from_array(&env, &[0x96; 32]));
        assert_ne!(mint_preimage_v2_hash(&env, &mint), base_hash);
    }

    #[test]
    #[should_panic(expected = "custodial mint preimage cannot bind payment addresses")]
    fn custodial_preimage_rejects_payment_addresses() {
        let env = Env::default();
        let mut mint = fixture_preimage(&env);
        mint.function = MintFunction::UserMint;

        build_mint_preimage_v2(&env, &mint);
    }

    #[test]
    #[should_panic(expected = "payment token missing from mint preimage")]
    fn payment_preimage_requires_a_payment_token() {
        let env = Env::default();
        let mut mint = fixture_preimage(&env);
        mint.payment_token = None;

        build_mint_preimage_v2(&env, &mint);
    }

    #[test]
    #[should_panic(expected = "treasury missing from mint preimage")]
    fn payment_preimage_requires_a_treasury() {
        let env = Env::default();
        let mut mint = fixture_preimage(&env);
        mint.treasury = None;

        build_mint_preimage_v2(&env, &mint);
    }

    #[test]
    fn address_key_round_trips_an_account_strkey() {
        let env = Env::default();
        let payload = [0x5au8; 32];
        let strkey =
            stellar_strkey::Strkey::PublicKeyEd25519(stellar_strkey::ed25519::PublicKey(payload))
                .to_string();
        let address = soroban_sdk::Address::from_str(&env, strkey.as_str());

        assert_eq!(
            crate::preimage::address_key(&env, &address),
            BytesN::from_array(&env, &payload)
        );
    }

    #[test]
    fn address_key_round_trips_a_contract_strkey() {
        let env = Env::default();
        let payload = [0xa5u8; 32];
        let strkey =
            stellar_strkey::Strkey::Contract(stellar_strkey::Contract(payload)).to_string();
        let address = soroban_sdk::Address::from_str(&env, strkey.as_str());

        assert_eq!(
            crate::preimage::address_key(&env, &address),
            BytesN::from_array(&env, &payload)
        );
    }

    #[test]
    fn matches_the_shared_golden_vector() {
        // Known-answer vector for the extended layout (payment/treasury
        // suffix). It pins the cross-language byte layout: if either side
        // reorders or resizes a field, this digest changes on one side only.
        // The backend half of task 3.6 must reproduce this exact digest.
        let env = Env::default();

        let contract = soroban_sdk::Address::from_str(
            &env,
            "CC44C6TFT3YCF2EUG54ZHIBGFOGZLH3OO4XEENTOSGIJEP76KQ6BYTAC",
        );
        let caller = soroban_sdk::Address::from_str(
            &env,
            "GAZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTGMZTHCM6",
        );
        let payment_token = soroban_sdk::Address::from_str(
            &env,
            "CBCEIRCEIRCEIRCEIRCEIRCEIRCEIRCEIRCEIRCEIRCEIRCEIRCEJ5HZ",
        );
        let treasury = soroban_sdk::Address::from_str(
            &env,
            "GBKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKVKK3J",
        );

        let mint = MintPreimageV2 {
            network_id: BytesN::from_array(
                &env,
                &[
                    0xce, 0xe0, 0x30, 0x2d, 0x59, 0x84, 0x4d, 0x32, 0xbd, 0xca, 0x91, 0x5c, 0x82,
                    0x03, 0xdd, 0x44, 0xb3, 0x3f, 0xbb, 0x7e, 0xdc, 0x19, 0x05, 0x1e, 0xa3, 0x7a,
                    0xbe, 0xdf, 0x28, 0xec, 0xd4, 0x72,
                ],
            ),
            contract_id: crate::preimage::address_key(&env, &contract),
            caller: crate::preimage::address_key(&env, &caller),
            function: MintFunction::UserMintWithToken,
            amount: 1_000,
            total_payment: 250_000,
            quote_id: BytesN::from_array(
                &env,
                &[
                    0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xaa, 0xbb, 0xcc,
                    0xdd, 0xee, 0xff,
                ],
            ),
            nonce: 7,
            expires_at: 1_830_000_000,
            payment_token: Some(crate::preimage::address_key(&env, &payment_token)),
            treasury: Some(crate::preimage::address_key(&env, &treasury)),
        };

        let expected: [u8; 32] = [
            0xcd, 0xfe, 0xb5, 0xe3, 0x87, 0xb5, 0xfd, 0x9b, 0x2c, 0x24, 0x7e, 0x38, 0x84, 0xff,
            0xfc, 0xcf, 0x74, 0x76, 0xeb, 0x00, 0xbb, 0x2d, 0xc1, 0x2e, 0x94, 0x04, 0xff, 0x01,
            0xbc, 0x9e, 0xb0, 0x8c,
        ];

        assert_eq!(mint_preimage_v2_hash(&env, &mint).to_array(), expected);
    }

    #[test]
    fn network_id_is_sha256_of_the_passphrase() {
        let env = Env::default();

        let testnet = network_id_from_passphrase(&env, "Test SDF Network ; September 2015");
        let expected: [u8; 32] = [
            0xce, 0xe0, 0x30, 0x2d, 0x59, 0x84, 0x4d, 0x32, 0xbd, 0xca, 0x91, 0x5c, 0x82, 0x03,
            0xdd, 0x44, 0xb3, 0x3f, 0xbb, 0x7e, 0xdc, 0x19, 0x05, 0x1e, 0xa3, 0x7a, 0xbe, 0xdf,
            0x28, 0xec, 0xd4, 0x72,
        ];
        assert_eq!(testnet.to_array(), expected);

        let mainnet =
            network_id_from_passphrase(&env, "Public Global Stellar Network ; September 2015");
        assert_ne!(testnet, mainnet);
    }

    #[test]
    fn fixture_signer_signs_the_preimage_digest() {
        let env = Env::default();
        let mint = fixture_preimage(&env);
        let signer = FixtureSigner::from_seed(&env, [7u8; 32]);

        let digest = mint_preimage_v2_hash(&env, &mint);
        let signature = signer.sign_preimage(&env, &mint);

        // Verifies with the same primitive the contract uses.
        env.crypto()
            .ed25519_verify(&signer.public_key(), &digest.to_bytes(), &signature);
    }

    #[test]
    #[should_panic]
    fn fixture_signer_rejects_a_tampered_preimage() {
        let env = Env::default();
        let signer = FixtureSigner::from_seed(&env, [7u8; 32]);
        let original = fixture_preimage(&env);
        let signature = signer.sign_preimage(&env, &original);

        let mut tampered = original.clone();
        tampered.amount += 1;
        let digest = mint_preimage_v2_hash(&env, &tampered);

        env.crypto()
            .ed25519_verify(&signer.public_key(), &digest.to_bytes(), &signature);
    }

    #[test]
    fn seeded_fixture_signer_is_deterministic() {
        let env = Env::default();
        let digest = mint_preimage_v2_hash(&env, &fixture_preimage(&env));

        let a = FixtureSigner::from_seed(&env, [9u8; 32]);
        let b = FixtureSigner::from_seed(&env, [9u8; 32]);
        let different = FixtureSigner::from_seed(&env, [10u8; 32]);

        assert_eq!(a.public_key(), b.public_key());
        assert_eq!(a.sign_hash(&digest), b.sign_hash(&digest));
        assert_ne!(a.public_key(), different.public_key());
    }

    #[test]
    fn different_seeds_produce_different_signers() {
        let env = Env::default();

        let a = FixtureSigner::from_seed(&env, [11u8; 32]);
        let b = FixtureSigner::from_seed(&env, [12u8; 32]);

        assert_ne!(a.public_key(), b.public_key());
    }
}

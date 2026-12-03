// Stellar Application Types

export interface StellarNetworkConfig {
  networkPassphrase: string
  horizonUrl: string
  rpcUrl: string
  name: 'testnet' | 'mainnet'
  assetCode?: string
  assetIssuer?: string
}

export interface StellarWalletConnection {
  address: string   // Clave pública G... del account
  network: string   // 'testnet' | 'mainnet'
}

export interface StellarAsset {
  code: string       // 'XLM' o código del token custom
  issuer?: string    // undefined si es XLM nativo
  isNative: boolean
}

export interface StellarPaymentResult {
  transactionHash: string
  /** On-chain submission only: the backend has not confirmed the receipt yet. */
  status: 'confirmed' | 'pending' | 'failed'
  amount: string
  asset: string      // 'XLM' o 'CODE:ISSUER'
}

/**
 * Response from `GET /v1/private/tokens/mint_signature_token_stellar/{invest_id}`.
 *
 * The backend creates the `crypto` order and a single-use quote, then signs the
 * 237-byte tag-2 preimage (`mint_preimage.py`). The wallet submits exactly
 * `user_mint_with_token(caller, amount, payment_token, treasury, total_payment,
 * quote_id, nonce, expires_at, signature)`.
 */
export interface StellarSignatureResponse {
  /** Order created by the signing endpoint; the handle used to confirm. */
  order_id: number | string
  /** 16-byte quote id, 32 hex characters. */
  quote_id: string
  /** Number of LunarXY tokens to mint (integer, decimals=0) */
  amount: number | string
  /** Cost in payment token units (i128 as a string to avoid JS precision loss) */
  payment_amount: number | string
  /** Exact total in payment token units (same value as `payment_amount`). */
  total_payment: number | string
  /** Current on-chain nonce for the caller (u64) */
  nonce: number | string
  /** Quote expiry as Unix seconds */
  expires_at: number | string
  /** Platform user id */
  uid: number | string
  /** Hex-encoded 64-byte Ed25519 signature */
  signature: string
  /** Hex-encoded Ed25519 public key of the invest signer */
  signer_public_key: string
  /** Payment token contract (SAC address for native XLM) */
  payment_token: string
  /** Treasury account that receives the payment */
  treasury: string
  /** LunarXY contract address of the invest */
  contract: string
  /** Wallet that pays and receives the minted tokens */
  caller: string
  /** Stellar network name selected by the backend */
  network: string
  /** 32-byte network id, 64 hex characters */
  network_id: string
  /** Entry point name: `user_mint_with_token` */
  function: string
}

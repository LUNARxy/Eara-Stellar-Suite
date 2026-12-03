import http from "./Http-common";
import { apiPath, hashSegment, idSegment, slugSegment, uuidSegment, walletSegment } from "./apiPath";

// The shared interceptor forces `application/x-www-form-urlencoded`; the
// confirmation endpoint expects a JSON body, so this call replaces the
// transformation explicitly (same pattern as the password-reset endpoints).
const JSON_BODY = {
    transformRequest: [(data: unknown, headers: { set: (name: string, value: string) => void }) => {
        headers.set('Content-Type', 'application/json');
        return JSON.stringify(data);
    }],
}

class ContractDataService {
    /**
     * Get the backend Ed25519 authorization for `user_mint_with_token`.
     * Creates the crypto order and consumes a single-use quote.
     * Returns: { order_id, quote_id, amount, payment_amount, total_payment,
     *            nonce, expires_at, caller, contract, treasury, payment_token,
     *            network, network_id, function, signature, signer_public_key }
     *
     * The wallet is validated as a Stellar address before the call: it is part
     * of the message the backend signs, so a malformed value must not reach it.
     */
    getTokenMintSignatureStellar(invest_id, address, amount, price) {
        return http.get(apiPath("v1/private/tokens/mint_signature_token_stellar", idSegment(invest_id, "invest_id")), {
            params: {address: walletSegment(address, "address"), amount: amount, price: price},
        })
    }

    /**
     * Check whether a Stellar wallet address is compliant in the
     * CompliantId contract (public endpoint — no auth required).
     * Returns: { wallet: string, is_compliant: boolean }
     */
    isCompliantStellar(wallet: string) {
        return http.get("v1/private/stellar/is_compliant", {
            params: {wallet: walletSegment(wallet, "wallet")},
        })
    }

    getTokenData(invest_slug) {
        return http.get(apiPath("v1/private/tokens/phase_tokens_data", slugSegment(invest_slug, "invest_slug")))
    }

    /**
     * Read the order the signing endpoint created.
     * Returns status, receipt_status, tx_hash and `credited`; polling this is
     * the only way to know a purchase was credited.
     */
    getBuyTokensOrder(order_id) {
        return http.get(apiPath("v1/private/marketplace/buy_tokens", uuidSegment(order_id, "order_id")))
    }

    /**
     * Submit the transaction hash for background confirmation (202).
     * The backend parses the invocation, compares it with the order and credits
     * it exactly once; the client must poll `getBuyTokensOrder` afterwards.
     */
    confirmBuyTokens(order_id, tx_hash) {
        return http.post(
            apiPath("v1/private/marketplace/buy_tokens", uuidSegment(order_id, "order_id"), "confirm"),
            {tx_hash: hashSegment(tx_hash, "tx_hash")},
            JSON_BODY,
        )
    }
}

export default new ContractDataService();

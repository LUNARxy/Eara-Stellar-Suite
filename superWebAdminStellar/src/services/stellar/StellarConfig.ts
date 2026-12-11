export interface StellarNetworkConfig {
  networkPassphrase: string
  horizonUrl: string
  rpcUrl: string
  compliantIdContractAddress: string
  tokenDecimals: number
}

export const stellarConfig: StellarNetworkConfig = {
  networkPassphrase:
    process.env.VUE_APP_STELLAR_NETWORK_PASSPHRASE ??
    'Test SDF Network ; September 2015',
  horizonUrl:
    process.env.VUE_APP_STELLAR_HORIZON_URL ??
    'https://horizon-testnet.stellar.org',
  rpcUrl:
    process.env.VUE_APP_STELLAR_RPC_URL ??
    'https://soroban-testnet.stellar.org',
  compliantIdContractAddress:
    process.env.VUE_APP_COMPLIANT_ID_CONTRACT_ADDRESS ?? '',
  // lunarxy-token has 0 decimals: raw and display amounts are the same integer.
  tokenDecimals: parseInt(process.env.VUE_APP_LUNARXY_TOKEN_DECIMALS ?? '0', 10) || 0,
}

<template>
  <div class="compliance-registry-status">
    <p v-if="registry.status === 'configured'" class="registry-line">
      <span class="badge badge-success">ENFORCED</span>
      <span class="registry-text">
        Movement is validated on-chain against <code>{{ registry.address }}</code> before any
        balance changes.
      </span>
    </p>
    <p v-else-if="registry.status === 'none'" class="registry-line">
      <span class="badge badge-danger">MOVEMENT DISABLED</span>
      <span class="registry-text">
        No compliance registry is configured (<code>get_compliance_registry()</code> returns
        <code>None</code>), so the contract denies every <code>transfer</code>,
        <code>transfer_from</code> and mint. Movement stays disabled until governance approves a
        registry.
      </span>
    </p>
    <p v-else class="registry-line">
      <span class="badge badge-warning">STATUS UNKNOWN</span>
      <span class="registry-text">
        The contract did not answer <code>get_compliance_registry()</code>, so the enforcement
        state could not be read. The console does not assume movement is open; reload, and if it
        persists the deployed contract may predate the compliance getters.
      </span>
    </p>
  </div>
</template>

<script setup lang="ts">
import type { ComplianceRegistryState } from '@/services/stellar/StellarTypes'

defineProps<{
  registry: ComplianceRegistryState
}>()
</script>

<style scoped>
.compliance-registry-status {
  margin-top: 0.25rem;
}
.registry-line {
  display: flex;
  align-items: flex-start;
  gap: 0.6rem;
  flex-wrap: wrap;
  margin: 0;
}
.registry-text {
  font-size: 0.85rem;
  color: #555;
}
.badge {
  display: inline-block;
  padding: 0.2rem 0.6rem;
  border-radius: 4px;
  font-size: 0.78rem;
  font-weight: 600;
  letter-spacing: 0.05em;
  white-space: nowrap;
}
.badge-success { background: #e8f5e9; color: #2e7d32; }
.badge-danger  { background: #ffebee; color: #c62828; }
.badge-warning { background: #fff8e1; color: #f57f17; }
code {
  font-family: monospace;
  font-size: 0.8rem;
  background: #f5f5f5;
  padding: 0.1rem 0.3rem;
  border-radius: 3px;
  word-break: break-all;
}
</style>

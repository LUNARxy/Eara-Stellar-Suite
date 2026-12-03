<template>
  <div class="proposal-review">
    <h4>Review before signing</h4>

    <dl class="review-fields">
      <template v-for="field in review.fields" :key="field.label">
        <dt>{{ field.label }}</dt>
        <dd>{{ field.value }}</dd>
      </template>
    </dl>

    <p class="review-hash">
      <span class="review-label">Proposal hash (signed with the approval):</span>
      <code>{{ review.digest }}</code>
    </p>
    <p v-if="!review.onChainDigest" class="review-note review-note-danger">
      The contract did not return this proposal's digest, so approval is blocked.
    </p>
    <p
      v-else-if="review.onChainDigest !== review.digest"
      class="review-note review-note-danger"
    >
      The digest read from the contract differs from the one computed from these values:
      <code>{{ review.onChainDigest }}</code>. Approval is blocked.
    </p>

    <p class="review-window" :class="`window-${window.state}`">
      <span class="review-label">Execution window:</span> {{ window.label }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import {
  describeProposalWindow,
  type ProposalWindowFields,
  type ReviewableProposal,
} from '@/services/stellar/proposalReview'

/**
 * Structural shape the panel needs. Both the LunarXY review and the
 * Compliant-ID issuer review satisfy it, so one panel renders both.
 */
interface PanelReview extends ReviewableProposal, ProposalWindowFields {}

const props = defineProps<{
  review: PanelReview
  nowSeconds: number
}>()

const window = computed(() => describeProposalWindow(props.review, props.nowSeconds))
</script>

<style scoped>
.proposal-review {
  border: 1px solid #e0e0e0;
  border-radius: 8px;
  padding: 0.9rem 1rem;
  margin: 0.75rem 0;
  background: #fafafa;
}
.proposal-review h4 {
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #666;
  margin-bottom: 0.6rem;
}
.review-fields {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 0.25rem 1rem;
  margin-bottom: 0.6rem;
}
.review-fields dt {
  color: #666;
  font-size: 0.85rem;
}
.review-fields dd {
  font-family: monospace;
  font-size: 0.85rem;
  word-break: break-all;
  margin: 0;
}
.review-label {
  color: #666;
  font-size: 0.85rem;
}
.review-hash code {
  word-break: break-all;
  font-size: 0.8rem;
}
.review-note {
  font-size: 0.85rem;
  margin-top: 0.35rem;
}
.review-note-danger {
  color: #b71c1c;
}
.review-window {
  font-size: 0.85rem;
  margin-top: 0.35rem;
}
.window-expired,
.window-blocked-early {
  color: #b26a00;
}
.window-no-window {
  color: #666;
}
</style>

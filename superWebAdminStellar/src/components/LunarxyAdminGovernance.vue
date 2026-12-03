<template>
  <div class="lunarxy-governance-container">

    <!-- Loading Overlay -->
    <div v-if="isProcessingTx" class="loading-overlay">
      <div class="loading-modal">
        <div class="spinner"></div>
        <h3>{{ processingMessage }}</h3>
        <p>Please wait while the transaction is being processed...</p>
      </div>
    </div>

    <!-- Header -->
    <div class="header">
      <h1>LunarXY Token — Stellar Admin</h1>
      <p class="subtitle">
        Manage admin operations on the LunarXY Soroban contract via Freighter wallet.
      </p>
    </div>

    <!-- Wallet Connection -->
    <div v-if="!isConnected" class="connection-warning">
      <p>Please connect your Freighter wallet to use this panel.</p>
      <button @click="connectWallet" class="btn-connect" :disabled="isConnecting">
        <span v-if="isConnecting">Connecting...</span>
        <span v-else>Connect Freighter Wallet</span>
      </button>
      <div v-if="errorMessage && !isConnected" class="message error" style="margin-top: 1rem;">
        {{ errorMessage }}
      </div>
    </div>

    <div v-else class="content">

      <!-- Connected bar -->
      <div class="connected-bar">
        <span class="wallet-address">
          Connected: {{ truncateAddress(connectedAddress) }}
        </span>
        <button @click="disconnectWallet" class="btn-disconnect">Disconnect</button>
        <button @click="loadContractState" class="btn-secondary" :disabled="isLoadingState">
          <span v-if="isLoadingState">Loading...</span>
          <span v-else>Refresh State</span>
        </button>
      </div>

      <!-- Global messages -->
      <div v-if="successMessage" class="message success">{{ successMessage }}</div>
      <div v-if="errorMessage" class="message error">{{ errorMessage }}</div>

      <!-- ─── Contract State Panel ─────────────────────────────────────────── -->
      <div class="section-card state-panel">
        <h2>Contract State</h2>
        <div v-if="isLoadingState" class="loading-inline">Loading state...</div>
        <div v-else class="state-grid">
          <div class="state-item">
            <span class="state-label">Status</span>
            <span :class="contractState.paused ? 'badge badge-danger' : 'badge badge-success'">
              {{ contractState.paused ? 'PAUSED' : 'ACTIVE' }}
            </span>
          </div>
          <div class="state-item">
            <span class="state-label">Threshold</span>
            <span class="state-value">{{ contractState.threshold }} / {{ contractState.admins.length }} admins</span>
          </div>
          <div class="state-item full-width">
            <span class="state-label">Admins ({{ contractState.admins.length }})</span>
            <ul class="address-list">
              <li v-for="admin in contractState.admins" :key="admin" class="address-item">
                <span :class="admin === connectedAddress ? 'address-me' : ''">
                  {{ admin }}
                  <em v-if="admin === connectedAddress"> (you)</em>
                </span>
              </li>
            </ul>
          </div>

          <!-- Active Proposals Summary -->
          <div v-if="contractState.upgradeProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-warning">Active: Upgrade Proposal</span>
            <span class="proposal-detail">
              Proposer: {{ truncateAddress(contractState.upgradeProposal.proposer) }} |
              Approvals: {{ contractState.upgradeProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.adminProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-warning">
              Active: Admin Proposal ({{ contractState.adminProposal.action === 'add' ? 'Add' : 'Remove' }})
            </span>
            <span class="proposal-detail">
              Target: {{ truncateAddress(contractState.adminProposal.target) }} |
              Approvals: {{ contractState.adminProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.thresholdProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-warning">Active: Threshold Proposal</span>
            <span class="proposal-detail">
              New threshold: {{ contractState.thresholdProposal.newThreshold }} |
              Approvals: {{ contractState.thresholdProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.unpauseProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-warning">Active: Unpause Proposal</span>
            <span class="proposal-detail">
              Proposer: {{ truncateAddress(contractState.unpauseProposal.proposer) }} |
              Approvals: {{ contractState.unpauseProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.freezeProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-warning">
              Active: {{ contractState.freezeProposal.action === 'freeze' ? 'Freeze' : 'Unfreeze' }} Proposal
            </span>
            <span class="proposal-detail">
              Target: {{ truncateAddress(contractState.freezeProposal.target) }} |
              Approvals: {{ contractState.freezeProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.seizureProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-danger">Active: Seizure Proposal</span>
            <span class="proposal-detail">
              Target: {{ truncateAddress(contractState.seizureProposal.target) }} |
              Dest: {{ truncateAddress(contractState.seizureProposal.destination) }} |
              Approvals: {{ contractState.seizureProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.signerRotationProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-warning">Active: Signer Rotation Proposal</span>
            <span class="proposal-detail">
              New key: {{ abbreviateHex(contractState.signerRotationProposal.newSigner) }} |
              Approvals: {{ contractState.signerRotationProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div v-if="contractState.recoveryProposal" class="state-item full-width proposal-badge">
            <span class="badge badge-danger">
              Active: Recovery Proposal ({{ contractState.recoveryProposal.kind === 'sweep' ? 'Sweep' : 'Burn' }})
            </span>
            <span class="proposal-detail">
              {{ contractState.recoveryProposal.kind === 'sweep' ? 'To' : 'From' }}:
              {{ truncateAddress(contractState.recoveryProposal.target) }} |
              Amount (raw): {{ contractState.recoveryProposal.amount }} |
              Approvals: {{ contractState.recoveryProposal.approvals.length }} / {{ contractState.threshold }}
            </span>
          </div>
          <div class="state-item full-width">
            <span class="state-label">Mint signer key</span>
            <span v-if="contractState.signerKey" class="state-value">
              <code>{{ contractState.signerKey }}</code>
            </span>
            <span v-else class="state-value">Not configured</span>
            <small v-if="contractState.governanceTimelock !== null" class="hint">
              Governance timelock: {{ formatDuration(contractState.governanceTimelock) }}
            </small>
          </div>
          <div class="state-item full-width">
            <span class="state-label">Compliance registry</span>
            <ComplianceRegistryStatus :registry="contractState.complianceRegistry" />
          </div>
        </div>
      </div>

      <!-- ─── SINGLE-ADMIN OPERATIONS ──────────────────────────────────────── -->

      <!-- Pause Contract -->
      <div class="section-card section-danger">
        <h2>Pause Contract (Emergency)</h2>
        <p class="description">
          Immediately pauses all token transfers. Any single admin can execute this.
          Unpausing requires multi-sig approval.
        </p>
        <div v-if="contractState.paused" class="message warning">
          The contract is already paused. Use "Multi-sig: Unpause" below to propose unpausing.
        </div>
        <div v-else>
          <button
            @click="handlePause"
            class="btn-danger"
            :disabled="isSubmitting"
          >
            <span v-if="isSubmitting">Processing...</span>
            <span v-else>Pause Contract</span>
          </button>
        </div>
      </div>

      <!-- ─── MULTI-SIG: SIGNER KEY ROTATION ────────────────────────────────── -->
      <!-- (replaces the single-admin `set_signer_key`, removed from the ABI)  -->
      <div class="section-card section-danger">
        <h2>Multi-sig: Signer Key Rotation</h2>
        <p class="description">
          The signer key authorizes every backend-signed mint, so replacing it needs
          {{ contractState.threshold }} admin approval(s) and an explicit execution after the
          timelock. There is no single-admin write for this key.
        </p>
        <p class="description">
          <strong>Current signer key:</strong>
          <code v-if="contractState.signerKey">{{ contractState.signerKey }}</code>
          <em v-else>not configured</em>
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.signerRotationProposal" class="proposal-box">
          <h3>Active Signer Rotation Proposal</h3>
          <p><strong>New signer key:</strong> <code>{{ contractState.signerRotationProposal.newSigner }}</code></p>
          <p><strong>Proposer:</strong> {{ contractState.signerRotationProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.signerRotationProposal.approvals.length }} /
            {{ contractState.signerRotationProposal.thresholdSnapshot ?? contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.signerRotationProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.signer_rotation"
            :review="reviews.signer_rotation"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.signerRotationProposal.approvals.includes(connectedAddress)"
              @click="handleApproveSignerRotation"
              class="btn-primary"
              :disabled="isSubmitting || isWindowClosed(reviews.signer_rotation)"
            >
              Approve Rotation
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              @click="handleExecuteSignerRotation"
              class="btn-danger"
              :disabled="isSubmitting || !canExecute(reviews.signer_rotation, contractState.signerRotationProposal.approvals.length)"
            >
              Execute Rotation
            </button>

            <button
              v-if="contractState.signerRotationProposal.proposer === connectedAddress"
              @click="handleCancelSignerRotation"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
          <p class="execution-readiness">
            {{ executionHint(reviews.signer_rotation, contractState.signerRotationProposal.approvals.length) }}
          </p>
        </div>

        <!-- Propose a rotation -->
        <div v-else>
          <div class="form-group">
            <label>New Ed25519 Public Key (32 bytes / 64 hex chars)</label>
            <input
              v-model="signerRotationKeyHex"
              type="text"
              placeholder="aabbcc... (64 hex characters)"
              class="input-field"
              :disabled="isSubmitting"
              maxlength="66"
            />
            <small class="hint">
              Hex-encoded 32-byte Ed25519 public key, no <code>0x</code> prefix.
              Length: {{ normalizedSignerHex.length }} / 64 characters.
            </small>
            <small v-if="signerRotationKeyError" class="hint hint-error">
              {{ signerRotationKeyError }}
            </small>
          </div>

          <!-- Key review: the operator must confirm the exact key before proposing. -->
          <div v-if="signerRotationReviewed" class="key-review">
            <h4>Review the new signer key</h4>
            <p class="key-review-value"><code>{{ formattedSignerKey }}</code></p>
            <dl class="key-review-meta">
              <dt>Public key (hex)</dt>
              <dd>{{ normalizedSignerHex }}</dd>
              <dt>What it controls</dt>
              <dd>Every backend-signed mint (<code>user_mint</code>, <code>user_mint_with_token</code>).</dd>
              <dt>Execution</dt>
              <dd>
                Not immediate: {{ timelockLabel }}, then an administrator must execute the rotation
                inside the proposal's window before it expires.
              </dd>
            </dl>
            <p class="hint">
              Confirm this key out-of-band with the backend operator. A wrong key here locks out
              every signed mint until another rotation is approved and executed.
            </p>
          </div>

          <div class="proposal-actions">
            <button
              v-if="!signerRotationReviewed"
              type="button"
              class="btn-secondary"
              :disabled="isSubmitting || !isValidSignerKey"
              @click="signerRotationReviewed = true"
            >
              Review Key
            </button>
            <template v-else>
              <button
                type="button"
                class="btn-danger"
                :disabled="isSubmitting"
                @click="handleProposeSignerRotation"
              >
                Propose Rotation
              </button>
              <button
                type="button"
                class="btn-secondary"
                :disabled="isSubmitting"
                @click="resetSignerRotationForm"
              >
                Edit Key
              </button>
            </template>
          </div>
        </div>
      </div>

      <!-- ─── MULTI-SIG: UNPAUSE ────────────────────────────────────────────── -->
      <div class="section-card">
        <h2>Multi-sig: Unpause</h2>
        <p class="description">
          Unpausing the contract requires {{ contractState.threshold }} admin approval(s).
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.unpauseProposal" class="proposal-box">
          <h3>Active Unpause Proposal</h3>
          <p><strong>Proposer:</strong> {{ contractState.unpauseProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.unpauseProposal.approvals.length }} / {{ contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.unpauseProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.unpause"
            :review="reviews.unpause"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.unpauseProposal.approvals.includes(connectedAddress)"
              @click="handleApproveUnpause"
              class="btn-primary"
              :disabled="isSubmitting || isWindowClosed(reviews.unpause)"
            >
              Approve Unpause
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              v-if="contractState.unpauseProposal.proposer === connectedAddress"
              @click="handleCancelUnpause"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
        </div>

        <!-- No active proposal -->
        <div v-else>
          <div v-if="!contractState.paused" class="message warning">
            The contract is not paused — no unpause proposal is needed.
          </div>
          <button
            v-else
            @click="handleProposeUnpause"
            class="btn-primary"
            :disabled="isSubmitting"
          >
            Propose Unpause
          </button>
        </div>
      </div>

      <!-- ─── MULTI-SIG: UPGRADE ────────────────────────────────────────────── -->
      <div class="section-card section-danger">
        <h2>Multi-sig: Contract Upgrade</h2>
        <p class="description">
          Upgrading the contract WASM requires {{ contractState.threshold }} admin approval(s), then an
          explicit execution after the timelock. Reaching the threshold does not replace the code by
          itself.
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.upgradeProposal" class="proposal-box">
          <h3>Active Upgrade Proposal</h3>
          <p><strong>WASM Hash:</strong> <code>{{ contractState.upgradeProposal.wasmHash }}</code></p>
          <p><strong>Proposer:</strong> {{ contractState.upgradeProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.upgradeProposal.approvals.length }} /
            {{ contractState.upgradeProposal.thresholdSnapshot ?? contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.upgradeProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.upgrade"
            :review="reviews.upgrade"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.upgradeProposal.approvals.includes(connectedAddress)"
              @click="handleApproveUpgrade"
              class="btn-primary"
              :disabled="isSubmitting || isWindowClosed(reviews.upgrade)"
            >
              Approve Upgrade
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              @click="handleExecuteUpgrade"
              class="btn-danger"
              :disabled="isSubmitting || !canExecute(reviews.upgrade, contractState.upgradeProposal.approvals.length)"
            >
              Execute Upgrade
            </button>

            <button
              v-if="contractState.upgradeProposal.proposer === connectedAddress"
              @click="handleCancelUpgrade"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
          <p class="execution-readiness">
            {{ executionHint(reviews.upgrade, contractState.upgradeProposal.approvals.length) }}
          </p>
        </div>

        <!-- Propose new upgrade -->
        <div v-else>
          <form @submit.prevent="handleProposeUpgrade" class="operation-form">
            <div class="form-group">
              <label>New WASM Hash (32 bytes / 64 hex chars)</label>
              <input
                v-model="upgradeWasmHash"
                type="text"
                placeholder="aabbcc... (64 hex characters)"
                class="input-field"
                :disabled="isSubmitting"
                required
                maxlength="64"
              />
              <small class="hint">
                Hex-encoded SHA-256 hash of the new contract WASM, as returned by
                <code>stellar contract install</code>. Compare it against the hash in the release
                you validated: this hash is what the approval authorizes.
              </small>
            </div>
            <div v-if="normalizedWasmHash.length === 64" class="key-review">
              <h4>Review the WASM hash</h4>
              <p class="key-review-value"><code>{{ normalizedWasmHash }}</code></p>
              <dl class="key-review-meta">
                <dt>Execution</dt>
                <dd>
                  Not immediate: {{ timelockLabel }}, then an administrator must execute the upgrade
                  inside the proposal's window before it expires.
                </dd>
              </dl>
            </div>
            <button
              type="submit"
              class="btn-danger"
              :disabled="isSubmitting || normalizedWasmHash.length !== 64"
            >
              Propose Upgrade
            </button>
          </form>
        </div>
      </div>

      <!-- ─── MULTI-SIG: ADMINS ─────────────────────────────────────────────── -->
      <div class="section-card">
        <h2>Multi-sig: Admin Management</h2>
        <p class="description">
          Adding or removing admins requires {{ contractState.threshold }} approval(s).
          Only one proposal can be active at a time.
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.adminProposal" class="proposal-box">
          <h3>
            Active Proposal: {{ contractState.adminProposal.action === 'add' ? 'Add Admin' : 'Remove Admin' }}
          </h3>
          <p><strong>Target:</strong> {{ contractState.adminProposal.target }}</p>
          <p><strong>Proposer:</strong> {{ contractState.adminProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.adminProposal.approvals.length }} / {{ contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.adminProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.admin"
            :review="reviews.admin"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.adminProposal.approvals.includes(connectedAddress)"
              @click="handleApproveAdminProposal"
              class="btn-primary"
              :disabled="isSubmitting || isWindowClosed(reviews.admin)"
            >
              Approve
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              v-if="contractState.adminProposal.proposer === connectedAddress"
              @click="handleCancelAdminProposal"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
        </div>

        <!-- Propose add/remove -->
        <div v-else>
          <div class="tab-bar">
            <button
              :class="adminTab === 'add' ? 'tab-active' : 'tab'"
              @click="adminTab = 'add'"
            >Add Admin</button>
            <button
              :class="adminTab === 'remove' ? 'tab-active' : 'tab'"
              @click="adminTab = 'remove'"
            >Remove Admin</button>
          </div>

          <form @submit.prevent="adminTab === 'add' ? handleProposeAddAdmin() : handleProposeRemoveAdmin()" class="operation-form">
            <div class="form-group">
              <label>{{ adminTab === 'add' ? 'New Admin Address' : 'Admin Address to Remove' }}</label>
              <input
                v-model="adminTargetAddress"
                type="text"
                placeholder="GABC..."
                class="input-field"
                :disabled="isSubmitting"
                required
              />
            </div>
            <button
              type="submit"
              class="btn-primary"
              :disabled="isSubmitting || !isValidStellarAddress(adminTargetAddress)"
            >
              <span v-if="adminTab === 'add'">Propose Add Admin</span>
              <span v-else>Propose Remove Admin</span>
            </button>
          </form>
        </div>
      </div>

      <!-- ─── MULTI-SIG: THRESHOLD ──────────────────────────────────────────── -->
      <div class="section-card">
        <h2>Multi-sig: Change Threshold</h2>
        <p class="description">
          Changing the approval threshold requires {{ contractState.threshold }} approval(s).
          Current threshold: {{ contractState.threshold }}.
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.thresholdProposal" class="proposal-box">
          <h3>Active Threshold Proposal</h3>
          <p><strong>New Threshold:</strong> {{ contractState.thresholdProposal.newThreshold }}</p>
          <p><strong>Proposer:</strong> {{ contractState.thresholdProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.thresholdProposal.approvals.length }} / {{ contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.thresholdProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.threshold"
            :review="reviews.threshold"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.thresholdProposal.approvals.includes(connectedAddress)"
              @click="handleApproveThresholdProposal"
              class="btn-primary"
              :disabled="isSubmitting || isWindowClosed(reviews.threshold)"
            >
              Approve
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              v-if="contractState.thresholdProposal.proposer === connectedAddress"
              @click="handleCancelThresholdProposal"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
        </div>

        <!-- Propose new threshold -->
        <div v-else>
          <form @submit.prevent="handleProposeChangeThreshold" class="operation-form">
            <div class="form-group">
              <label>New Threshold (1 – {{ contractState.admins.length }})</label>
              <input
                v-model.number="newThreshold"
                type="number"
                :min="1"
                :max="contractState.admins.length"
                class="input-field"
                :disabled="isSubmitting"
                required
              />
            </div>
            <button
              type="submit"
              class="btn-primary"
              :disabled="isSubmitting || newThreshold < 1 || newThreshold > contractState.admins.length"
            >
              Propose Change Threshold
            </button>
          </form>
        </div>
      </div>

      <!-- ─── FROZEN STATUS CHECK ───────────────────────────────────────────── -->
      <div class="section-card">
        <h2>Check Frozen Status</h2>
        <p class="description">
          Check whether a given account address is currently frozen on the contract.
        </p>
        <form @submit.prevent="handleCheckFrozen" class="operation-form">
          <div class="form-group">
            <label>Account Address</label>
            <input
              v-model="frozenCheckAddress"
              type="text"
              placeholder="GABC..."
              class="input-field"
              :disabled="isSubmitting"
              required
            />
          </div>
          <button
            type="submit"
            class="btn-secondary"
            :disabled="isSubmitting || !isValidStellarAddress(frozenCheckAddress)"
          >
            Check Frozen
          </button>
        </form>
        <div v-if="frozenCheckResult !== null" class="message" :class="frozenCheckResult ? 'error' : 'success'" style="margin-top: 1rem;">
          {{ frozenCheckAddress }} is <strong>{{ frozenCheckResult ? 'FROZEN' : 'NOT frozen' }}</strong>.
        </div>
      </div>

      <!-- ─── MULTI-SIG: FREEZE / UNFREEZE ──────────────────────────────────── -->
      <div class="section-card">
        <h2>Multi-sig: Freeze / Unfreeze</h2>
        <p class="description">
          Freezing or unfreezing an account requires {{ contractState.threshold }} admin approval(s).
          Only one freeze proposal can be active at a time. Admin addresses cannot be frozen.
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.freezeProposal" class="proposal-box">
          <h3>
            Active Proposal: {{ contractState.freezeProposal.action === 'freeze' ? 'Freeze Account' : 'Unfreeze Account' }}
          </h3>
          <p><strong>Target:</strong> {{ contractState.freezeProposal.target }}</p>
          <p><strong>Proposer:</strong> {{ contractState.freezeProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.freezeProposal.approvals.length }} / {{ contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.freezeProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.freeze"
            :review="reviews.freeze"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.freezeProposal.approvals.includes(connectedAddress)"
              @click="handleApproveFreezeProposal"
              class="btn-primary"
              :disabled="isSubmitting || isWindowClosed(reviews.freeze)"
            >
              Approve
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              v-if="contractState.freezeProposal.proposer === connectedAddress"
              @click="handleCancelFreezeProposal"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
        </div>

        <!-- Propose new freeze/unfreeze -->
        <div v-else>
          <div class="tab-bar">
            <button
              :class="freezeTab === 'freeze' ? 'tab-active' : 'tab'"
              @click="freezeTab = 'freeze'"
            >Freeze</button>
            <button
              :class="freezeTab === 'unfreeze' ? 'tab-active' : 'tab'"
              @click="freezeTab = 'unfreeze'"
            >Unfreeze</button>
          </div>

          <form @submit.prevent="freezeTab === 'freeze' ? handleProposeFreeze() : handleProposeUnfreeze()" class="operation-form">
            <div class="form-group">
              <label>{{ freezeTab === 'freeze' ? 'Account to Freeze' : 'Account to Unfreeze' }}</label>
              <input
                v-model="freezeTargetAddress"
                type="text"
                placeholder="GABC..."
                class="input-field"
                :disabled="isSubmitting"
                required
              />
              <small class="hint" v-if="freezeTab === 'freeze'">
                Cannot freeze admin addresses. Account must not already be frozen.
              </small>
              <small class="hint" v-else>
                Account must currently be frozen.
              </small>
            </div>
            <button
              type="submit"
              class="btn-primary"
              :disabled="isSubmitting || !isValidStellarAddress(freezeTargetAddress)"
            >
              <span v-if="freezeTab === 'freeze'">Propose Freeze</span>
              <span v-else>Propose Unfreeze</span>
            </button>
          </form>
        </div>
      </div>

      <!-- ─── MULTI-SIG: SEIZURE / EMBARGO ──────────────────────────────────── -->
      <div class="section-card section-danger">
        <h2>Multi-sig: Seizure / Embargo</h2>
        <p class="description">
          Confiscate tokens from a frozen account and transfer them to a destination address.
          Requires {{ contractState.threshold }} admin approval(s). The target must be frozen first.
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.seizureProposal" class="proposal-box">
          <h3>Active Seizure Proposal</h3>
          <p><strong>Target (frozen):</strong> {{ contractState.seizureProposal.target }}</p>
          <p><strong>Destination:</strong> {{ contractState.seizureProposal.destination }}</p>
          <p><strong>Amount (raw):</strong> {{ contractState.seizureProposal.amount }}</p>
          <p><strong>Proposer:</strong> {{ contractState.seizureProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.seizureProposal.approvals.length }} / {{ contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.seizureProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.seizure"
            :review="reviews.seizure"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.seizureProposal.approvals.includes(connectedAddress)"
              @click="handleApproveSeizure"
              class="btn-danger"
              :disabled="isSubmitting || isWindowClosed(reviews.seizure)"
            >
              Approve Seizure
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              v-if="contractState.seizureProposal.proposer === connectedAddress"
              @click="handleCancelSeizure"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
        </div>

        <!-- Propose new seizure -->
        <div v-else>
          <form @submit.prevent="handleProposeSeizure" class="operation-form">
            <div class="form-group">
              <label>Target Account (must be frozen)</label>
              <input
                v-model="seizureTargetAddress"
                type="text"
                placeholder="GABC..."
                class="input-field"
                :disabled="isSubmitting"
                required
              />
            </div>
            <div class="form-group">
              <label>Destination Address</label>
              <input
                v-model="seizureDestinationAddress"
                type="text"
                placeholder="GABC..."
                class="input-field"
                :disabled="isSubmitting"
                required
              />
              <small class="hint">Address that will receive the seized tokens. Cannot be the target.</small>
            </div>
            <div class="form-group">
              <label>Amount</label>
              <input
                v-model="seizureAmount"
                type="number"
                min="0"
                step="any"
                placeholder="100.0"
                class="input-field"
                :disabled="isSubmitting"
                required
              />
              <small class="hint">Amount in display units (e.g. 100 = 100 tokens). Must not exceed target balance.</small>
            </div>
            <button
              type="submit"
              class="btn-danger"
              :disabled="isSubmitting || !isValidStellarAddress(seizureTargetAddress) || !isValidStellarAddress(seizureDestinationAddress) || !seizureAmount"
            >
              Propose Seizure
            </button>
          </form>
        </div>
      </div>

      <!-- ─── MULTI-SIG: COMPLIANCE REGISTRY ────────────────────────────────── -->
      <div class="section-card section-danger">
        <h2>Multi-sig: Compliance Registry</h2>
        <p class="description">
          The registry decides who may hold or receive tokens: <code>transfer</code>,
          <code>transfer_from</code> and both mint paths are denied unless it reports the account
          as compliant, and they are denied when no registry is configured. Replacing it needs
          {{ contractState.threshold }} admin approval(s), then {{ timelockNoun }}, and an
          administrator must execute the change inside its window before it expires.
        </p>

        <div class="registry-status-block">
          <span class="state-label">Current registry</span>
          <ComplianceRegistryStatus :registry="contractState.complianceRegistry" />
        </div>

        <!-- Active proposal -->
        <div v-if="contractState.complianceProposal" class="proposal-box">
          <h3>Active Compliance Registry Proposal</h3>
          <p><strong>New registry:</strong> <code>{{ contractState.complianceProposal.newRegistry }}</code></p>
          <p><strong>Proposer:</strong> {{ contractState.complianceProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.complianceProposal.approvals.length }} /
            {{ contractState.complianceProposal.thresholdSnapshot ?? contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.complianceProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.compliance_registry"
            :review="reviews.compliance_registry"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.complianceProposal.approvals.includes(connectedAddress)"
              @click="handleApproveComplianceRegistry"
              class="btn-danger"
              :disabled="isSubmitting || isWindowClosed(reviews.compliance_registry) || missingRequiredWindow('compliance_registry', reviews.compliance_registry)"
            >
              Approve Registry Change
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              @click="handleExecuteComplianceRegistry"
              class="btn-danger"
              :disabled="isSubmitting || !canExecute(reviews.compliance_registry, contractState.complianceProposal.approvals.length, 'compliance_registry')"
            >
              Execute Registry Change
            </button>

            <button
              v-if="contractState.complianceProposal.proposer === connectedAddress"
              @click="handleCancelComplianceRegistry"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
          <p class="execution-readiness">
            {{ executionHint(reviews.compliance_registry, contractState.complianceProposal.approvals.length, 'compliance_registry') }}
            Approvals are bound to the proposal digest, so a substituted proposal is rejected.
          </p>
        </div>

        <!-- Propose a change -->
        <div v-else>
          <div class="form-group">
            <label>New Compliant-ID registry contract address</label>
            <input
              v-model="complianceRegistryAddress"
              type="text"
              placeholder="C... (56 characters)"
              class="input-field"
              :disabled="isSubmitting"
              maxlength="56"
            />
            <small class="hint">
              Must be a contract (<code>C…</code>) that answers
              <code>is_compliant(account, min_level)</code>. The contract probes it before accepting
              the proposal, so an unreadable address is rejected on purpose.
            </small>
            <small v-if="complianceRegistryAddressError" class="hint hint-error">
              {{ complianceRegistryAddressError }}
            </small>
          </div>

          <!-- Address review: a wrong registry denies movement for every holder. -->
          <div v-if="complianceRegistryReviewed" class="key-review">
            <h4>Review the new registry</h4>
            <p class="key-review-value"><code>{{ complianceRegistryAddress }}</code></p>
            <dl class="key-review-meta">
              <dt>What it controls</dt>
              <dd>
                Every <code>transfer</code>, <code>transfer_from</code> and mint: movement is denied
                unless this registry reports the holder as compliant.
              </dd>
              <dt>Effect of a wrong address</dt>
              <dd>
                Movement is denied for every holder until another registry change reaches the
                threshold.
              </dd>
              <dt>Execution</dt>
              <dd>
                Timelocked: {{ timelockLabel }}, an administrator must execute the change inside
                the proposal's window before it expires. Reaching the threshold only records the
                last approval; it does not change the registry.
              </dd>
            </dl>
          </div>

          <div class="proposal-actions">
            <button
              v-if="!complianceRegistryReviewed"
              type="button"
              class="btn-secondary"
              :disabled="isSubmitting || !isValidComplianceRegistryAddress"
              @click="complianceRegistryReviewed = true"
            >
              Review Address
            </button>
            <template v-else>
              <button
                type="button"
                class="btn-danger"
                :disabled="isSubmitting"
                @click="handleProposeComplianceRegistry"
              >
                Propose Registry Change
              </button>
              <button
                type="button"
                class="btn-secondary"
                :disabled="isSubmitting"
                @click="resetComplianceRegistryForm"
              >
                Edit Address
              </button>
            </template>
          </div>
        </div>
      </div>

      <!-- ─── MULTI-SIG: RECOVERY (burn during pause, sweep residue) ─────────── -->
      <div class="section-card section-danger">
        <h2>Multi-sig: Recovery (Burn / Sweep)</h2>
        <p class="description">
          The only value-moving path available while the token is paused, and the only way to burn
          during a pause. Needs {{ contractState.threshold }} admin approval(s), then
          {{ timelockNoun }}, and an administrator must execute it inside its window before it
          expires. Reaching the threshold only records the last approval.
        </p>

        <!-- Active proposal -->
        <div v-if="contractState.recoveryProposal" class="proposal-box">
          <h3>
            Active Recovery Proposal:
            {{ contractState.recoveryProposal.kind === 'sweep' ? 'Sweep residue' : 'Burn' }}
          </h3>
          <p>
            <strong>{{ contractState.recoveryProposal.kind === 'sweep' ? 'Destination' : 'Burn from' }}:</strong>
            {{ contractState.recoveryProposal.target }}
          </p>
          <p><strong>Amount (raw):</strong> {{ contractState.recoveryProposal.amount }}</p>
          <p><strong>Proposer:</strong> {{ contractState.recoveryProposal.proposer }}</p>
          <p>
            <strong>Approvals:</strong>
            {{ contractState.recoveryProposal.approvals.length }} /
            {{ contractState.recoveryProposal.thresholdSnapshot ?? contractState.threshold }}
          </p>
          <ul class="address-list">
            <li v-for="a in contractState.recoveryProposal.approvals" :key="a">{{ a }}</li>
          </ul>

          <ProposalReviewPanel
            v-if="reviews.recovery"
            :review="reviews.recovery"
            :now-seconds="nowSeconds"
          />

          <div class="proposal-actions">
            <button
              v-if="!contractState.recoveryProposal.approvals.includes(connectedAddress)"
              @click="handleApproveRecovery"
              class="btn-danger"
              :disabled="isSubmitting || isWindowClosed(reviews.recovery) || missingRequiredWindow('recovery', reviews.recovery)"
            >
              Approve Recovery
            </button>
            <span v-else class="already-approved">You have already approved</span>

            <button
              @click="handleExecuteRecovery"
              class="btn-danger"
              :disabled="isSubmitting || !canExecute(reviews.recovery, contractState.recoveryProposal.approvals.length, 'recovery')"
            >
              Execute Recovery
            </button>

            <button
              v-if="contractState.recoveryProposal.proposer === connectedAddress"
              @click="handleCancelRecovery"
              class="btn-secondary"
              :disabled="isSubmitting"
            >
              Cancel Proposal
            </button>
          </div>
          <p class="execution-readiness">
            {{ executionHint(reviews.recovery, contractState.recoveryProposal.approvals.length, 'recovery') }}
          </p>
        </div>

        <!-- Propose a recovery action -->
        <div v-else>
          <div class="tab-bar">
            <button
              :class="recoveryTab === 'burn' ? 'tab-active' : 'tab'"
              @click="recoveryTab = 'burn'"
            >Burn</button>
            <button
              :class="recoveryTab === 'sweep' ? 'tab-active' : 'tab'"
              @click="recoveryTab = 'sweep'"
            >Sweep residue</button>
          </div>

          <form @submit.prevent="recoveryTab === 'burn' ? handleProposeRecoveryBurn() : handleProposeSweep()" class="operation-form">
            <div class="form-group">
              <label>{{ recoveryTab === 'burn' ? 'Account to burn from' : 'Sweep destination' }}</label>
              <input
                v-model="recoveryTargetAddress"
                type="text"
                placeholder="GABC..."
                class="input-field"
                :disabled="isSubmitting"
                required
              />
              <small class="hint" v-if="recoveryTab === 'burn'">
                Tokens are burned from this balance and total supply drops by the same amount.
              </small>
              <small class="hint" v-else>
                Moves tokens accidentally sent to the token contract itself. Cannot be the token contract.
              </small>
            </div>
            <div class="form-group">
              <label>Amount</label>
              <input
                v-model="recoveryAmount"
                type="number"
                min="0"
                step="any"
                placeholder="100.0"
                class="input-field"
                :disabled="isSubmitting"
                required
              />
              <small class="hint">Display units (e.g. 100 = 100 tokens). Must be positive.</small>
            </div>
            <button
              type="submit"
              class="btn-danger"
              :disabled="isSubmitting || !isValidStellarAddress(recoveryTargetAddress) || !recoveryAmount"
            >
              <span v-if="recoveryTab === 'burn'">Propose Burn</span>
              <span v-else>Propose Sweep</span>
            </button>
          </form>
        </div>
      </div>

    </div><!-- end .content -->
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onUnmounted, watch } from 'vue'
import { logger } from '@/services/logger'
import { lunarxyAdminService } from '@/services/stellar/LunarxyAdminService'
import type { LunarxyContractState } from '@/services/stellar/StellarTypes'
import ProposalReviewPanel from './ProposalReviewPanel.vue'
import ComplianceRegistryStatus from './ComplianceRegistryStatus.vue'
import {
  buildProposalReview,
  buildProposalReviews,
  describeExecutionReadiness,
  describeProposalWindow,
  describeReview,
  formatDuration,
  isExecutionWindowMissing,
  proposalApprovalCount,
  requiresExecutionWindow,
  verifyProposalReview,
  type GuardVerdict,
  type ProposalReview,
} from '@/services/stellar/proposalReview'
import type { ProposalKind } from '@/services/stellar/proposalDigest'

// ─── Props ─────────────────────────────────────────────────────────────────────

const props = defineProps<{
  contractId: string
}>()

// ─── Reactive state ────────────────────────────────────────────────────────────

const isConnected     = ref(false)
const isConnecting    = ref(false)
const isSubmitting    = ref(false)
const isLoadingState  = ref(false)
const isProcessingTx  = ref(false)
const processingMessage = ref('')
const successMessage  = ref('')
const errorMessage    = ref('')
const connectedAddress = ref('')

// ─── Governance review state ───────────────────────────────────────────────────
//
// `reviews` holds what the administrator is currently shown. Before signing, the
// console re-reads the proposal and compares that fresh review with this one, so
// a proposal that changed after it was displayed can never be approved.

const REVIEWED_KINDS: ProposalKind[] = [
  'upgrade',
  'admin',
  'threshold',
  'unpause',
  'freeze',
  'seizure',
  'signer_rotation',
  'recovery',
  'compliance_registry',
]

const reviews = reactive<Partial<Record<ProposalKind, ProposalReview>>>({})
const nowSeconds = ref(Math.floor(Date.now() / 1000))
let clock: ReturnType<typeof setInterval> | null = null

// Form fields — multi-sig signer rotation
const signerRotationKeyHex = ref('')
const signerRotationReviewed = ref(false)

// Form fields — multi-sig upgrade
const upgradeWasmHash = ref('')

// Form fields — multi-sig admins
const adminTab          = ref<'add' | 'remove'>('add')
const adminTargetAddress = ref('')

// Form fields — multi-sig threshold
const newThreshold = ref(1)

// Form fields — freeze / unfreeze
const freezeTab          = ref<'freeze' | 'unfreeze'>('freeze')
const freezeTargetAddress = ref('')

// Form fields — seizure
const seizureTargetAddress      = ref('')
const seizureDestinationAddress = ref('')
const seizureAmount             = ref<number | null>(null)

// Form fields — recovery (burn / sweep)
const recoveryTab           = ref<'burn' | 'sweep'>('burn')
const recoveryTargetAddress = ref('')
const recoveryAmount        = ref<number | null>(null)

// Form fields — compliance registry change
const complianceRegistryAddress = ref('')
const complianceRegistryReviewed = ref(false)

// Frozen check
const frozenCheckAddress = ref('')
const frozenCheckResult  = ref<boolean | null>(null)

// Contract state
const contractState = reactive<LunarxyContractState>({
  admins: [],
  threshold: 0,
  paused: false,
  version: 0,
  upgradeProposal: null,
  adminProposal: null,
  thresholdProposal: null,
  unpauseProposal: null,
  freezeProposal: null,
  seizureProposal: null,
  paymentTokenProposal: null,
  signerRotationProposal: null,
  recoveryProposal: null,
  complianceProposal: null,
  signerKey: null,
  governanceTimelock: null,
  complianceRegistry: { status: 'unavailable' },
})

// ─── Mount ─────────────────────────────────────────────────────────────────────

onMounted(async () => {
  lunarxyAdminService.initialize()
  clock = setInterval(() => {
    nowSeconds.value = Math.floor(Date.now() / 1000)
  }, 1000)
  lunarxyAdminService.setContractId(props.contractId)
  try {
    const connection = await lunarxyAdminService.checkWalletConnection()
    if (connection) {
      isConnected.value = true
      connectedAddress.value = connection.address
      await loadContractState()
    }
  } catch (err) {
    logger.debug('wallet.connection.absent', err)
  }
})

onUnmounted(() => {
  if (clock) clearInterval(clock)
  clock = null
})

// Re-scope and reload when the selected invest changes, so no state from the
// previous invest's contract leaks into this one.
const resetContractState = () => {
  Object.assign(contractState, {
    admins: [],
    threshold: 0,
    paused: false,
    version: 0,
    upgradeProposal: null,
    adminProposal: null,
    thresholdProposal: null,
    unpauseProposal: null,
    freezeProposal: null,
    seizureProposal: null,
    paymentTokenProposal: null,
    signerRotationProposal: null,
    recoveryProposal: null,
    complianceProposal: null,
    signerKey: null,
    governanceTimelock: null,
    complianceRegistry: { status: 'unavailable' },
  })
  for (const kind of REVIEWED_KINDS) delete reviews[kind]
}

watch(
  () => props.contractId,
  async (next, previous) => {
    if (!next || next === previous) return
    lunarxyAdminService.setContractId(next)
    resetContractState()
    successMessage.value = ''
    errorMessage.value = ''
    frozenCheckResult.value = null
    if (isConnected.value) await loadContractState()
  },
)

// ─── Wallet ────────────────────────────────────────────────────────────────────

const connectWallet = async () => {
  isConnecting.value = true
  errorMessage.value = ''
  try {
    const connection = await lunarxyAdminService.connectWallet()
    isConnected.value = true
    connectedAddress.value = connection.address
    await loadContractState()
  } catch (err: any) {
    errorMessage.value = err.message ?? 'Failed to connect Freighter wallet'
    isConnected.value = false
  } finally {
    isConnecting.value = false
  }
}

const disconnectWallet = () => {
  lunarxyAdminService.disconnectWallet()
  isConnected.value = false
  connectedAddress.value = ''
}

// ─── State loading ─────────────────────────────────────────────────────────────

const loadContractState = async () => {
  isLoadingState.value = true
  try {
    const state = await lunarxyAdminService.getContractState()
    Object.assign(contractState, state)
    refreshReviews(state)
    newThreshold.value = state.threshold || 1
  } catch (err: any) {
    logger.error('governance.state.load_failed', err)
    errorMessage.value = 'Failed to load contract state: ' + (err.message ?? err)
  } finally {
    isLoadingState.value = false
  }
}

// ─── Helpers ───────────────────────────────────────────────────────────────────

const truncateAddress = (addr: string): string => {
  if (!addr || addr.length < 12) return addr
  return addr.slice(0, 6) + '...' + addr.slice(-4)
}

const isValidStellarAddress = (addr: string): boolean => {
  return /^G[A-Z2-7]{55}$/.test(addr)
}

const abbreviateHex = (hex: string): string => {
  if (!hex || hex.length <= 20) return hex
  return hex.slice(0, 10) + '…' + hex.slice(-8)
}

// ─── Signer rotation form ─────────────────────────────────────────────────────

const normalizedSignerHex = computed(() => signerRotationKeyHex.value.replace(/^0x/, '').toLowerCase())

const signerRotationKeyError = computed(() => {
  const hex = normalizedSignerHex.value
  if (!hex) return ''
  if (!/^[0-9a-f]*$/.test(hex)) return 'Only hexadecimal characters (0-9, a-f) are allowed.'
  if (hex.length !== 64) return `A key is 32 bytes: ${hex.length} of 64 characters entered.`
  if (/^0+$/.test(hex)) return 'The all-zero key is not a valid Ed25519 public key; the contract rejects it.'
  return ''
})

const isValidSignerKey = computed(() => normalizedSignerHex.value.length === 64 && !signerRotationKeyError.value)

/** Grouped in 8-character blocks so a mistyped character is visible on review. */
const formattedSignerKey = computed(() =>
  (normalizedSignerHex.value.match(/.{1,8}/g) ?? []).join(' '),
)

/** Any edit invalidates the review: the operator must review the key they propose. */
watch(signerRotationKeyHex, () => {
  signerRotationReviewed.value = false
})

const resetSignerRotationForm = () => {
  signerRotationKeyHex.value = ''
  signerRotationReviewed.value = false
}

// ─── Compliance registry form ────────────────────────────────────────────────

const complianceRegistryAddressError = computed(() => {
  const address = complianceRegistryAddress.value.trim()
  if (!address) return ''
  if (/^G/.test(address)) {
    return 'That is an account address. The registry must be a contract (C…): the token calls is_compliant on it.'
  }
  if (!/^[A-Z2-7]+$/.test(address)) return 'Only base32 characters (A-Z, 2-7) are allowed.'
  if (address.length !== 56) return `A Stellar address is 56 characters: ${address.length} of 56 entered.`
  if (!/^C[A-Z2-7]{55}$/.test(address)) return 'The address must be a contract (C…).'
  return ''
})

const isValidComplianceRegistryAddress = computed(
  () => complianceRegistryAddressError.value === '' && complianceRegistryAddress.value.trim().length === 56,
)

/** Any edit invalidates the review: the operator must review the address they propose. */
watch(complianceRegistryAddress, () => {
  complianceRegistryReviewed.value = false
})

const resetComplianceRegistryForm = () => {
  complianceRegistryAddress.value = ''
  complianceRegistryReviewed.value = false
}

const normalizedWasmHash = computed(() => upgradeWasmHash.value.replace(/^0x/, '').toLowerCase())

/** Human phrasing of the contract's governance timelock, when it reports one. */
const timelockLabel = computed(() => {
  const timelock = contractState.governanceTimelock
  if (timelock === null || timelock === undefined) return 'after the governance timelock elapses'
  return `after a ${formatDuration(timelock)} timelock`
})

/** The timelock as a noun phrase, for sentences that already have a verb. */
const timelockNoun = computed(() => {
  const timelock = contractState.governanceTimelock
  if (timelock === null || timelock === undefined) return 'the governance timelock'
  return `a ${formatDuration(timelock)} timelock`
})

// ─── Execution readiness ──────────────────────────────────────────────────────

/** True when a kind whose contract always reports a window is missing it (older ABI). */
const missingRequiredWindow = (kind: ProposalKind, review?: ProposalReview): boolean =>
  requiresExecutionWindow(kind) && !!review && isExecutionWindowMissing(review)

/** True when the proposal is approved and inside its execution window. */
const canExecute = (
  review: ProposalReview | undefined,
  approvals: number,
  kind?: ProposalKind,
): boolean =>
  !!review &&
  !(kind && missingRequiredWindow(kind, review)) &&
  describeExecutionReadiness(review, approvals, nowSeconds.value).ok

/** Why execution is or is not available, shown under the execute button. */
const executionHint = (
  review: ProposalReview | undefined,
  approvals: number,
  kind?: ProposalKind,
): string => {
  if (!review) return ''
  if (kind && missingRequiredWindow(kind, review)) {
    return (
      'The contract did not report the execution window, so execution is blocked. ' +
      'The console and the contract must be deployed together.'
    )
  }
  return describeExecutionReadiness(review, approvals, nowSeconds.value).message
}

const handleSuccess = async (message: string) => {
  isSubmitting.value = false
  isProcessingTx.value = false
  successMessage.value = message
  setTimeout(() => { successMessage.value = '' }, 5000)
  await loadContractState()
}

const handleError = (err: any) => {
  isSubmitting.value = false
  isProcessingTx.value = false
  errorMessage.value = err?.message ?? String(err)
  logger.error('governance.action.failed', err)
}

// ─── Governance review helpers ─────────────────────────────────────────────────

/** Replace the displayed reviews with those of a fresh state snapshot. */
const refreshReviews = (state: LunarxyContractState) => {
  const next = buildProposalReviews(state)
  for (const kind of REVIEWED_KINDS) {
    const review = next[kind]
    if (review) reviews[kind] = review
    else delete reviews[kind]
  }
}

/** True when the proposal can no longer be acted on (expired, when it has an expiry). */
const isWindowClosed = (review?: ProposalReview): boolean =>
  !!review && describeProposalWindow(review, nowSeconds.value).state === 'expired'

const formatGuardFailure = (verdict: GuardVerdict): string => {
  const lines = [verdict.message ?? 'Approval blocked.']
  if (verdict.differences.length > 0) {
    lines.push('Differences from what was displayed:')
    for (const diff of verdict.differences) {
      lines.push(`· ${diff.label}: displayed "${diff.reviewed}" — now "${diff.fresh}"`)
    }
    lines.push('Review the values shown now and approve again if they are correct.')
  }
  return lines.join('\n')
}

/**
 * Approve a proposal, fail-closed.
 *
 * 1. Re-read the proposal from the contract right now.
 * 2. Compare it with the review the administrator is looking at; abort on any
 *    difference, on an expired proposal, or when the contract does not return a
 *    digest to bind the approval to.
 * 3. Ask for an explicit confirmation listing the exact values and the hash.
 * 4. Sign, passing that hash, so the contract rejects it if anything changed.
 */
const signProposalApproval = async (
  kind: ProposalKind,
  label: string,
  sign: (digest: string) => Promise<{ txHash: string; success: boolean; errorMessage?: string }>,
) => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = `Re-reading the ${label} proposal from the contract...`

  try {
    const freshState = await lunarxyAdminService.getContractState()
    const fresh = buildProposalReview(freshState, kind)

    const verdict = verifyProposalReview({
      reviewed: reviews[kind] ?? null,
      fresh,
      nowSeconds: Math.floor(Date.now() / 1000),
      requireWindow: requiresExecutionWindow(kind),
    })

    if (!verdict.ok || !fresh) {
      Object.assign(contractState, freshState)
      refreshReviews(freshState)
      throw new Error(formatGuardFailure(verdict))
    }

    const confirmed = confirm(
      `Approve this ${label} proposal?\n\n` +
        `${describeReview(fresh)}\n\n` +
        'Your approval is cryptographically bound to the proposal hash above.',
    )
    if (!confirmed) {
      isSubmitting.value = false
      isProcessingTx.value = false
      processingMessage.value = ''
      return
    }

    Object.assign(contractState, freshState)
    refreshReviews(freshState)

    processingMessage.value = `Approving ${label} — please confirm in Freighter...`
    const result = await sign(fresh.digest)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`${label} proposal approved. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: execute ───────────────────────────────────────────────────────

/**
 * Execute an approved proposal, fail-closed.
 *
 * Same re-read and digest comparison as an approval (the contract binds
 * execution to the digest too), plus the execution precondition check so the
 * operator sees *why* the button is available: approvals reached, and for the
 * timelocked kinds, inside `[execute_after, expires_at]`. Nothing is signed
 * when any of it does not hold.
 */
const signProposalExecution = async (
  kind: ProposalKind,
  label: string,
  sign: (digest: string) => Promise<{ txHash: string; success: boolean; errorMessage?: string }>,
) => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = `Re-reading the ${label} proposal from the contract...`

  try {
    const freshState = await lunarxyAdminService.getContractState()
    const fresh = buildProposalReview(freshState, kind)
    const now = Math.floor(Date.now() / 1000)

    const verdict = verifyProposalReview({
      reviewed: reviews[kind] ?? null,
      fresh,
      nowSeconds: now,
      requireWindow: requiresExecutionWindow(kind),
    })

    if (!verdict.ok || !fresh) {
      Object.assign(contractState, freshState)
      refreshReviews(freshState)
      throw new Error(formatGuardFailure(verdict))
    }

    const approvals = proposalApprovalCount(freshState, kind)
    const readiness = describeExecutionReadiness(fresh, approvals, now)
    if (!readiness.ok) {
      Object.assign(contractState, freshState)
      refreshReviews(freshState)
      throw new Error(`Execution is not available yet. ${readiness.message}`)
    }

    const window = describeProposalWindow(fresh, now)
    const confirmed = confirm(
      `Execute this ${label} proposal now? This takes effect on-chain immediately.\n\n` +
        `${describeReview(fresh)}\n\n` +
        `Window: ${window.label}\n` +
        `${readiness.message}\n\n` +
        'Your execution is bound to the proposal hash above.',
    )
    if (!confirmed) {
      isSubmitting.value = false
      isProcessingTx.value = false
      processingMessage.value = ''
      return
    }

    Object.assign(contractState, freshState)
    refreshReviews(freshState)

    processingMessage.value = `Executing ${label} — please confirm in Freighter...`
    const result = await sign(fresh.digest)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`${label} executed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Single-admin: Pause ───────────────────────────────────────────────────────

const handlePause = async () => {
  if (!confirm('Are you sure you want to PAUSE the contract? This will halt all token transfers.')) return
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Pausing contract — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.pause(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Contract paused. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Signer key rotation ───────────────────────────────────────────

const handleProposeSignerRotation = async () => {
  if (!isValidSignerKey.value) return
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing signer key rotation — please confirm in Freighter...'
  try {
    const newKey = normalizedSignerHex.value
    const result = await lunarxyAdminService.proposeSignerRotation(connectedAddress.value, newKey)
    if (!result.success) throw new Error(result.errorMessage)
    resetSignerRotationForm()
    await handleSuccess(
      `Signer rotation proposed for key ${abbreviateHex(newKey)}. ` +
        `It needs ${contractState.threshold} approval(s), the timelock, and an explicit execution. ` +
        `TX: ${result.txHash}`,
    )
  } catch (err) {
    handleError(err)
  }
}

const handleApproveSignerRotation = () =>
  signProposalApproval('signer_rotation', 'signer rotation', digest =>
    lunarxyAdminService.approveSignerRotation(connectedAddress.value, digest),
  )

const handleExecuteSignerRotation = () =>
  signProposalExecution('signer_rotation', 'signer rotation', digest =>
    lunarxyAdminService.executeSignerRotation(connectedAddress.value, digest),
  )

const handleCancelSignerRotation = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling signer rotation proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelSignerRotation(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Signer rotation proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Unpause ────────────────────────────────────────────────────────

const handleProposeUnpause = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing unpause — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeUnpause(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Unpause proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveUnpause = () =>
  signProposalApproval('unpause', 'unpause', digest =>
    lunarxyAdminService.approveUnpause(connectedAddress.value, digest),
  )

const handleCancelUnpause = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling unpause proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelUnpause(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Unpause proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Upgrade ────────────────────────────────────────────────────────

const handleProposeUpgrade = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing upgrade — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeUpgrade(connectedAddress.value, upgradeWasmHash.value)
    if (!result.success) throw new Error(result.errorMessage)
    upgradeWasmHash.value = ''
    await handleSuccess(`Upgrade proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveUpgrade = () =>
  signProposalApproval('upgrade', 'upgrade', digest =>
    lunarxyAdminService.approveUpgrade(connectedAddress.value, digest),
  )

const handleExecuteUpgrade = () =>
  signProposalExecution('upgrade', 'upgrade', digest =>
    lunarxyAdminService.executeUpgrade(connectedAddress.value, digest),
  )

const handleCancelUpgrade = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling upgrade proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelUpgrade(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Upgrade proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Admin Management ──────────────────────────────────────────────

const handleProposeAddAdmin = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing add admin — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeAddAdmin(connectedAddress.value, adminTargetAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    adminTargetAddress.value = ''
    await handleSuccess(`Add admin proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleProposeRemoveAdmin = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing remove admin — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeRemoveAdmin(connectedAddress.value, adminTargetAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    adminTargetAddress.value = ''
    await handleSuccess(`Remove admin proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveAdminProposal = () =>
  signProposalApproval('admin', 'admin', digest =>
    lunarxyAdminService.approveAdminProposal(connectedAddress.value, digest),
  )

const handleCancelAdminProposal = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling admin proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelAdminProposal(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Admin proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Threshold ──────────────────────────────────────────────────────

const handleProposeChangeThreshold = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing threshold change — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeChangeThreshold(connectedAddress.value, newThreshold.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Threshold change proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveThresholdProposal = () =>
  signProposalApproval('threshold', 'threshold', digest =>
    lunarxyAdminService.approveThresholdProposal(connectedAddress.value, digest),
  )

const handleCancelThresholdProposal = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling threshold proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelThresholdProposal(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Threshold proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Frozen status check ───────────────────────────────────────────────────────

const handleCheckFrozen = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  frozenCheckResult.value = null
  try {
    const frozen = await lunarxyAdminService.isFrozen(frozenCheckAddress.value)
    frozenCheckResult.value = frozen
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Freeze / Unfreeze ──────────────────────────────────────────────

const handleProposeFreeze = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Validating freeze request...'
  try {
    // Pre-flight: fetch fresh admin list
    const admins = await lunarxyAdminService.getAdmins()

    // Pre-flight: proposer must be an admin
    if (!admins.includes(connectedAddress.value)) {
      throw new Error('You are not an admin. Only admins can propose a freeze.')
    }

    // Pre-flight: target cannot be an admin
    if (admins.includes(freezeTargetAddress.value)) {
      throw new Error('Cannot freeze an admin address.')
    }

    // Pre-flight: check if target is already frozen
    const frozen = await lunarxyAdminService.isFrozen(freezeTargetAddress.value)
    if (frozen) {
      throw new Error('This account is already frozen.')
    }

    // Pre-flight: check if a freeze proposal is already active
    const proposal = await lunarxyAdminService.getFreezeProposal()
    if (proposal) {
      throw new Error('A freeze proposal is already active. Cancel it first.')
    }

    processingMessage.value = 'Proposing freeze — please confirm in Freighter...'
    const result = await lunarxyAdminService.proposeFreeze(connectedAddress.value, freezeTargetAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    freezeTargetAddress.value = ''
    await handleSuccess(`Freeze proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleProposeUnfreeze = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing unfreeze — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeUnfreeze(connectedAddress.value, freezeTargetAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    freezeTargetAddress.value = ''
    await handleSuccess(`Unfreeze proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveFreezeProposal = () =>
  signProposalApproval('freeze', 'freeze', digest =>
    lunarxyAdminService.approveFreezeProposal(connectedAddress.value, digest),
  )

const handleCancelFreezeProposal = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling freeze proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelFreezeProposal(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Freeze proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Seizure / Embargo ──────────────────────────────────────────────

const handleProposeSeizure = async () => {
  if (!seizureAmount.value || seizureAmount.value <= 0) return
  if (!confirm('Are you sure you want to propose a SEIZURE? This will confiscate tokens from the frozen account.')) return
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing seizure — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeSeizure(
      connectedAddress.value,
      seizureTargetAddress.value,
      seizureDestinationAddress.value,
      seizureAmount.value,
    )
    if (!result.success) throw new Error(result.errorMessage)
    seizureTargetAddress.value = ''
    seizureDestinationAddress.value = ''
    seizureAmount.value = null
    await handleSuccess(`Seizure proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveSeizure = () =>
  signProposalApproval('seizure', 'seizure', digest =>
    lunarxyAdminService.approveSeizure(connectedAddress.value, digest),
  )

const handleCancelSeizure = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling seizure proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelSeizure(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Seizure proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Compliance registry ───────────────────────────────────────────

const handleProposeComplianceRegistry = async () => {
  if (!isValidComplianceRegistryAddress.value) return
  const newRegistry = complianceRegistryAddress.value.trim()
  if (
    contractState.complianceRegistry.status === 'configured' &&
    contractState.complianceRegistry.address === newRegistry
  ) {
    errorMessage.value = 'That is already the configured registry: the contract rejects an unchanged address.'
    return
  }
  if (!confirm(
    `Propose this compliance registry change?\n\nNew registry: ${newRegistry}\n\n` +
      'The registry decides whether transfers and mints are allowed. Reaching the approval ' +
      'threshold only records the last approval; the change takes effect after the governance ' +
      'timelock, when an administrator executes it inside the proposal window.',
  )) return
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing compliance registry change — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeComplianceRegistry(
      connectedAddress.value,
      newRegistry,
    )
    if (!result.success) throw new Error(result.errorMessage)
    resetComplianceRegistryForm()
    await handleSuccess(`Compliance registry change proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveComplianceRegistry = () =>
  signProposalApproval('compliance_registry', 'compliance registry', digest =>
    lunarxyAdminService.approveComplianceRegistry(connectedAddress.value, digest),
  )

const handleExecuteComplianceRegistry = () =>
  signProposalExecution('compliance_registry', 'compliance registry', digest =>
    lunarxyAdminService.executeComplianceRegistry(connectedAddress.value, digest),
  )

const handleCancelComplianceRegistry = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling compliance registry proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelComplianceRegistry(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Compliance registry proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

// ─── Multi-sig: Recovery (burn / sweep) ───────────────────────────────────────

const handleProposeRecoveryBurn = async () => {
  if (!recoveryAmount.value || recoveryAmount.value <= 0) return
  if (!confirm(
    'Propose a BURN under recovery? This destroys tokens from the target balance and reduces ' +
      'total supply. It needs the full admin threshold, the governance timelock and an explicit ' +
      'execution inside the proposal window.',
  )) return
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing recovery burn — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeRecoveryBurn(
      connectedAddress.value,
      recoveryTargetAddress.value,
      recoveryAmount.value,
    )
    if (!result.success) throw new Error(result.errorMessage)
    recoveryTargetAddress.value = ''
    recoveryAmount.value = null
    await handleSuccess(`Recovery burn proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleProposeSweep = async () => {
  if (!recoveryAmount.value || recoveryAmount.value <= 0) return
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Proposing sweep — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.proposeSweep(
      connectedAddress.value,
      recoveryTargetAddress.value,
      recoveryAmount.value,
    )
    if (!result.success) throw new Error(result.errorMessage)
    recoveryTargetAddress.value = ''
    recoveryAmount.value = null
    await handleSuccess(`Sweep proposed. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}

const handleApproveRecovery = () =>
  signProposalApproval('recovery', 'recovery', digest =>
    lunarxyAdminService.approveRecovery(connectedAddress.value, digest),
  )

const handleExecuteRecovery = () =>
  signProposalExecution('recovery', 'recovery', digest =>
    lunarxyAdminService.executeRecovery(connectedAddress.value, digest),
  )

const handleCancelRecovery = async () => {
  errorMessage.value = ''
  successMessage.value = ''
  isSubmitting.value = true
  isProcessingTx.value = true
  processingMessage.value = 'Cancelling recovery proposal — please confirm in Freighter...'
  try {
    const result = await lunarxyAdminService.cancelRecovery(connectedAddress.value)
    if (!result.success) throw new Error(result.errorMessage)
    await handleSuccess(`Recovery proposal cancelled. TX: ${result.txHash}`)
  } catch (err) {
    handleError(err)
  }
}
</script>

<style scoped>
/* ─── Layout ─────────────────────────────────────────────────────────────────── */
.lunarxy-governance-container {
  padding: 2rem;
  max-width: 900px;
  margin: 0 auto;
  font-family: inherit;
  color: #333;
}

.header {
  margin-bottom: 2rem;
}
.header h1 {
  font-size: 1.8rem;
  font-weight: 700;
  margin-bottom: 0.25rem;
}
.subtitle {
  color: #666;
  font-size: 0.95rem;
}

/* ─── Wallet connection warning ──────────────────────────────────────────────── */
.connection-warning {
  background: #fff8e1;
  border: 1px solid #ffecb3;
  border-radius: 8px;
  padding: 1.5rem;
  text-align: center;
}
.connection-warning p {
  margin-bottom: 1rem;
  color: #795548;
}
.btn-connect {
  background: #1565c0;
  color: #fff;
  border: none;
  padding: 0.7rem 1.6rem;
  border-radius: 6px;
  cursor: pointer;
  font-size: 1rem;
}
.btn-connect:hover:not(:disabled) { background: #0d47a1; }
.btn-connect:disabled { opacity: 0.6; cursor: not-allowed; }

/* ─── Connected bar ───────────────────────────────────────────────────────────── */
.connected-bar {
  display: flex;
  align-items: center;
  gap: 1rem;
  background: #e8f5e9;
  border-radius: 8px;
  padding: 0.75rem 1rem;
  margin-bottom: 1.5rem;
  flex-wrap: wrap;
}
.wallet-address {
  font-family: monospace;
  font-size: 0.85rem;
  flex: 1;
}
.btn-disconnect {
  background: transparent;
  border: 1px solid #e53935;
  color: #e53935;
  padding: 0.35rem 0.9rem;
  border-radius: 6px;
  cursor: pointer;
  font-size: 0.85rem;
}
.btn-disconnect:hover { background: #ffebee; }

/* ─── Cards ───────────────────────────────────────────────────────────────────── */
.section-card {
  background: #fff;
  border: 1px solid #e0e0e0;
  border-radius: 10px;
  padding: 1.5rem;
  margin-bottom: 1.5rem;
  box-shadow: 0 1px 4px rgba(0,0,0,0.06);
}
.section-card h2 {
  font-size: 1.1rem;
  font-weight: 600;
  margin-bottom: 0.5rem;
}
.section-danger {
  border-color: #ef9a9a;
  background: #fff8f8;
}
.description {
  color: #666;
  font-size: 0.9rem;
  margin-bottom: 1rem;
}

/* ─── State panel ─────────────────────────────────────────────────────────────── */
.state-panel { background: #f5f7fa; }
.state-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.75rem;
}
.state-item { display: flex; flex-direction: column; gap: 0.25rem; }
.full-width { grid-column: 1 / -1; }
.state-label { font-size: 0.78rem; color: #888; text-transform: uppercase; letter-spacing: 0.05em; }
.state-value { font-size: 0.95rem; font-weight: 500; }
.loading-inline { color: #888; font-size: 0.9rem; }

/* ─── Badges ──────────────────────────────────────────────────────────────────── */
.badge {
  display: inline-block;
  padding: 0.2rem 0.6rem;
  border-radius: 4px;
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.05em;
}
.badge-success { background: #e8f5e9; color: #2e7d32; }
.badge-danger  { background: #ffebee; color: #c62828; }
.badge-warning { background: #fff8e1; color: #f57f17; }

.proposal-badge {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.proposal-detail { font-size: 0.82rem; color: #555; }

/* ─── Address list ────────────────────────────────────────────────────────────── */
.address-list {
  list-style: none;
  padding: 0;
  margin: 0.25rem 0 0;
}
.address-item, .address-list li {
  font-family: monospace;
  font-size: 0.8rem;
  color: #444;
  padding: 0.15rem 0;
  word-break: break-all;
}
.address-me { color: #1565c0; font-weight: 600; }

/* ─── Proposal box ────────────────────────────────────────────────────────────── */
.proposal-box {
  background: #fffde7;
  border: 1px solid #fff176;
  border-radius: 8px;
  padding: 1rem;
}
.proposal-box h3 { font-size: 1rem; margin-bottom: 0.5rem; }
.proposal-box p { font-size: 0.88rem; margin: 0.2rem 0; }
.proposal-actions {
  display: flex;
  gap: 0.75rem;
  margin-top: 1rem;
  flex-wrap: wrap;
  align-items: center;
}
.already-approved { font-size: 0.85rem; color: #888; font-style: italic; }

/* ─── Tabs ────────────────────────────────────────────────────────────────────── */
.tab-bar {
  display: flex;
  gap: 0.5rem;
  margin-bottom: 1rem;
}
.tab, .tab-active {
  padding: 0.4rem 1rem;
  border-radius: 6px;
  border: 1px solid #bdbdbd;
  cursor: pointer;
  font-size: 0.9rem;
  background: #f5f5f5;
  color: #444;
  transition: background 0.15s;
}
.tab-active {
  background: #1565c0;
  color: #fff;
  border-color: #1565c0;
}
.tab:hover:not(.tab-active) { background: #e3f2fd; }

/* ─── Forms ───────────────────────────────────────────────────────────────────── */
.operation-form { display: flex; flex-direction: column; gap: 1rem; }
.form-group { display: flex; flex-direction: column; gap: 0.35rem; }
.form-group label { font-size: 0.88rem; font-weight: 500; color: #444; }
.input-field {
  padding: 0.55rem 0.75rem;
  border: 1px solid #bdbdbd;
  border-radius: 6px;
  font-size: 0.95rem;
  width: 100%;
  box-sizing: border-box;
  transition: border-color 0.15s;
}
.input-field:focus { outline: none; border-color: #1565c0; }
.input-field:disabled { background: #f5f5f5; color: #9e9e9e; }
.hint { font-size: 0.78rem; color: #888; }
.hint-error { color: #c62828; }

/* ─── Key / WASM review ───────────────────────────────────────────────────────── */
.key-review {
  background: #fafafa;
  border: 1px solid #e0e0e0;
  border-radius: 8px;
  padding: 0.9rem 1rem;
  margin: 0.75rem 0;
}
.key-review h4 {
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #666;
  margin-bottom: 0.5rem;
}
.key-review-value {
  font-family: monospace;
  font-size: 0.9rem;
  word-break: break-all;
  margin-bottom: 0.6rem;
}
.key-review-meta {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 0.25rem 1rem;
  margin-bottom: 0.5rem;
}
.key-review-meta dt { color: #666; font-size: 0.82rem; }
.key-review-meta dd { font-size: 0.82rem; margin: 0; word-break: break-all; }

.execution-readiness {
  font-size: 0.82rem;
  color: #555;
  margin-top: 0.5rem;
}

/* ─── Compliance registry status ─────────────────────────────────────────────── */
.registry-status-block {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  margin-bottom: 1rem;
}

/* ─── Buttons ─────────────────────────────────────────────────────────────────── */
.btn-primary {
  background: #1565c0;
  color: #fff;
  border: none;
  padding: 0.6rem 1.4rem;
  border-radius: 6px;
  cursor: pointer;
  font-size: 0.95rem;
  font-weight: 500;
  align-self: flex-start;
}
.btn-primary:hover:not(:disabled) { background: #0d47a1; }
.btn-primary:disabled { opacity: 0.55; cursor: not-allowed; }

.btn-secondary {
  background: #fff;
  color: #1565c0;
  border: 1px solid #1565c0;
  padding: 0.6rem 1.4rem;
  border-radius: 6px;
  cursor: pointer;
  font-size: 0.95rem;
  align-self: flex-start;
}
.btn-secondary:hover:not(:disabled) { background: #e3f2fd; }
.btn-secondary:disabled { opacity: 0.55; cursor: not-allowed; }

.btn-danger {
  background: #c62828;
  color: #fff;
  border: none;
  padding: 0.6rem 1.6rem;
  border-radius: 6px;
  cursor: pointer;
  font-size: 0.95rem;
  font-weight: 600;
}
.btn-danger:hover:not(:disabled) { background: #b71c1c; }
.btn-danger:disabled { opacity: 0.55; cursor: not-allowed; }

/* ─── Messages ────────────────────────────────────────────────────────────────── */
.message {
  padding: 0.75rem 1rem;
  border-radius: 6px;
  margin-bottom: 1rem;
  font-size: 0.9rem;
  white-space: pre-line;
}
.message.success { background: #e8f5e9; color: #2e7d32; border: 1px solid #a5d6a7; }
.message.error   { background: #ffebee; color: #c62828; border: 1px solid #ef9a9a; }
.message.warning { background: #fff8e1; color: #f57f17; border: 1px solid #ffe082; }

/* ─── Loading overlay ─────────────────────────────────────────────────────────── */
.loading-overlay {
  position: fixed;
  inset: 0;
  background: rgba(0,0,0,0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1000;
}
.loading-modal {
  background: #fff;
  border-radius: 12px;
  padding: 2rem 3rem;
  text-align: center;
  max-width: 380px;
  width: 90%;
}
.loading-modal h3 { margin: 1rem 0 0.5rem; font-size: 1.1rem; }
.loading-modal p  { color: #666; font-size: 0.88rem; }
.spinner {
  width: 40px;
  height: 40px;
  border: 4px solid #e0e0e0;
  border-top-color: #1565c0;
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
  margin: 0 auto;
}
@keyframes spin { to { transform: rotate(360deg); } }

/* ─── code ────────────────────────────────────────────────────────────────────── */
code {
  font-family: monospace;
  font-size: 0.82rem;
  background: #f5f5f5;
  padding: 0.1rem 0.3rem;
  border-radius: 3px;
  word-break: break-all;
}
</style>

<template>
  <Menu/>
  <div class="content_menu">

    <div class="governance-header">
      <div>
        <h5 class="governance-title">{{ investName }}</h5>
        <div v-if="contractId" class="governance-contract">
          <span class="governance-label">Contract</span>
          <span class="governance-address">{{ contractId }}</span>
        </div>
        <div v-else-if="isLoaded" class="governance-contract">
          <span class="governance-label">Contract</span>
          <span class="governance-address">not deployed</span>
        </div>
      </div>
      <router-link
        :to="'/InvestProjectsDetail/debt/' + investId"
        class="btn-secondary governance-back"
      >Back to project</router-link>
    </div>

    <div v-if="!isLoaded" class="governance-message">
      <div class="progress"><div class="indeterminate"></div></div>
      <p>Loading project...</p>
    </div>

    <div v-else-if="loadError" class="governance-message governance-error">
      <p>{{ loadError }}</p>
    </div>

    <div v-else-if="!contractId" class="governance-message">
      <p>This project has no LunarXY contract deployed yet, so there is no governance console to open.</p>
      <p class="governance-hint">Deploy the contract and record its address on the project before using governance.</p>
    </div>

    <LunarxyAdminGovernance v-else :key="contractId" :contractId="contractId"></LunarxyAdminGovernance>

  </div>
</template>


<script lang="ts">

import { Options, Vue } from 'vue-class-component';
import InvestServices from "@/services/InvestServices";
import LunarxyAdminGovernance from "@/components/LunarxyAdminGovernance.vue";
import Menu from "@/components/Menu.vue";
import {DEPLOY_STATUS_DEPLOYED} from "@/const";

@Options({
  components: {
    Menu,
    LunarxyAdminGovernance,
  },
})
export default class GovernorView extends Vue {
  investId = ''
  investName = ''
  contractId = ''
  isLoaded = false
  loadError = ''

  mounted () {
    this.investId = (this.$route.params.investId ?? '').toString()
    this.loadInvest()
  }

  loadInvest () {
    if (!this.investId) {
      this.loadError = 'No project selected.'
      this.isLoaded = true
      return
    }
    InvestServices.getInvestProject(this.investId, false, false)
      .then(response => {
        const invest = response.data
        this.investName = invest.name ?? ''
        // Only a deployed project has a contract that governance can talk to.
        this.contractId = invest.deploy_state === DEPLOY_STATUS_DEPLOYED
          ? (invest.contract_address ?? '')
          : ''
      })
      .catch(() => {
        this.loadError = 'Project ' + this.investId + ' was not found.'
      })
      .finally(() => {
        this.isLoaded = true
      })
  }
}

</script>

<style>
.governance-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  margin-bottom: 1.5rem;
  padding-bottom: 1rem;
  border-bottom: 2px solid #e0e0e0;
}
.governance-title {
  margin: 0 0 0.35rem 0;
  font-size: 1.4rem;
  font-weight: 500;
}
.governance-contract {
  font-size: 0.85rem;
  color: #555;
}
.governance-label {
  font-weight: 600;
  margin-right: 0.4rem;
}
.governance-address {
  font-family: monospace;
  word-break: break-all;
}
.governance-back {
  white-space: nowrap;
}
.governance-message {
  padding: 1.25rem 0;
}
.governance-hint {
  color: #777;
  font-size: 0.9rem;
}
.governance-error {
  color: #b00020;
}
</style>

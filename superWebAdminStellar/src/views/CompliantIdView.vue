<template>
  <Menu/>
  <div class="content_menu">

    <div class="governance-header">
      <div>
        <h5 class="governance-title">Compliant-ID Registry</h5>
        <div class="governance-contract">
          <span>Global registry, shared by every project.</span>
        </div>
      </div>
    </div>

    <CompliantIdAdminGovernance></CompliantIdAdminGovernance>

  </div>
</template>


<script lang="ts">

import { Options, Vue } from 'vue-class-component';
import CompliantIdAdminGovernance from "@/components/CompliantIdAdminGovernance.vue";
import Menu from "@/components/Menu.vue";

@Options({
  components: {
    Menu,
    CompliantIdAdminGovernance,
  },
})
export default class CompliantIdView extends Vue {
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
</style>

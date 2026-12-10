<template>
  <div class="col s12 padding-0 padding-0" style="display: block">
    <div class="card padding-7 pt-2 pb-2 mt-0">
      <div class="row">
        <div class="input-field col s12">
          <input id="wallet_address" :value="wallet_address" type="text" readonly>
          <label for="wallet_address" class="active">{{ $t('views.Wallet vinculada') }}</label>
        </div>
      </div>
      <p v-if="!wallet_address" class="mt-0 mb-2">{{ $t('views.Esta cuenta no tiene una wallet vinculada') }}</p>
    </div>
  </div>
</template>
<script lang="ts">
import {Options, Vue} from 'vue-class-component';

@Options({
  props: {
    data_item: Object
  }
})
export default class ProfileWallet extends Vue {
  data_item

  /**
   * Administrators cannot bind or change an investor wallet: the retired
   * `PUT /users/wallet/{user_id}` answers 410 and binding is signature-only
   * (`POST /v1/private/wallet/binding`). The panel only displays it.
   */
  get wallet_address(): string {
    return this.data_item?.wallet_address || ''
  }
}
</script>

<template>
  <div class="col s12 padding-0 padding-0" style="display: block">
    <div class="card padding-7 pt-2 pb-2 mt-0">
      <div class="row">
        <div class="col s12 text-center">
          <h5>{{ $t('views.Wallet') }}</h5>
        </div>
      </div>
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
    data_item: Object,
    is_kyc: Boolean
  }
})
export default class ProfileWallet extends Vue {
  data_item
  is_kyc

  /**
   * A wallet is bound through a signed challenge (`POST /v1/private/wallet/binding`).
   * It is displayed read-only here: changing it without proof of ownership is
   * refused by the API, so this panel never writes it.
   */
  get wallet_address(): string {
    return this.data_item?.wallet_address || ''
  }
}
</script>

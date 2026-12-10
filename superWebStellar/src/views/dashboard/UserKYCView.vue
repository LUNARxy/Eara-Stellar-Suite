<template>
  <MenuUser />
  <div class="content_menu">

    <div class="col s12 text-center padding-3 pt-0">
          <h4 class="col s12 mt-0">{{ $t('views.Proceso de identificación') }}</h4>
          <p class="col s12 m10 offset-m1">{{ $t('views.Bienvenido a white_label Investing_') }}</p>
    </div>
    <div v-if="data_item.kyc_valid != 0" class="col s12">
      <div class="card">
        <div class="row card-content">
          <ProfileKYC v-if="loaded" :data_item="data_item" :show_button_process="false"/>
        </div>
      </div>
    </div>


    <!-- Stellar: loading while auto-checking wallet connection -->
    <div v-if="stellar_checking" class="col s12">
      <div class="card">
        <div class="card-content text-center">
          <div class="progress"><div class="indeterminate"></div></div>
          <p>{{ $t('views.Comprobando conexión de wallet') }}</p>
        </div>
      </div>
    </div>

    <!-- Wallet binding: the account has no wallet yet, so the only action is to
         prove ownership of one with a signed challenge. -->
    <div v-if="!stellar_checking && !bound_wallet" class="col s12">
      <div class="card">
        <div class="card-content text-center">
          <p>{{ $t('views.Tu cuenta no tiene una wallet vinculada_') }}</p>
          <p v-if="connected_wallet" class="mb-2">{{ $t('views.Wallet conectada_') }}: {{ connected_wallet }}</p>
          <p class="mb-3">{{ $t('views.Vincula tu wallet firmando un mensaje con Freighter_') }}</p>
          <div v-if="binding" class="progress"><div class="indeterminate"></div></div>
          <button class="btn-primary" :disabled="binding" @click="bindWallet">
            {{ $t('views.Vincular wallet') }}
          </button>
        </div>
      </div>
    </div>

    <!-- Wallet linked to the account: read-only. Changing it requires a signed
         challenge handled by the binding flow, never a plain wallet write. -->
    <div v-if="!stellar_checking && bound_wallet" class="col s12">
      <div class="card">
        <div class="card-content">
          <h5 class="text-center">{{ $t('views.Wallet vinculada') }}</h5>
          <div class="input-field col s12">
            <input id="bound_wallet_address" :value="bound_wallet" type="text" readonly>
            <label for="bound_wallet_address" class="active">{{ $t('views.Dirección de la wallet') }}</label>
          </div>
        </div>
      </div>
    </div>

    <div v-if="bound_wallet" class="row">
      <div class="col s12">

        <div class="col s12 card">
          <div class="card-content">
            <div id="multi-step-form-container" class="mt-1">
              <ul class="form-stepper form-stepper-horizontal text-center mx-auto pl-0 mb-0">
                <!-- Step 1 -->
                <li class="form-stepper-active text-center form-stepper-list btn-navigate-form-step" step="1" step_number="1">
                  <a class="mx-2" style="cursor: initial;">
                    <span class="form-stepper-circle"><span>1</span></span>
                    <div class="label">{{ $t('views.Datos personales') }}</div>
                  </a>
                </li>
                <!-- Step 2 -->
                <li class="form-stepper-unfinished text-center form-stepper-list btn-navigate-form-step" step="2" step_number="2">
                  <a class="mx-2" style="cursor: initial;">
                    <span class="form-stepper-circle text-muted"><span>2</span></span>
                    <div class="label text-muted">{{ $t('views.Documentos') }}</div>
                  </a>
                </li>
              </ul>
            </div>
          </div>
        </div>

        <div id="step-1" class="form-step">
          <ProfilePersonalData v-if="loaded" :data_item="data_item" :is_kyc="true"/>
        </div>
        <div id="step-2" class="form-step">
          <ProfileDocuments v-if="loaded" :data_item="data_item" :is_kyc="true" :on_saved="onDocumentsSaved"/>
        </div>

      </div>
    </div>

    <Footer />
  </div>
</template>


<script lang="ts">

import { Options, Vue } from 'vue-class-component';
import M from "materialize-css";
import UserServices from "@/services/UserServices";
import {
  navigateToFormStep,
  showAlert,
  showAlertError,
  initStepper,
} from "@/functions";
import Editor from "@tinymce/tinymce-vue";
import MenuUser from "@/components/dashboard/MenuUser.vue";
import store from "@/store";
import { logger } from "@/services/logger";
import {Locales} from "@/locales/locales";
import Footer from "@/components/Footer.vue";

import ProfileKYC from "@/components/ProfileKYC.vue";
import ProfilePersonalData from "@/components/ProfilePersonalData.vue";
import ProfileDocuments from "@/components/ProfileDocuments.vue";
import {
  stellarService,
  WalletSignCancelledError,
  WalletSignerMismatchError,
} from "@/services/stellar/StellarService";
import ContractDataService from "@/services/ContractDataService";
import { isApiError } from "@/services/apiError";


@Options({
  components: {
    ProfileDocuments,
    ProfilePersonalData,
    ProfileKYC,
    Footer,
    MenuUser,
    Editor
  },
})
export default class UserKYCView extends Vue {

  loaded = false
  stellar_checking = false
  connected_wallet = ''
  binding = false
  _isMounted = false
  // eslint-disable-next-line
  data_item: any = {}

  /** Wallet currently bound to the account (`users.wallet_address`). */
  get bound_wallet(): string {
    return this.data_item?.wallet_address || ''
  }

  async mounted() {
    this._isMounted = true
    M.AutoInit();
    this.stellar_checking = true
    try {
      await this.getUserData()
      if (this.bound_wallet && this._isMounted) {
        await this.$nextTick()
        await this.$nextTick()
        initStepper()
        navigateToFormStep(1)
      }
      await stellarService.initialize()
      const existing = await stellarService.checkWalletConnection()
      if (existing?.address) {
        this.connected_wallet = existing.address
        await this.checkWalletCompliance(existing.address)
      }
    } catch (error) {
      logger.debug('user_kyc.wallet_check.failed', error)
    } finally {
      this.stellar_checking = false
    }
  }

  beforeUnmount() {
    this._isMounted = false
  }

  /**
   * Bind the account's wallet with a signed challenge:
   * connect Freighter when needed, request the canonical message, sign it with
   * the wallet, submit the proof and refresh the account state.
   *
   * Nothing is written before the backend verifies the signature; a wallet is
   * never sent as plain data.
   */
  async bindWallet() {
    if (this.binding) {
      return
    }
    this.binding = true
    try {
      await stellarService.initialize()

      let address = this.connected_wallet
      if (!address) {
        try {
          const connection = await stellarService.connectWallet()
          address = connection?.address || ''
        } catch (connectError) {
          logger.debug('wallet.binding.connect_failed', connectError)
          showAlert(
            this.$t('views.Vinculación cancelada'),
            this.$t('views.No se ha podido conectar con tu wallet_'),
            false
          )
          return
        }
        if (!address) {
          return
        }
        this.connected_wallet = address
      }

      const challenge = (await UserServices.requestWalletBindingChallenge(address)).data
      const signature = await stellarService.signWalletBindingMessage(challenge.message, address)
      const result = (await UserServices.bindWallet({
        wallet: challenge.wallet,
        nonce: challenge.nonce,
        issued_at: challenge.issued_at,
        expires_at: challenge.expires_at,
        signature: signature,
      })).data

      this.data_item.wallet_address = result?.wallet || challenge.wallet
      this.data_item.kyc_valid = result?.kyc_valid ?? 0
      showAlert(
        this.$t('views.Wallet vinculada'),
        this.$t('views.Wallet vinculada correctamente_', {wallet: this.data_item.wallet_address}),
        false,
        // Binding revokes the account's sessions and bumps `token_version`, so
        // the access token in memory is stale: reloading restarts the session
        // with the new wallet and asks for a fresh sign-in if needed.
        () => window.location.reload()
      )
    } catch (error) {
      this.handleBindingError(error)
    } finally {
      this.binding = false
    }
  }

  /** Map a binding failure to an actionable message; never a fatal error. */
  handleBindingError(error: unknown) {
    if (error instanceof WalletSignCancelledError) {
      showAlert(
        this.$t('views.Vinculación cancelada'),
        this.$t('views.Has cancelado la firma en tu wallet_'),
        false
      )
      return
    }
    if (error instanceof WalletSignerMismatchError) {
      showAlert(
        this.$t('views.Vinculación no completada'),
        this.$t('views.La wallet que ha firmado no es la conectada_'),
        false
      )
      return
    }

    if (!isApiError(error)) {
      // A wallet/SDK error that never reached the API (empty challenge, SDK
      // failure): report it without pretending the server is down.
      logger.error('wallet.binding.failed', error)
      showAlert(
        this.$t('views.Vinculación no completada'),
        (error instanceof Error && error.message) || this.$t('server.Se ha producido un error inesperado'),
        false
      )
      return
    }

    const apiError = error
    const status = apiError.status
    const errorCode = apiError.error_code || ''

    if (apiError.kind === 'network' || apiError.kind === 'timeout') {
      showAlert(
        this.$t('views.Servicio no disponible'),
        this.$t('views.No se ha podido contactar con el servidor_ Inténtalo de nuevo_'),
        false
      )
      return
    }
    if (status === 409 && (errorCode === 'wallet_is_already_bound_to_another_account' ||
        /already bound/i.test(apiError.message))) {
      showAlert(
        this.$t('views.Vinculación no completada'),
        this.$t('views.Esta wallet ya está vinculada a otra cuenta_'),
        false
      )
      return
    }
    if (status === 409) {
      showAlert(
        this.$t('views.Vinculación no completada'),
        this.$t('views.El desafío ha caducado o ya se ha usado_ Vuelve a intentarlo_'),
        false
      )
      return
    }
    if (status === 422 && errorCode === 'invalid_signature') {
      showAlert(
        this.$t('views.Firma no válida'),
        this.$t('views.La firma no es válida_ Vuelve a intentarlo_'),
        false
      )
      return
    }
    if (status === 422) {
      showAlert(
        this.$t('views.Vinculación no completada'),
        this.$t('views.No se ha podido validar la wallet_'),
        false
      )
      return
    }
    if (status === 503) {
      showAlert(
        this.$t('views.Servicio no disponible'),
        this.$t('views.El servicio de vinculación no está disponible en este momento_'),
        false
      )
      return
    }

    logger.error('wallet.binding.failed', apiError)
    showAlert(
      this.$t('views.Vinculación no completada'),
      apiError.message || this.$t('server.Se ha producido un error inesperado'),
      false
    )
  }

  /**
   * When the connected wallet is the one bound to the account, check whether it
   * is already a trusted issuer in the CompliantId registry and redirect to the
   * profile when it is. A wallet that differs from the bound one is never used:
   * the account can only own the wallet it proved with a signed challenge.
   */
  async checkWalletCompliance(address: string) {
    if (!this.bound_wallet || this.bound_wallet !== address) {
      return
    }
    try {
      const response = await ContractDataService.isCompliantStellar(address)
      if (response.data.is_compliant) {
        showAlert(
          this.$t('views.Wallet verificada'),
          this.$t('views.Tu wallet ya está verificada como emisor de confianza'),
          false,
          () => this.$router.push('/userDetail')
        )
      }
    } catch (error) {
      logger.error('stellar.compliance_check.failed', error)
      showAlertError(error, this)
    }
  }

  onDocumentsSaved() {
    this.$router.push('/userDetail')
  }

  getUserData() {
    return UserServices.getUserData()
        .then(response => {
          this.data_item = response.data
          this.loaded = true

          if (this.data_item.kyc_valid == 1 || this.data_item.kyc_valid == 2) {
            this.$router.push('/userDetail')
            return
          }

          if (store.getters.getLocale == Locales.EN) {
            this.data_item.kyc_no_valid_reason = this.data_item.kyc_no_valid_reason_EN
          }
        })
        .catch(error => {
          showAlertError(error, this)
        });
  }
}
</script>
<style>


.image-upload>input {
  display: none;
  position: relative;
  cursor: pointer;
}
.image-upload:hover .edit, .image-upload:hover .edit_profile {
  display: block;
}

.edit {
  padding-top: 7px;
  padding-right: 7px;
  position: absolute;
  right: 0;
  top: 0;
  display: none;
}
.edit_profile {
  padding-top: 7px;
  padding-right: 7px;
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  display: none;
}


</style>
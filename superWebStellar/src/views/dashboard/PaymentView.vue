<template>
  <Header v-if="!isLoggedIn"/>

  <MenuUser v-if="isLoggedIn"/>


  <div class="content_menu">

    <div class="row">
      <div class="col s12 m4">
        <div class="card col s12" style="padding: 10px!important;">
          <img class="border-radius-15 responsive-img" :src="data_item.file">
          <div class="row mt-5">

            <div class="col s12 mt-2">
              <div class="col s6">
                <div class="div_icono_texto">
                  <i class="material-icons primary-color mr-2" style="font-size: 0.8rem">lens</i><span class="black-text">{{ $t('views.Objetivo') }}</span>
                </div>
              </div>
              <div class="col s6 text-right">
                <span id="value_round">{{ myFormatNumber(data_item.value_round)}}{{VUE_APP_WHITE_LABEL_CURRENCY}}</span>
              </div>
            </div>
            <div class="col s12 mt-2">
              <div class="col s6">
                <div class="div_icono_texto">
                  <i class="material-icons primary-color mr-2" style="font-size: 0.8rem">lens</i><span class="black-text">{{ $t('views.Cantidad disponible') }}</span>
                </div>
              </div>
              <div class="col s6 text-right">
                  <span id="remaining_tokens_value">
                    <span v-if="data_item.phase === 'all'">0{{VUE_APP_WHITE_LABEL_CURRENCY}}</span>
                    <span v-if="data_item.phase !== 'all'">{{ data_item.remaining_tokens_value_txt }}{{VUE_APP_WHITE_LABEL_CURRENCY}}</span>
                  </span>
              </div>
            </div>


            <div v-if="data_item.contract_address != null" class="col s12 mt-2">
              <div class="col s12">
                <div class="div_icono_texto">
                  <i class="material-icons primary-color mr-2" style="font-size: 0.8rem">lens</i><span class="black-text">{{ $t('views.Dirección del contrato') }}</span>
                </div>
              </div>
              <div class="col s12 text-right">
                <span>{{ data_item.contract_address }}</span>
              </div>
            </div>
            <div v-if="data_item.location != null" class="col s12 mt-2">
              <div class="col s12">
                <div class="div_icono_texto">
                  <i class="material-icons primary-color mr-2" style="font-size: 0.8rem">lens</i><span class="black-text">{{ $t('views.Dirección') }}</span>
                </div>
              </div>
              <div class="col s12 text-right">
                <span>{{ data_item.location }}</span>
              </div>
            </div>
          </div>
        </div>

      </div>

      <div class="col s12 m8">
        <div class="card" style="padding: 10px;">
          <div class="col s12 border-radius-15 pb-10" :style="{backgroundImage: 'url(' + data_item.file_top + ')', backgroundSize: 'cover', backgroundRepeat: 'no-repeat'}">
            <div class="col s12 text-center pt-3" style="text-shadow: 1px 1px 10px #000000;">
              <h4 class="white-text invest-detail-name">{{ data_item.name }}</h4>
              <p class="col s12 padding-3 pt-0 white-text">{{ data_item.title }}</p>
            </div>
          </div>

          <div class="row">
            <div class="col s12 padding-3 mt-3 mb-0">

              <div class="text-center">
                <h5>{{ $t('views.Compra de tokens del proyecto') }}</h5>
                <p>{{ $t('views.Número de tokens a comprar') }} ({{ $t('views.Entre {min} y {max}', { min: myFormatNumber(data_item.num_tokens_min_to_buy), max: myFormatNumber(data_item.num_tokens_max_to_buy) }) }}):</p>
                <div class="col s12">
                  <button type="button" class="btn-secondary mr-2" @click="changePrice(-1)">
                    <span type="button" style="padding: 8px 14px;">
                      <i class="material-icons">remove</i>
                    </span>
                  </button>
                  <input type="text" id="num_tokens" name="num_tokens" v-model="data_form.num_tokens" @change="calculatePrice()" required style="width: 80px;text-align: center; ">
                  <button type="button" class="btn-secondary ml-2" @click="changePrice(1)">
                    <span type="button" style="padding: 8px 14px;">
                      <i class="material-icons">add</i>
                    </span>
                  </button>
                </div>
                <p class="col s12 mt-3">{{ $t('views.Precio del token') }}: {{myFormatNumber(data_item.price_token)}}{{VUE_APP_WHITE_LABEL_CURRENCY}}</p>

                <h6 class="col s12 bold mb-4 mt-3">{{ $t('views.Importe de la inversión') }}: {{myFormatNumber(invest_price)}}{{VUE_APP_WHITE_LABEL_CURRENCY}}</h6>

                <div v-if="loading" class="progress">
                  <div class="indeterminate"></div>
                </div>


              </div>




            </div>
          </div>
        </div>

        <div v-if="!buy_ok" class="card padding-10px">
          <div class="row margin-0">
            <div class="col s12 margin-0 padding-0">
              <ul id="tabs" class="tabs">
                <li class="tab"><a href="#tab_buy_crypto"  >{{ $t('views.PAGO CRYPTO') }}</a></li>
              </ul>
            </div>
          </div>
        </div>

        <div v-if="!buy_ok" class="card" style="padding: 20px;">
          <div class="row">
            <div class="input-field col s12 text-center">
              <div id="tab_buy_wallet" style="display: none">
                <div class="input-field col s12 text-center">
                  <p>{{ $t('views.Balance disponible en mi wallet virtual') }}: {{ myFormatNumber(balance) }}</p>
                  <p class="mt-3" v-if="balance >= (this.data_item.price_token * this.data_form.num_tokens)">{{ $t('views.Para realizar la compra de los tokens a través de este método de pago deberás pulsar el siguiente botón para invertir con los fondos de tu Wallet virtual') }}</p>
                  <p class="mt-3" v-if="balance < (this.data_item.price_token * this.data_form.num_tokens)">{{ $t('views.El balance de tu Wallet virtual es inferior a la cantidad que deseas invertir Puedes cargar tu Wallet virtual o elegir otro método de pago para realizar la operación')}}</p>
                  <button v-if="!is_contract_signed || balance >= (this.data_item.price_token * this.data_form.num_tokens)" :disabled="loading" @click="buyTokensAlert('virtual')" class="btn-primary mt-3">{{ $t('views.Comprar tokens') }}</button>
                </div>
              </div>

              <div id="tab_buy_crypto" style="display: none">
                <!-- Stellar payment UI -->
                <div>
                  <p class="mb-5">{{ $t('views.Para realizar la compra de tokens a través de Stellar deberás conectar tu wallet Freighter y confirmar la transacción') }}</p>
                  <p class="mb-5 small">{{ $t('views.El importe en {token} se calcula al crear la orden con el precio de mercado del momento', { token: token_selected }) }}</p>
                </div>

                <button :disabled="loading || data_item.contract_address == null" @click="buyTokensAlert('crypto')" class="btn-primary mt-3">{{ $t('views.Realizar pago') }}</button>
                <p v-if="data_item.contract_address == null" class="mt-3">{{ $t('views.El proyecto todavía no tiene un contrato desplegado en Stellar, así que el pago crypto no está disponible') }}</p>
              </div>
            </div>
          </div>
        </div>

        <div v-if="purchase_state !== 'idle'" class="card" style="padding: 16px;">
          <h6 class="bold">{{ $t('views.Estado de la compra') }}: {{ purchase_state_label }}</h6>
          <p v-if="purchase_message">{{ purchase_message }}</p>
          <p v-if="purchase_total" class="small">{{ $t('views.Importe a pagar') }}: <strong>{{ purchase_total }}</strong></p>
          <p v-if="purchase_order_id" class="small" style="word-break: break-all;">order_id: {{ purchase_order_id }}</p>
          <p v-if="purchase_tx_hash" class="small" style="word-break: break-all;">tx_hash: {{ purchase_tx_hash }}</p>
        </div>

      </div>
    </div>




    <Footer />

  </div>

</template>


<script lang="ts">
import { Options, Vue } from 'vue-class-component';
import Header from "@/components/Header.vue"
import Footer from "@/components/Footer.vue";

import store from "@/store";
import MenuUser from "@/components/dashboard/MenuUser.vue";
import InvestServices from "@/services/InvestServices";
import UserServices from "@/services/UserServices";
import {
  checkKYCValid,
  formatDateFromServer,
  formatNumber,
  showAlert,
  showAlertError, showAlertKYC,
} from "@/functions";
import {Locales} from "@/locales/locales";
import {PUBLIC_URL} from "@/services/Http-common";
import { logger } from "@/services/logger";

import ContractDataService from "@/services/ContractDataService";
import { stellarService } from "@/services/stellar/StellarService";
import { stellarConfig } from "@/services/stellar/StellarConfig";
import {
  assertSignatureMatchesOrder,
  MintAuthorizationError,
  networkNameFromPassphrase,
} from "@/services/stellar/purchaseAuthorization";
import {
  formatMinorUnits,
  InsufficientPaymentBalanceError,
  StellarSimulationError,
  type SimulationFailure,
} from "@/services/stellar/paymentDiagnostics";
import {
  completePurchase,
  PurchaseFailedError,
  PurchaseTimeoutError,
} from "@/services/purchaseConfirmation";
import {
  defaultTokenAmount,
  validateTicket,
  type PurchaseIssue,
} from "@/services/purchaseForm";
import type { StellarSignatureResponse } from "@/services/stellar/StellarTypes";
import JQuery from "jquery";

/**
 * A wallet extension can stop answering — no extension installed, Freighter
 * locked, or the approval popup never shown. Waiting on it forever leaves the
 * buy button disabled with no message, which is exactly the "nothing happens"
 * the flow must never produce again. Bound the connection attempt instead.
 */
const WALLET_TIMEOUT_MS = 20000
const WALLET_TIMEOUT_CODE = 'wallet-connect-timeout'

function withTimeout<T>(work: Promise<T>, ms: number, code: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error(code)), ms)
    work.then(
        (value) => { window.clearTimeout(timer); resolve(value) },
        (error) => { window.clearTimeout(timer); reject(error) },
    )
  })
}


@Options({
  components: {
    MenuUser,
    Header,
    Footer,
  },
})
export default class PaymentView extends Vue {
  VUE_APP_WHITE_LABEL_CURRENCY = '$'

  invest_id
  isLoggedIn = store.getters.isLoggedIn

  kyc_valid = 1
  kyc_no_valid_reason = ''


  buy_ok = false

  // Visible purchase lifecycle: submission is never reported as confirmation.
  purchase_state: 'idle' | 'pending' | 'confirmed' | 'failed' = 'idle'
  purchase_message = ''
  purchase_tx_hash = ''
  purchase_order_id = ''
  /** Exact amount the order charges, in payment-token units (`"887.2405900 XLM"`). */
  purchase_total = ''

  // eslint-disable-next-line
  data_item: any = {}

  data_form = {"invest_id":0, "num_tokens":0, "payment_method": "", "signature_documents_id": 0}
  loading = false
  invest_price = 0
  remaining_tokens = 0
  // No stored signature gates a purchase any more: the crypto flow is
  // authorized by the order the backend signs. The flag that used to come from
  // the never-registered `getSignatureData` getter stays false.
  is_contract_signed = false
  signature_documents_id = 0

  balance = 0

  token_selected = ""
  token_data: any[] = []

  beforeMount () {
    this.invest_id = this.$route.params.id.toString()
    if (this.invest_id === undefined || this.invest_id == ""){
      this.$router.push('/')
    }
    if (!this.isLoggedIn){
      this.$router.push('/login/go_back')
    }
  }

  mounted(){
    checkKYCValid(this)
  }

  getData(){

    if (this.kyc_valid != 1){
      showAlertKYC()
      return;
    }

    this.loading = true

    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this

    InvestServices.getInvest(this.$route.params.slug.toString())
        .then(response => {
          this.loading = false

          this.data_item = response.data;
          //console.log(response.data)

          //para poder comprar el proyecto tiene que estar en el estado adecuado
          if ((this.data_item.has_white_list && this.data_item.preference_to_buy === this.data_item.phase) || !this.data_item.has_white_list) {
            this.remaining_tokens = this.data_item.remaining_tokens-this.data_item.waiting_tokens
            if (this.remaining_tokens <= 0) {
              showAlert(this.$t("views.Error al comprar tokens"), this.$t('views.Antes de que realizases la compra de los tokens, otro usuario ha comprado todos los tokens del proyecto'), false, function () {
                self.$router.push('/project/' + self.$route.params.slug.toString())
              })
            } else if (this.data_item.num_tokens_max_to_buy != null && this.data_item.num_tokens_max_to_buy <= 0) {
              showAlert(this.$t("views.Error al comprar tokens"), this.$t('server.Has supererado el máximo de inversión en el proyecto'), false, function () {
                self.$router.push('/project/' + self.$route.params.slug.toString())
              })
            } else {

              if (this.data_item.num_tokens_max_to_buy == null || this.data_item.num_tokens_max_to_buy > this.remaining_tokens) {
                this.data_item.num_tokens_max_to_buy = this.remaining_tokens
              }

              // The form opens at the minimum ticket of the phase. The old
              // default read `num_tokens` from a signed document that the
              // crypto flow does not create, so it was always 0 and every
              // click was rejected before anything happened.
              this.data_form.num_tokens = defaultTokenAmount({
                minimum: this.data_item.num_tokens_min_to_buy,
                maximum: this.data_item.num_tokens_max_to_buy,
                available: this.remaining_tokens,
              })
              this.calculatePrice()

              this.data_item.file = PUBLIC_URL + this.data_item.file
              this.data_item.file_top = PUBLIC_URL+this.data_item.file_top
              this.data_item.sold_tokens_value_txt = formatNumber(this.data_item.sold_tokens_value)

              if (store.getters.getLocale == Locales.EN){
                this.data_item.name = this.data_item.name_EN
                this.data_item.title = this.data_item.title_EN
                this.data_item.summary = this.data_item.summary_EN
                this.data_item.description = this.data_item.description_EN
                this.data_item.proposal_to_investors = this.data_item.proposal_to_investors_EN
                this.data_item.time_limit = this.data_item.time_limit_EN
              }
              this.data_item.num_tokens_txt = formatNumber(this.data_item.num_tokens)
              this.data_item.remaining_tokens_txt = formatNumber(this.data_item.remaining_tokens)
              this.data_item.remaining_tokens_value_txt = formatNumber(this.data_item.remaining_tokens*this.data_item.price_token)
              this.data_item.investors = formatNumber(this.data_item.investors)

              this.data_item.collected = (((this.data_item.sold_tokens_value))*100/this.data_item.value_round)
              if (isNaN(this.data_item.collected)) this.data_item.collected = 0

              this.data_item.date_start_round = formatDateFromServer(this.data_item.date_start_round, true)
              this.data_item.date_end_round = formatDateFromServer(this.data_item.date_end_round, true)
              if (this.data_item.date_end !== null) {
                this.data_item.date_end = formatDateFromServer(this.data_item.date_end, true)
              } else {
                this.data_item.date_end = null
              }

              this.desenfoque()
            }
          } else {
            //no esta en el estado correcto para poder comprar
            self.$router.push('/project/' + self.$route.params.slug.toString())
          }
        })
        .catch(error => {
          // Without this, a failed load left `loading` true forever and the buy
          // button stayed disabled: the click did nothing and said nothing.
          this.loading = false
          logger.error('payment.invest.load.failed', error)
          showAlertError(error, this)
        })


    UserServices.getUserWalletBalance()
        .then(response => {
          this.balance = response.data
        })

    // For Stellar, use the configured asset (XLM by default or custom token)
    this.token_data = []
    this.token_selected = stellarConfig.assetCode || "XLM"


    let tab = document.getElementById("tab_buy_crypto")
    if (tab != null) tab.style.display = 'block'

  }

  desenfoque(){
    //si esta marcado el check de poner borrosa la cuenta atrás
    if (this.data_item.hide_time_data){
      JQuery('#card_date_back').hide()
    }
    if (this.data_item.hide_date_start_round){
      this.data_item.date_start_round = "yyyy-mm-dd"
      JQuery('#date_start_round').addClass('desenfoque')
    }
    if (this.data_item.hide_date_end_round){
      this.data_item.date_end_round = "yyyy-mm-dd"
      JQuery('#date_end_round').addClass('desenfoque')
    }
    if (this.data_item.hide_profit_estimated_description){
      this.data_item.profit_estimated_description = "00000000"
      JQuery('#profit_estimated_description').addClass('desenfoque')
    }
    if (this.data_item.hide_value_round){
      this.data_item.value_round = "00000000"
      JQuery('#value_round').addClass('desenfoque')
    }
    if (this.data_item.hide_num_tokens){
      this.data_item.num_tokens = "00000000"
      JQuery('#num_tokens_txt').addClass('desenfoque')
      this.data_item.remaining_tokens_txt = "00000000"
      this.data_item.remaining_tokens_value_txt = "00000000"
      JQuery('#remaining_tokens').addClass('desenfoque')
      JQuery('#remaining_tokens_value').addClass('desenfoque')
    }
  }

  changePrice(add_or_subtraction){
    let val = parseInt(this.data_form.num_tokens?.toString())
    if (isNaN(val)) val = 1
    val += add_or_subtraction;
    if (val <= 0) val = 1
    this.data_form.num_tokens = val
    if (val < this.data_item.num_tokens_min_to_buy){
      val = this.data_item.num_tokens_min_to_buy
      this.data_form.num_tokens = this.data_item.num_tokens_min_to_buy
    }

    if (val > this.remaining_tokens){
      val = this.remaining_tokens
      this.data_form.num_tokens = this.remaining_tokens
    }

    if (this.data_item.num_tokens_max_to_buy != null) {
      if (val > this.data_item.num_tokens_max_to_buy) {
        val = this.data_item.num_tokens_max_to_buy
        this.data_form.num_tokens = this.data_item.num_tokens_max_to_buy
      }
    }

    this.invest_price = this.data_item.price_token * val
  }
  calculatePrice(){
    let val = parseInt(this.data_form.num_tokens?.toString())
    if (isNaN(val)) val = 0
    if (val < 0) val = 0

    if (val < this.data_item.num_tokens_min_to_buy){
      val = this.data_item.num_tokens_min_to_buy
      this.data_form.num_tokens = this.data_item.num_tokens_min_to_buy
    }

    if (val > this.remaining_tokens){
      val = this.remaining_tokens
      this.data_form.num_tokens = this.remaining_tokens
    }

    if (this.data_item.num_tokens_max_to_buy != null) {
      if (val > this.data_item.num_tokens_max_to_buy) {
        val = this.data_item.num_tokens_max_to_buy
        this.data_form.num_tokens = this.data_item.num_tokens_max_to_buy
      }
    }

    this.invest_price = this.data_item.price_token * val
  }

  /** Locale key describing the current purchase state for the status card. */
  get purchase_state_label(): string {
    switch (this.purchase_state) {
      case 'pending':
        return this.$t('views.Compra pendiente')
      case 'confirmed':
        return this.$t('views.Compra confirmada')
      case 'failed':
        return this.$t('views.Compra fallida')
      default:
        return ''
    }
  }

  /**
   * Requirement the purchase is missing, or `null` when it can be submitted.
   *
   * Every rejection is a code plus the limit that produced it: the click must
   * always end in either a request or a message that names the missing piece.
   */
  purchaseIssue(): PurchaseIssue | null {
    if (!this.data_item || this.data_item.id === undefined) {
      return { code: 'invest-not-loaded' }
    }
    if (!this.data_item.contract_address) {
      return { code: 'invest-not-deployed' }
    }
    return validateTicket(this.data_form.num_tokens, {
      minimum: this.data_item.num_tokens_min_to_buy,
      maximum: this.data_item.num_tokens_max_to_buy,
      available: this.remaining_tokens,
    })
  }

  /** Explain in the active locale which requirement is missing. */
  reportPurchaseIssue(issue: PurchaseIssue): void {
    // Code only: amounts and wallets stay out of the console.
    logger.debug('payment.precondition.failed', { reason: issue.code })

    let message = ''
    switch (issue.code) {
      case 'invest-not-loaded':
        message = this.$t('views.Los datos del proyecto todavía no se han cargado')
        break
      case 'invest-not-deployed':
        message = this.$t('views.El proyecto todavía no tiene un contrato desplegado en Stellar, así que el pago crypto no está disponible')
        break
      case 'amount-missing':
        message = this.$t('views.Indica cuantos tokens quieres comprar')
        break
      case 'amount-not-integer':
        message = this.$t('views.El numero de tokens debe ser un numero entero')
        break
      case 'amount-below-minimum':
        message = this.$t('views.El numero de tokens es inferior al ticket minimo de {minimum}', { minimum: issue.minimum })
        break
      case 'amount-above-maximum':
        message = this.$t('views.El numero de tokens supera el maximo permitido de {maximum}', { maximum: issue.maximum })
        break
      case 'amount-above-available':
        message = this.$t('views.Solo quedan {available} tokens disponibles en esta fase', { available: issue.available })
        break
    }
    showAlert(this.$t('views.Compra de tokens'), message, false)
  }

  /**
   * Locale key describing why the contract refused the call.
   *
   * A Soroban `panic!` reaches the client as `Error(WasmVm, InvalidAction)` with
   * no message, so `contract-rejected` cannot name the exact guard: the sentence
   * names the two causes that account for it in practice (an expired 15-minute
   * authorization, or an operation that is no longer available) and says what to
   * do. The raw host error is offered as the parameter for the unknown case.
   */
  simulationFailureMessage(failure: SimulationFailure): string {
    switch (failure.code) {
      case 'authorization-signature':
        return 'views.La firma de la autorización de compra no es válida para esta transacción Vuelve a iniciar la compra'
      case 'contract-rejected':
        return 'views.El contrato rechazó la compra La autorización pudo caducar o la operación ya no está disponible Vuelve a iniciar la compra'
      case 'insufficient-funds':
        return 'views.Tu wallet no tiene saldo suficiente o la autorización de cobro ya no está disponible para esta compra'
      case 'ledger-state':
        return 'views.La red todavía no tiene los datos necesarios para esta compra Inténtalo de nuevo en unos minutos'
      default:
        return 'views.La operación fue rechazada al simular la transacción en la red Detalle {detail}'
    }
  }

  /** Diagnostic text for the message. Strings only: no signature ever gets here. */
  simulationFailureParams(failure: SimulationFailure): Record<string, string> {
    const detail = [failure.hostError].concat(failure.messages).join(' · ')
    return { detail: detail.slice(0, 300) }
  }

  buyTokensAlert(type_buy){

    if (this.kyc_valid != 1){
      showAlertKYC()
      return;
    }

    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this

    this.data_form.payment_method = type_buy

    const issue = this.purchaseIssue()
    if (issue) {
      this.reportPurchaseIssue(issue)
      return
    }

    if (this.data_form.payment_method === "virtual" && this.invest_price > this.balance) {
      showAlert(this.$t('views.Compra de tokens'), this.$t('views.No tienes suficiente saldo para comprar los tokens'), false)
      return
    }

    showAlert(this.$t('views.Compra de tokens'), this.$t('views.Estas seguro de que quieres comprar_', { num_tokens: self.data_form.num_tokens, total_value: self.invest_price, currency: this.VUE_APP_WHITE_LABEL_CURRENCY}), true, function() {
      self.buyTokens()
    })
  }

  async buyTokens() {

    if (this.kyc_valid != 1){
      showAlertKYC()
      return;
    }

    const issue = this.purchaseIssue()
    if (issue) {
      this.reportPurchaseIssue(issue)
      return
    }
    if (!this.data_form.payment_method.length) {
      showAlert(this.$t('views.Compra de tokens'), this.$t('views.Selecciona un metodo de pago'), false)
      return
    }

    this.data_form.invest_id = this.invest_id
    this.data_form.signature_documents_id = this.signature_documents_id || 0
    this.loading = true

    await this.buyTokensWithStellar()
  }



  myFormatNumber(val){
    return formatNumber(val)
  }

  /** Reuse the wallet the app already connected, otherwise ask for access. */
  async ensureWalletConnected() {
    const existing = await stellarService.checkWalletConnection()
    if (existing) {
      return existing
    }
    return stellarService.connectWallet()
  }

  async buyTokensWithStellar() {
    if (this.kyc_valid != 1) {
      showAlertKYC()
      this.loading = false
      return
    }

    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this
    this.purchase_state = 'pending'
    this.purchase_message = this.$t('views.Conectando la wallet y solicitando la autorización de compra')
    this.purchase_tx_hash = ''
    this.purchase_order_id = ''
    this.purchase_total = ''

    try {
      // Initialize Stellar service (idempotent)
      await stellarService.initialize()

      // Ensure wallet is connected
      const walletConnection = await withTimeout(
          this.ensureWalletConnected(),
          WALLET_TIMEOUT_MS,
          WALLET_TIMEOUT_CODE,
      )
      if (!walletConnection) {
        showAlert(this.$t('views.Compra de tokens'), this.$t('views.No se pudo conectar la wallet de Freighter (Stellar)'), false)
        this.purchase_state = 'failed'
        this.purchase_message = this.$t('views.No se pudo conectar la wallet')
        return
      }

      const callerAddress = walletConnection.address

      // Fetch backend signature: creates the crypto order and consumes the quote.
      const sigResponse = await ContractDataService.getTokenMintSignatureStellar(
          this.invest_id,
          callerAddress,
          this.data_form.num_tokens,
          this.data_item.price_token,
      )
      const sigData: StellarSignatureResponse = sigResponse.data

      // The backend signature authorizes the mint on chain: it must never be
      // printed (task 12.6). Only the non-sensitive correlation fields are.
      logger.debug('stellar.signature.received', {invest_id: this.invest_id, order_id: sigData.order_id})
      this.purchase_order_id = String(sigData.order_id)

      // Read the order the backend just created and bind the signed values to
      // it before the wallet is asked to sign anything.
      const orderResponse = await ContractDataService.getBuyTokensOrder(sigData.order_id)
      assertSignatureMatchesOrder(sigData, orderResponse.data, {
        contract: this.data_item.contract_address,
        wallet: callerAddress,
        amount: this.data_form.num_tokens,
        network: networkNameFromPassphrase(stellarConfig.networkPassphrase) || '',
      })

      // The order is created at market price, so the exact amount is only known
      // now. Native XLM is the payment asset (7 decimals); that is the figure
      // the wallet is about to be asked to authorize, and it is not the same
      // number as the fiat total shown in the form.
      const paymentIsNative = orderResponse.data.payment_token === 'native'
      const exactTotal = paymentIsNative
          ? formatMinorUnits(sigData.total_payment ?? sigData.payment_amount)
          : null
      this.purchase_total = exactTotal === null ? '' : `${exactTotal} ${this.token_selected}`

      this.purchase_message = exactTotal === null
          ? this.$t('views.Autorización validada Firma la transacción en Freighter')
          : this.$t('views.Autorización validada Total a pagar {total} Firma la transacción en Freighter', {
            total: `${exactTotal} ${this.token_selected}`,
          })

      // Execute the two-step Soroban flow. The result is only `pending`: the
      // transaction has been submitted, not credited.
      const result = await stellarService.mintWithToken(sigData, this.invest_id, { nativePayment: paymentIsNative })
      this.purchase_tx_hash = result.transactionHash
      this.purchase_message = this.$t('views.Transacción enviada Esperando confirmación on-chain y acreditación del backend')

      // Wait for on-chain SUCCESS, ask the backend to confirm, then poll the
      // order until the receipt is credited.
      await completePurchase(sigData.order_id, result.transactionHash, {
        waitForSuccess: (hash) => stellarService.waitForMintSuccess(hash),
        confirm: (orderId, hash) =>
            ContractDataService.confirmBuyTokens(orderId, hash).then((response) => response.data),
        fetchOrder: (orderId) =>
            ContractDataService.getBuyTokensOrder(orderId).then((response) => response.data),
      })

      this.purchase_state = 'confirmed'
      this.purchase_message = this.$t('views.Compra confirmada y acreditada on-chain')
      showAlert(
          self.$t('views.Compra de tokens realizada con éxito'),
          self.$t('views.éxito compra, has comprado_', {
            token_number: this.data_form.num_tokens,
            token_value: this.invest_price,
            project: this.data_item.name,
            currency: this.VUE_APP_WHITE_LABEL_CURRENCY,
          }),
          false,
          function () {
            self.$router.push('/portfolio')
          }
      )
    } catch (error) {
      logger.error('stellar.payment.failed', error)

      let message = this.$t('views.La compra no se pudo completar')
      if (error instanceof StellarSimulationError) {
        // The contract's own reason, not a guess about balances: `approve` and
        // `user_mint_with_token` fail for very different causes and only the
        // diagnostic text tells them apart.
        message = this.$t('views.La simulación de {function} falló ({code})', {
          function: error.failure.functionName,
          code: error.failure.code,
        })
        showAlertError(
            this.$t(
                this.simulationFailureMessage(error.failure),
                this.simulationFailureParams(error.failure),
            ),
            this,
        )
      } else if (error instanceof InsufficientPaymentBalanceError) {
        message = this.$t('views.Saldo insuficiente para pagar la orden')
        showAlertError(
            self.$t('views.Tu wallet no tiene saldo suficiente para pagar esta compra Necesitas {needed} y tienes {available} disponibles', {
              needed: `${error.needed} ${this.token_selected}`,
              available: `${error.available} ${this.token_selected}`,
            }),
            this,
        )
      } else if (error instanceof MintAuthorizationError) {
        if (error.field === 'expires_at') {
          // The signed authorization is short-lived by design and a retry mints
          // a fresh one; nothing was signed with the expired quote.
          message = this.$t('views.La autorización de compra ha caducado No se firmó nada')
          showAlertError(this.$t('views.La autorización de compra ha caducado Vuelve a iniciar la compra'), this)
        } else {
          message = this.$t('views.Los datos de la compra no coinciden con la orden No se firmó nada')
          showAlertError(this.$t('views.Los datos de la compra no coinciden con la orden No se firmó nada'), this)
        }
      } else if (error instanceof PurchaseTimeoutError) {
        message = this.$t('views.La transacción se envió pero la confirmación no llegó a tiempo Revisa el estado de la orden antes de volver a comprar')
        showAlertError(this.$t('views.La transacción se envió pero la confirmación no llegó a tiempo Revisa el estado de la orden antes de volver a comprar'), this)
      } else if (error instanceof PurchaseFailedError) {
        message = error.message
        showAlertError(this.$t('views.La compra falló y no fue acreditada'), this)
      } else if ((error as { status?: number }).status === 406) {
        // The backend signs only for the wallet bound to the account, so a
        // different address in Freighter is a 406, not a retryable failure.
        message = this.$t('views.La wallet conectada no es la vinculada a tu cuenta')
        showAlert(
            self.$t('views.Error al comprar tokens'),
            self.$t('views.La wallet conectada no es la que esta vinculada a tu cuenta Conecta la wallet correcta en Freighter y vuelve a intentarlo'),
            false
        )
      } else if ((error as Error).message.includes('superado maximo numero de tokens')) {
        message = this.$t('views.Otro usuario compró los tokens antes de que se confirmara la operación')
        showAlert(
            self.$t('views.Error al comprar tokens'),
            self.$t('views.Antes de que realizases la compra de los tokens, otro usuario ha comprado uno o varios_'),
            false,
            function () {
              self.$router.push('/project/' + self.$route.params.slug.toString())
            }
        )
      } else if ((error as Error).message.includes('Insufficient balance') || (error as Error).message.includes('op_underfunded')) {
        message = this.$t('views.Saldo insuficiente en la wallet de Stellar')
        showAlertError(this.$t('views.Saldo insuficiente en la wallet de Stellar'), this)
      } else if ((error as Error).message === WALLET_TIMEOUT_CODE) {
        // Freighter never answered: say so instead of leaving the button dead.
        message = this.$t('views.Freighter no respondió a la petición de conexión')
        showAlert(
            self.$t('views.Compra de tokens'),
            self.$t('views.Freighter no ha respondido Abre la extension desbloqueala y vuelve a intentarlo'),
            false
        )
      } else if ((error as Error).message.includes('not installed')) {
        message = this.$t('views.Freighter no está instalado')
        showAlertError(this.$t('views.Por favor instala la extensión Freighter para usar Stellar'), this)
      } else if ((error as Error).name === 'WalletNetworkError') {
        // SNC-07: the wallet is on another network than the one this app pays on.
        message = this.$t('views.La red de Freighter no coincide con la de la plataforma No se firmó ni se pagó nada')
        showAlertError(this.$t('views.La red configurada en Freighter no es la de la plataforma'), this)
      } else if ((error as Error).message.includes('rejected') || (error as Error).message.includes('denied')) {
        message = this.$t('views.La firma de la transacción fue rechazada')
        showAlertError(this.$t('views.La firma de la transacción fue rechazada'), this)
      } else if ((error as Error).message.includes('Simulation failed')) {
        // Fallback for a simulation failure raised outside the typed path: never
        // claim the balance or the allowance is the problem, because neither is
        // known at this point.
        message = this.$t('views.La simulación de la transacción falló')
        showAlertError(this.$t('views.No se pudo simular la transacción en la red'), this)
      } else {
        message = (error as Error).message || message
        showAlertError(error as Error, this)
      }

      this.purchase_state = 'failed'
      this.purchase_message = message
    } finally {
      // One exit for every path (including the wallet-not-connected return):
      // the button must never stay disabled because a branch forgot to reset it.
      self.loading = false
    }
  }
}
</script>

<template>
  <Menu/>
  <div class="content_menu">

    <div class="governance-header">
      <div>
        <h5 class="governance-title">{{ $t('views.Deplegar contrato') }}</h5>
        <div class="governance-contract">
          <span v-if="investName">{{ investName }}</span>
          <span v-else>&nbsp;</span>
        </div>
      </div>
      <router-link :to="'/InvestProjectsDetail/debt/' + investId" class="governance-back">
        {{ $t('views.Volver al proyecto') }}
      </router-link>
    </div>

    <div v-if="!isLoaded" class="governance-message">{{ $t('views.Cargando') }}...</div>

    <div v-else-if="loadError" class="governance-error">{{ loadError }}</div>

    <div v-else-if="alreadyDeployed && !justDeployed" class="governance-message">
      {{ $t('views.El proyecto ya tiene un contrato desplegado') }}:
      <span class="governance-address">{{ contractAddress }}</span>
    </div>

    <div v-else-if="!justDeployed" class="deploy-form">

      <div class="deploy-section">
        <h6 class="deploy-section-title">{{ $t('views.Datos del token') }}</h6>
        <p class="deploy-hint">{{ $t('views.Estos datos se pueden editar antes de desplegar') }}</p>

        <div class="row">
          <div class="input-field col s12 m6">
            <input id="deploy_name" type="text" v-model="tokenName">
            <label for="deploy_name" class="active">{{ $t('views.Nombre del token') }}</label>
          </div>
          <div class="input-field col s12 m6">
            <input id="deploy_symbol" type="text" v-model="tokenSymbol">
            <label for="deploy_symbol" class="active">{{ $t('views.Símbolo del token') }}</label>
          </div>
        </div>
      </div>

      <div class="deploy-section">
        <h6 class="deploy-section-title">{{ $t('views.Administradores del contrato') }}</h6>
        <p class="deploy-hint">
          {{ $t('views.El contrato exige entre 3 y 10 administradores sin repetir') }}
        </p>

        <div class="row" v-for="(admin, index) in admins" :key="index">
          <div class="input-field col s12 m10">
            <input :id="'deploy_admin_' + index" type="text" v-model="admins[index]"
                   :placeholder="$t('views.Dirección Stellar del administrador (G...)')">
            <label :for="'deploy_admin_' + index" class="active">
              {{ $t('views.Administrador') }} {{ index + 1 }}
            </label>
          </div>
          <div class="col s12 m2">
            <button class="btn-flat deploy-remove" v-if="admins.length > 3"
                    @click="removeAdmin(index)">
              {{ $t('views.Quitar') }}
            </button>
          </div>
        </div>

        <button class="btn-primary deploy-add" v-if="admins.length < 10" @click="addAdmin">
          {{ $t('views.Añadir administrador') }}
        </button>
      </div>

      <div class="deploy-section">
        <h6 class="deploy-section-title">{{ $t('views.Umbral de aprobación') }}</h6>
        <p class="deploy-hint">
          {{ $t('views.Número de administradores que deben aprobar una propuesta') }}
        </p>
        <div class="row">
          <div class="input-field col s12 m4">
            <input id="deploy_threshold" type="number" min="1" :max="admins.length" v-model.number="threshold">
            <label for="deploy_threshold" class="active">{{ $t('views.Umbral') }}</label>
          </div>
        </div>
      </div>

      <div class="deploy-section deploy-summary">
        <h6 class="deploy-section-title">{{ $t('views.Resumen') }}</h6>
        <ul class="deploy-summary-list">
          <li>{{ $t('views.Red') }}: <strong>{{ networkPassphrase }}</strong></li>
          <li>{{ $t('views.Administradores') }}: <strong>{{ admins.length }}</strong></li>
          <li>{{ $t('views.Umbral') }}: <strong>{{ threshold }}</strong></li>
        </ul>
      </div>

      <div v-if="errorMessage" class="governance-error">{{ errorMessage }}</div>

      <div class="deploy-actions">
        <button id="bt_deploy_contract" class="btn-primary" :disabled="isDeploying || !isValid"
                @click="deploy">
          <span v-if="isDeploying">{{ $t('views.Desplegando') }}...</span>
          <span v-else>{{ $t('views.Deplegar contrato') }}</span>
        </button>
      </div>

    </div>

    <div v-else class="deploy-result">
      <h6 class="deploy-section-title">{{ $t('views.Contrato desplegado') }}</h6>
      <p class="deploy-hint">
        {{ $t('views.Guarda esta clave pública: hay que registrarla en el contrato desde la consola de gobernanza') }}
      </p>
      <ul class="deploy-summary-list">
        <li>{{ $t('views.Dirección del contrato') }}:
          <span class="governance-address">{{ deployedContract }}</span></li>
        <li>{{ $t('views.Clave pública del firmante') }}:
          <span class="governance-address">{{ signerPublicKeyHex }}</span></li>
      </ul>
      <div class="deploy-actions deploy-result-actions">
        <router-link :to="'/governor/' + investId" class="btn btn-primary deploy-governance">
          {{ $t('views.Ir a la gobernanza') }}
        </router-link>
        <a v-if="explorerUrl" :href="safeExternalUrl(explorerUrl)" target="_blank"
           rel="noopener noreferrer" class="deploy-explorer-link">
          {{ $t('views.Ver en el explorador de Stellar') }}
        </a>
      </div>
    </div>
  </div>
</template>


<script lang="ts">
import { Options, Vue } from 'vue-class-component';
import Menu from "@/components/Menu.vue";
import InvestServices from "@/services/InvestServices";
import { safeExternalUrl as toSafeExternalUrl } from "@/services/safeUrl";
import { contractExplorerUrl } from "@/services/stellar/contractExplorer";

// El contrato impone estas reglas en su constructor. Se replican aquí solo para
// dar un error legible antes de gastar una transacción.
const MIN_ADMINS = 3;
const MAX_ADMINS = 10;

@Options({
  components: {
    Menu,
  },
})
export default class DeployContractView extends Vue {
  investId = '';
  investName = '';
  contractAddress = '';
  isLoaded = false;
  loadError = '';
  isDeploying = false;
  errorMessage = '';

  // Precargados desde el invest; el operador puede editarlos.
  tokenName = '';
  tokenSymbol = '';
  admins: string[] = ['', '', ''];
  threshold = 2;

  deployedContract = '';
  signerPublicKey = '';
  justDeployed = false;
  signerPublicKeyHex = '';

  get networkPassphrase(): string {
    return process.env.VUE_APP_STELLAR_NETWORK_PASSPHRASE || '';
  }

  get alreadyDeployed(): boolean {
    return !!this.contractAddress;
  }

  // `null` unless the deploy returned a contract address and the network has a
  // known explorer, so the link is simply absent instead of broken.
  get explorerUrl(): string | null {
    return contractExplorerUrl(this.deployedContract, this.networkPassphrase);
  }

  // The template calls this so every external href goes through the shared
  // scheme check (see tests/externalLinks.test.ts).
  safeExternalUrl(value: string | null): string | null {
    return toSafeExternalUrl(value);
  }

  get isValid(): boolean {
    const filled = this.admins.filter(a => a.trim() !== '');
    if (filled.length < MIN_ADMINS || filled.length > MAX_ADMINS) return false;
    if (new Set(filled.map(a => a.trim())).size !== filled.length) return false;
    if (!this.tokenName.trim() || !this.tokenSymbol.trim()) return false;
    return this.threshold >= 1 && this.threshold <= filled.length;
  }

  mounted() {
    this.investId = String(this.$route.params.id || '');
    this.loadInvest();
  }

  loadInvest() {
    InvestServices.getInvestProject(this.investId, false, false).then((response) => {
      const invest = response.data;
      this.investName = invest.name || '';
      this.tokenName = invest.name || '';
      this.tokenSymbol = invest.token_abbreviation || '';
      this.contractAddress = invest.contract_address || '';
      // El umbral por defecto no puede superar el número de administradores.
      this.threshold = Math.min(2, this.admins.length);
      this.isLoaded = true;
    }).catch((error) => {
      const status = error?.response?.status;
      this.loadError = status === 404
        ? this.$t('views.El proyecto no existe') as string
        : (error?.response?.data?.detail || this.$t('views.Error al cargar el proyecto')) as string;
      this.isLoaded = true;
    });
  }

  addAdmin() {
    if (this.admins.length < MAX_ADMINS) this.admins.push('');
  }

  removeAdmin(index: number) {
    if (this.admins.length > MIN_ADMINS) this.admins.splice(index, 1);
  }

  deploy() {
    if (!this.isValid || this.isDeploying) return;
    this.isDeploying = true;
    this.errorMessage = '';
    const filled = this.admins.map(a => a.trim()).filter(a => a !== '');

    InvestServices.deployContract(
      this.investId, filled, this.threshold, this.tokenName.trim(), this.tokenSymbol.trim(),
    ).then((response) => {
      this.justDeployed = true;
      this.deployedContract = response.data.contract_address || '';
      this.signerPublicKey = response.data.signer_public_key || '';
      this.signerPublicKeyHex = response.data.signer_public_key_hex || '';
      this.contractAddress = this.deployedContract;
    }).catch((error) => {
      const detail = error?.response?.data?.detail;
      this.errorMessage = detail || (this.$t('views.Error al desplegar el contrato') as string);
    }).finally(() => {
      this.isDeploying = false;
    });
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
}
.governance-title { margin: 0; }
.governance-contract { color: #666; font-size: .9rem; margin-top: .25rem; }
.governance-address { font-family: monospace; word-break: break-all; }
.governance-back { flex-shrink: 0; }
.governance-message { padding: 1rem 0; color: #666; }
.governance-error {
  padding: .75rem 1rem;
  background: #fdecea;
  border-left: 4px solid #c62828;
  color: #8e1b17;
  margin: 1rem 0;
}

.deploy-form { max-width: 60rem; }
.deploy-section { margin-bottom: 2rem; }
.deploy-section-title { margin-bottom: .25rem; }
.deploy-hint { color: #666; font-size: .875rem; margin-top: 0; margin-bottom: 1rem; }
.deploy-remove { color: #c62828; }
.deploy-add { margin-top: .5rem; }
.deploy-summary { background: #f5f5f5; padding: 1rem; border-radius: 4px; }
.deploy-summary-list { margin: 0; padding-left: 1.25rem; }
.deploy-summary-list li { margin-bottom: .35rem; }
.deploy-actions { margin: 1.5rem 0; }
.deploy-result {
  margin-top: 2rem;
  padding: 1rem;
  background: #e8f5e9;
  border-left: 4px solid #2e7d32;
}

/* The governance action is a router-link (<a>), so it needs the Materialize
   `.btn` base plus an explicit white text: the global `a:link` colour (#555)
   otherwise wins over `.btn-primary` and renders grey on black. */
a.btn.deploy-governance,
a.btn.deploy-governance:link,
a.btn.deploy-governance:visited,
a.btn.deploy-governance:active {
  color: #ffffff;
}
/* `--color-secondary` (#7aedbc) is too light for white text (≈1.4:1), so the
   hover/focus fill is darkened to keep the label at AA. */
a.btn.deploy-governance:hover,
a.btn.deploy-governance:focus {
  background-color: #0b6e4a !important;
  color: #ffffff;
}
a.btn.deploy-governance:focus-visible {
  outline: 3px solid #0b6e4a;
  outline-offset: 2px;
}

.deploy-result-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 1rem;
}

a.deploy-explorer-link,
a.deploy-explorer-link:link,
a.deploy-explorer-link:visited,
a.deploy-explorer-link:active {
  color: #0b6e4a;
  text-decoration: underline;
  text-underline-offset: 2px;
}
a.deploy-explorer-link:hover,
a.deploy-explorer-link:focus {
  color: #084c33;
  text-decoration: underline;
}
a.deploy-explorer-link:focus-visible {
  outline: 3px solid #0b6e4a;
  outline-offset: 2px;
}
</style>

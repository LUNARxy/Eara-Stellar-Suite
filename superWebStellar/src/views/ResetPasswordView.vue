<template>

  <Header/>

  <div class="row mb-0">
    <div class="col s12 m6 offset-m3">
      <div class="card mt-10 padding-5">
        <div class="col s12 text-center padding-5">
          <img :src="getImgUrl('logo_large.png')" style="max-width: 150px">
        </div>

        <h4 class="text-center">{{ $t('views.Restablecer contraseña') }}</h4>

        <!-- Sin token utilizable: el enlace es inválido, ya se usó o caducó. -->
        <div v-if="!has_token || is_invalid_token" class="padding-5 text-center">
          <p>{{ $t('views.El enlace de restablecimiento no es válido o ha caducado') }}</p>
          <p>{{ $t('views.Solicita un enlace nuevo desde la pantalla de inicio de sesión') }}</p>
          <router-link to="/login" class="btn-primary">{{ $t('views.Iniciar sesión') }}</router-link>
        </div>

        <!-- Token consumido correctamente. -->
        <div v-else-if="done" class="padding-5 text-center">
          <p>{{ $t('views.Contraseña actualizada correctamente') }}</p>
          <p>{{ $t('views.Ya puedes iniciar sesión con tu nueva contraseña') }}</p>
          <router-link to="/login" class="btn-primary">{{ $t('views.Iniciar sesión') }}</router-link>
        </div>

        <form v-else @submit.prevent="confirm" class="padding-5">
          <p class="text-center">{{ $t('views.Introduce tu nueva contraseña') }}</p>
          <div class="row mt-0 mb-0">
            <div class="input-field col s12">
              <i class="material-icons prefix pt-2">lock_outline</i>
              <input id="new_password" name="new_password" v-model="new_password" required type="password"
                     minlength="8" maxlength="50" autocomplete="new-password">
              <label for="new_password" class="active">{{ $t('views.Nueva contraseña') }}</label>
            </div>
          </div>
          <div class="row mt-0 mb-0">
            <div class="input-field col s12">
              <i class="material-icons prefix pt-2">lock_outline</i>
              <input id="repeat_password" name="repeat_password" v-model="repeat_password" required type="password"
                     minlength="8" maxlength="50" autocomplete="new-password">
              <label for="repeat_password" class="active">{{ $t('views.Repite la nueva contraseña') }}</label>
            </div>
          </div>
          <p v-if="error_message" class="red-text text-center" role="alert">{{ error_message }}</p>
          <div class="row">
            <div class="input-field col s12 text-center">
              <button :disabled="loading" type="submit" class="btn-primary">{{ $t('views.Guardar contraseña') }}</button>
            </div>
          </div>
        </form>

      </div>
    </div>
  </div>

  <Footer />
</template>


<script lang="ts">
import { Options, Vue } from 'vue-class-component';
import Header from "@/components/Header.vue"
import Footer from "@/components/Footer.vue";
import UserServices from '@/services/UserServices'
import {funcGetImgUrl, retryAfterSeconds, showAlertError} from "@/functions";

@Options({
  components: {
    Header,
    Footer,
  },
})
export default class ResetPasswordView extends Vue {
  loading = false
  done = false
  is_invalid_token = false
  new_password = ''
  repeat_password = ''
  error_message = ''

  get token(): string {
    const raw = this.$route.query.token
    return String(Array.isArray(raw) ? raw[0] : (raw || '')).trim()
  }

  // Contrato del backend: el token llega con 43 caracteres y rechaza menos de 20,
  // así que por debajo de ese mínimo el enlace está roto y no se llama a la API.
  get has_token(): boolean {
    return this.token.length >= 20
  }

  confirm() {
    if (this.loading) {
      return
    }
    if (this.new_password.length < 8) {
      this.error_message = this.$t('views.La contraseña debe tener al menos 8 caracteres')
      return
    }
    if (this.new_password !== this.repeat_password) {
      this.error_message = this.$t('views.Las contraseñas no coinciden')
      return
    }

    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const self = this
    this.error_message = ''
    this.loading = true
    UserServices.confirmPasswordReset(this.token, this.new_password)
        .then(() => {
          self.loading = false
          self.done = true
          // El token ya está consumido: no se deja la contraseña en memoria.
          self.new_password = ''
          self.repeat_password = ''
        })
        .catch(function (error) {
          self.loading = false
          if (error.response != null && error.response.status === 429) {
            const seconds = retryAfterSeconds(error)
            self.error_message = seconds
                ? self.$t('views.Demasiados intentos. Inténtalo de nuevo en {seconds} segundos', {seconds: seconds})
                : self.$t('server.Too many attempts, try again later')
            return
          }
          if (error.response != null && error.response.status === 400) {
            // El backend responde lo mismo para token desconocido, caducado o ya usado.
            self.is_invalid_token = true
            return
          }
          showAlertError(error, self)
        });
  }

  getImgUrl(pic) {
    return funcGetImgUrl(pic)
  }
}
</script>

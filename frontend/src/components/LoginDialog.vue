<script setup lang="ts">
// UI-03 / FR-017: login in place when the session expired while working. The page stays
// as it is, so unsaved changes are kept; the failed request is repeated after login.
// FR-020: the OpenID Connect sign-in runs in a popup for the same reason.
import { KeyRound } from '@lucide/vue'
import { ref } from 'vue'
import LoginForm from './LoginForm.vue'
import { auth, closeLoginDialog, loginWithOidcPopup } from '../composables/auth'

const oidcError = ref<string | null>(null)

async function oidc() {
  oidcError.value = null
  try {
    await loginWithOidcPopup()
    closeLoginDialog(true)
  } catch (error) {
    oidcError.value = (error as Error).message
  }
}
</script>

<template>
  <v-dialog :model-value="auth.dialogOpen" max-width="440" persistent>
    <v-card title="Session expired">
      <v-card-text>
        <p class="text-body-2 mb-4">Log in again to continue. Your unsaved changes are kept.</p>
        <LoginForm v-if="auth.dialogOpen" :initial-username="auth.lastUsername" @success="closeLoginDialog(true)" />
        <template v-if="auth.oidcLabel">
          <v-alert v-if="oidcError" type="error" variant="tonal" density="compact" class="mt-4" role="alert">
            {{ oidcError }}
          </v-alert>
          <v-btn variant="outlined" size="large" block class="mt-4" :prepend-icon="KeyRound" @click="oidc">
            {{ auth.oidcLabel }}
          </v-btn>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn @click="closeLoginDialog(false)">Cancel</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

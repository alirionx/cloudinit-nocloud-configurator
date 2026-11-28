<script setup lang="ts">
// UI-03 / FR-017, FR-020: login page, shown without a session: the local form and, if
// configured, the button for the OpenID Connect provider. Returns to the requested page.
import { KeyRound } from '@lucide/vue'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '../api/client'
import AppLogo from '../components/AppLogo.vue'
import LoginForm from '../components/LoginForm.vue'
import { auth, logout, safeRedirect } from '../composables/auth'

const route = useRoute()
const router = useRouter()
const ready = ref(false)
const loggedOut = ref(false)

/** FR-020: why the sign-in at the provider failed (no details in the URL). */
const OIDC_ERRORS: Record<string, string> = {
  oidc_failed: 'Sign-in with your identity provider failed. Try again, or log in with username and password.',
  oidc_denied: 'Your account has no access to this app: it is in none of the allowed groups.',
  oidc_cancelled: 'Sign-in with your identity provider was cancelled.',
}
const oidcError = computed(() => OIDC_ERRORS[String(route.query.error ?? '')] ?? null)
const oidcUrl = computed(() => authApi.oidcLoginUrl(safeRedirect(route.query.redirect)))

onMounted(async () => {
  // Logout navigates here first, so the unsaved-changes guard of the editor can still
  // cancel it; only then the session is ended.
  if (route.query.logout) {
    let endSessionUrl: string | null = null
    try {
      endSessionUrl = await logout()
      loggedOut.value = true
    } catch {
      // The session may be gone already; show the login page anyway.
    }
    // FR-020: sign out at the provider too; it returns to the login page.
    if (endSessionUrl) {
      window.location.assign(endSessionUrl)
      return
    }
    await router.replace({ name: 'login' })
  }
  ready.value = true
})

function done() {
  router.replace(safeRedirect(route.query.redirect))
}
</script>

<template>
  <div class="login-page d-flex align-center justify-center">
    <v-card class="login-card pa-8" border>
      <div class="d-flex align-center ga-3 mb-6">
        <AppLogo :size="42" />
        <div>
          <h1 class="login-title">cloudinit</h1>
          <div class="text-body-2 text-medium-emphasis">NoCloud configurator</div>
        </div>
      </div>
      <p v-if="loggedOut" class="text-body-2 mb-4" role="status">You have been logged out.</p>
      <v-alert v-if="oidcError" type="error" variant="tonal" density="compact" class="mb-4" role="alert">
        {{ oidcError }}
      </v-alert>
      <LoginForm v-if="ready" :initial-username="auth.lastUsername" @success="done" />
      <template v-if="ready && auth.oidcLabel">
        <div class="separator d-flex align-center ga-3 my-5 text-medium-emphasis text-body-2">or</div>
        <v-btn :href="oidcUrl" variant="outlined" size="large" block :prepend-icon="KeyRound">
          {{ auth.oidcLabel }}
        </v-btn>
      </template>
    </v-card>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  padding: 24px;
}
.login-card {
  width: 100%;
  max-width: 420px;
  background: rgb(var(--v-theme-surface));
}
.separator::before,
.separator::after {
  content: '';
  flex: 1;
  border-top: thin solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.login-title {
  font-size: 1.4rem;
  font-weight: 800;
  line-height: 1.1;
}
</style>

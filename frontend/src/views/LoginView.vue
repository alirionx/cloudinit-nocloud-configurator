<script setup lang="ts">
// UI-03 / FR-017: login page, shown without a session. Returns to the requested page.
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLogo from '../components/AppLogo.vue'
import LoginForm from '../components/LoginForm.vue'
import { auth, logout, safeRedirect } from '../composables/auth'

const route = useRoute()
const router = useRouter()
const ready = ref(false)
const loggedOut = ref(false)

onMounted(async () => {
  // Logout navigates here first, so the unsaved-changes guard of the editor can still
  // cancel it; only then the session is ended.
  if (route.query.logout) {
    try {
      await logout()
      loggedOut.value = true
    } finally {
      await router.replace({ name: 'login' })
    }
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
      <LoginForm v-if="ready" :initial-username="auth.lastUsername" @success="done" />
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
.login-title {
  font-size: 1.4rem;
  font-weight: 800;
  line-height: 1.1;
}
</style>

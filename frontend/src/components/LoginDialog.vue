<script setup lang="ts">
// UI-03 / FR-017: login in place when the session expired while working. The page stays
// as it is, so unsaved changes are kept; the failed request is repeated after login.
import LoginForm from './LoginForm.vue'
import { auth, closeLoginDialog } from '../composables/auth'
</script>

<template>
  <v-dialog :model-value="auth.dialogOpen" max-width="440" persistent>
    <v-card title="Session expired">
      <v-card-text>
        <p class="text-body-2 mb-4">Log in again to continue. Your unsaved changes are kept.</p>
        <LoginForm v-if="auth.dialogOpen" :initial-username="auth.lastUsername" @success="closeLoginDialog(true)" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn @click="closeLoginDialog(false)">Cancel</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

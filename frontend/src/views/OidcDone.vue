<script setup lang="ts">
// FR-020: end of the OpenID Connect sign-in in the popup of the login dialog: tell the main
// window and close. Opened directly (no popup), it just continues to the start page.
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { OIDC_DONE_MESSAGE } from '../composables/auth'

const router = useRouter()

onMounted(() => {
  if (window.opener && window.opener !== window) {
    window.opener.postMessage(OIDC_DONE_MESSAGE, window.location.origin)
    window.close()
  } else {
    router.replace('/')
  }
})
</script>

<template>
  <p class="pa-8 text-body-2" role="status">Signed in. You can close this window.</p>
</template>

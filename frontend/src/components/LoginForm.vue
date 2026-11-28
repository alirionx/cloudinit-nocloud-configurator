<script setup lang="ts">
// UI-03 / FR-017: username and password; used by the login page and the login dialog.
import { Eye, EyeOff, LogIn } from '@lucide/vue'
import { ref } from 'vue'
import { login } from '../composables/auth'

const props = defineProps<{ initialUsername?: string }>()
const emit = defineEmits<{ success: [] }>()

const username = ref(props.initialUsername ?? '')
const password = ref('')
const showPassword = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)

async function submit() {
  if (!username.value.trim() || !password.value) {
    error.value = 'Enter username and password.'
    return
  }
  busy.value = true
  error.value = null
  try {
    await login(username.value, password.value)
    password.value = ''
    emit('success')
  } catch (e) {
    error.value = (e as Error).message || 'Login failed.'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <v-form @submit.prevent="submit">
    <v-alert v-if="error" type="error" variant="tonal" density="compact" class="mb-4" role="alert">
      {{ error }}
    </v-alert>
    <v-text-field
      v-model="username"
      label="Username"
      autocomplete="username"
      autocapitalize="none"
      spellcheck="false"
      :autofocus="!initialUsername"
      class="mb-2"
    />
    <v-text-field
      v-model="password"
      label="Password"
      :type="showPassword ? 'text' : 'password'"
      autocomplete="current-password"
      :autofocus="!!initialUsername"
      class="mb-2"
    >
      <template #append-inner>
        <v-btn
          :icon="showPassword ? EyeOff : Eye"
          variant="text"
          size="small"
          density="comfortable"
          :aria-label="showPassword ? 'Hide password' : 'Show password'"
          @click="showPassword = !showPassword"
        />
      </template>
    </v-text-field>
    <v-btn type="submit" color="primary" variant="flat" size="large" block :loading="busy" :prepend-icon="LogIn">
      Log in
    </v-btn>
  </v-form>
</template>

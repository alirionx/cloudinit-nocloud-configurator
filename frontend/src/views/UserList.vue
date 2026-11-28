<script setup lang="ts">
// UI-04 / FR-018: users with creation date; add, set password, delete. No roles: every
// logged-in user can manage every user, but nobody can delete themselves.
import { KeyRound, Trash2, UserPlus } from '@lucide/vue'
import { computed, onMounted, ref } from 'vue'
import { ApiError, usersApi } from '../api/client'
import type { AppUser } from '../api/types'
import { auth } from '../composables/auth'

const MIN_PASSWORD = 12

const users = ref<AppUser[]>([])
const loading = ref(true)
const loadError = ref<string | null>(null)
const message = ref<{ text: string; color: string } | null>(null)

const headers = [
  { title: 'Username', key: 'username', sortable: true },
  { title: 'Created', key: 'created_at', sortable: true },
  { title: 'Actions', key: 'actions', sortable: false, align: 'end' as const },
]

async function load() {
  loading.value = true
  try {
    users.value = await usersApi.list()
    loadError.value = null
  } catch (error) {
    loadError.value = `Could not load users: ${(error as Error).message}`
  } finally {
    loading.value = false
  }
}
onMounted(load)

const formatDate = (iso: string) =>
  new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(iso))

// --- Add user / set password: one dialog -----------------------------------------------

/** null: closed; '' : add a new user; otherwise: set the password of this user. */
const editing = ref<string | null>(null)
const username = ref('')
const password = ref('')
const confirmation = ref('')
const errors = ref<{ username: string[]; password: string[]; confirmation: string[] }>({
  username: [],
  password: [],
  confirmation: [],
})
const busy = ref(false)
const adding = computed(() => editing.value === '')
/** The logged-in local user; an OIDC user with the same name is someone else (FR-020). */
const isMe = (username: string) => auth.kind === 'local' && username === auth.username

function openDialog(user: string) {
  editing.value = user
  username.value = ''
  password.value = ''
  confirmation.value = ''
  errors.value = { username: [], password: [], confirmation: [] }
}

function validate(): boolean {
  errors.value = { username: [], password: [], confirmation: [] }
  if (adding.value && !username.value.trim()) errors.value.username = ['Enter a username.']
  if (password.value.length < MIN_PASSWORD) {
    errors.value.password = [`must be at least ${MIN_PASSWORD} characters long`]
  }
  if (password.value !== confirmation.value) errors.value.confirmation = ['The passwords do not match.']
  return !Object.values(errors.value).some((list) => list.length)
}

async function submit() {
  if (!validate()) return
  busy.value = true
  const target = editing.value!
  try {
    if (adding.value) {
      const user = await usersApi.create(username.value, password.value)
      message.value = { text: `Added user "${user.username}".`, color: 'success' }
    } else {
      await usersApi.setPassword(target, password.value)
      message.value = { text: `Password of "${target}" set.`, color: 'success' }
    }
    editing.value = null
    await load()
  } catch (error) {
    if (error instanceof ApiError && error.status === 422) {
      for (const issue of error.issues) {
        const field = issue.loc[0] === 'username' ? 'username' : 'password'
        errors.value[field] = [...errors.value[field], issue.msg]
      }
    } else if (error instanceof ApiError && error.status === 409) {
      errors.value.username = [error.message]
    } else {
      message.value = { text: (error as Error).message, color: 'error' }
    }
  } finally {
    busy.value = false
  }
}

// --- Delete ------------------------------------------------------------------------------

const deleting = ref<string | null>(null)

async function confirmDelete() {
  const name = deleting.value!
  deleting.value = null
  try {
    await usersApi.remove(name)
    message.value = { text: `Deleted user "${name}".`, color: 'success' }
  } catch (error) {
    message.value = { text: `Deleting failed: ${(error as Error).message}`, color: 'error' }
  }
  await load()
}
</script>

<template>
  <v-container class="page">
    <div class="d-flex align-center flex-wrap ga-3 mb-6">
      <div>
        <h1 class="page-title">Users</h1>
        <p class="text-body-2 text-medium-emphasis mt-1">
          Everyone listed here can log in and manage all configurations and users.
        </p>
      </div>
      <v-spacer />
      <v-btn color="primary" variant="flat" size="large" :prepend-icon="UserPlus" @click="openDialog('')">
        Add user
      </v-btn>
    </div>

    <v-alert v-if="loadError" type="error" variant="tonal" class="mb-4">{{ loadError }}</v-alert>

    <v-card class="table-card" border>
      <v-data-table
        :headers="headers"
        :items="users"
        :loading="loading"
        :sort-by="[{ key: 'username', order: 'asc' }]"
        item-value="username"
        no-data-text="No users."
      >
        <template #[`item.username`]="{ item }">
          <span class="font-weight-medium">{{ item.username }}</span>
          <v-chip v-if="isMe(item.username)" size="x-small" class="ml-2" label>you</v-chip>
        </template>
        <template #[`item.created_at`]="{ item }">{{ formatDate(item.created_at) }}</template>
        <template #[`item.actions`]="{ item }">
          <div class="d-flex justify-end">
            <v-btn
              :icon="KeyRound"
              variant="text"
              size="small"
              color="primary"
              :aria-label="`Set password of ${item.username}`"
              @click="openDialog(item.username)"
            />
            <v-btn
              :icon="Trash2"
              variant="text"
              size="small"
              color="secondary"
              :disabled="isMe(item.username)"
              :aria-label="isMe(item.username) ? 'You cannot delete yourself' : `Delete ${item.username}`"
              @click="deleting = item.username"
            />
          </div>
        </template>
      </v-data-table>
    </v-card>

    <v-dialog :model-value="editing !== null" max-width="460" @update:model-value="editing = null">
      <v-card :title="adding ? 'Add user' : `Set password of ${editing}`">
        <v-form @submit.prevent="submit">
          <v-card-text>
            <v-text-field
              v-if="adding"
              v-model="username"
              label="Username"
              autocomplete="off"
              autocapitalize="none"
              spellcheck="false"
              autofocus
              hint="Letters, digits, '.', '_' or '-'; stored in lowercase"
              :error-messages="errors.username"
              class="mb-2"
            />
            <v-text-field
              v-model="password"
              label="Password"
              type="password"
              autocomplete="new-password"
              :autofocus="!adding"
              :hint="`At least ${MIN_PASSWORD} characters`"
              :error-messages="errors.password"
              class="mb-2"
            />
            <v-text-field
              v-model="confirmation"
              label="Repeat password"
              type="password"
              autocomplete="new-password"
              :error-messages="errors.confirmation"
            />
            <p v-if="!adding" class="text-body-2 text-medium-emphasis mt-2">
              {{
                isMe(editing ?? '')
                  ? 'Your other sessions will be logged out.'
                  : `All sessions of "${editing}" will be logged out.`
              }}
            </p>
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn @click="editing = null">Cancel</v-btn>
            <v-btn type="submit" color="primary" :loading="busy">{{ adding ? 'Add' : 'Set password' }}</v-btn>
          </v-card-actions>
        </v-form>
      </v-card>
    </v-dialog>

    <v-dialog :model-value="!!deleting" max-width="460" @update:model-value="deleting = null">
      <v-card title="Delete user?">
        <v-card-text>
          "{{ deleting }}" will be deleted and logged out. The configurations stay.
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn @click="deleting = null">Cancel</v-btn>
          <v-btn color="error" @click="confirmDelete">Delete</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar :model-value="!!message" :color="message?.color" timeout="3000" @update:model-value="message = null">
      {{ message?.text }}
    </v-snackbar>
  </v-container>
</template>

<style scoped>
.page {
  max-width: 1200px;
  padding: 40px 32px;
}
.table-card {
  background: rgb(var(--v-theme-surface));
}
.table-card :deep(.v-table) {
  background: transparent;
}
.table-card :deep(th) {
  font-size: 0.75rem !important;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  font-weight: 600 !important;
}
</style>

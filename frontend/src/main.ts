import { createApp } from 'vue'
import App from './App.vue'
import { createAppVuetify } from './plugins/vuetify'
import { createAppRouter } from './router'

const router = createAppRouter()
const app = createApp(App).use(createAppVuetify()).use(router)
// Mounted once the first route is resolved (incl. the session check of FR-017), so the
// navigation never flashes up before the login page.
router.isReady().then(() => app.mount('#app'))

import { createRouter, createWebHistory } from 'vue-router'
import { auth, loadSession, loggedIn } from './composables/auth'
import ConfigurationEditor from './views/ConfigurationEditor.vue'
import ConfigurationList from './views/ConfigurationList.vue'
import LoginView from './views/LoginView.vue'
import OidcDone from './views/OidcDone.vue'
import UserList from './views/UserList.vue'

declare module 'vue-router' {
  interface RouteMeta {
    /** Reachable without a session; shown without the navigation (UI-03). */
    public?: boolean
    /** Only exists while authentication is enabled (FR-018, FR-019). */
    auth?: boolean
  }
}

export const routes = [
  { path: '/', name: 'list', component: ConfigurationList },
  { path: '/configurations/new', name: 'new', component: ConfigurationEditor },
  { path: '/configurations/:id', name: 'edit', component: ConfigurationEditor },
  { path: '/login', name: 'login', component: LoginView, meta: { public: true, auth: true } },
  { path: '/users', name: 'users', component: UserList, meta: { auth: true } },
  { path: '/oidc-done', name: 'oidc-done', component: OidcDone, meta: { public: true, auth: true } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export function createAppRouter() {
  const router = createRouter({ history: createWebHistory(), routes })

  // FR-017: without a session, every page leads to the login page and back afterwards.
  router.beforeEach(async (to) => {
    if (!auth.loaded) await loadSession()
    if (to.meta.auth && !auth.enabled) return '/'
    if (to.name === 'login') {
      // Logged in already: nothing to do here, except logging out (see LoginView).
      return loggedIn() && !to.query.logout ? '/' : true
    }
    if (to.meta.public) return true
    if (!loggedIn()) return { name: 'login', query: to.fullPath === '/' ? {} : { redirect: to.fullPath } }
    return true
  })
  return router
}

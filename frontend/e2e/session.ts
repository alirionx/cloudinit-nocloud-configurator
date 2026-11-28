// FR-019: the initial user of the fresh e2e database (see playwright.config.ts);
// global-setup.ts logs in with it and stores the session for all tests (FR-017).
export const E2E_USER = 'admin'
export const E2E_PASSWORD = 'e2e-admin-password'
export const STORAGE_STATE = 'test-results/.auth/admin.json'

import { defineConfig } from '@playwright/test';

// Usa a fixture sintética e o LLM fake, nunca dados, provedores ou bancos reais.
export default defineConfig({
  testDir: './tests',
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  use: {
    baseURL: 'http://localhost:5173',
    trace: 'on-first-retry',
  },
  webServer: [
    {
      command: 'uvicorn backend.main:app --port 8000',
      cwd: '../..',
      port: 8000,
      reuseExistingServer: !process.env.CI,
      env: {
        ...process.env,
        LLM_PROVIDER: 'fake',
        BIOTECPREDICT_DB_PATH: 'tests/fixtures/biotecpredict_teste.db',
        CHECKPOINT_DB_PATH: ':memory:',
        OBSERVABILIDADE_DB_PATH: 'tests/data/observabilidade_e2e.db',
        // Vazias para que o .env local não direcione os testes à produção.
        DATABASE_URL: '',
        INTERNAL_API_KEY: '',
        LANGSMITH_TRACING: 'false',
      },
    },
    {
      command: 'npm run dev -- --port 5173',
      cwd: '../../frontend',
      port: 5173,
      reuseExistingServer: !process.env.CI,
      env: { ...process.env },
    },
  ],
});

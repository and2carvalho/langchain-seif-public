import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import type { Plugin } from 'vite';

// A CSP só entra no build: o `vite dev` injeta um script inline de refresh que ela bloquearia.
const CSP = "default-src 'self'; connect-src 'self' http://127.0.0.1:* http://localhost:*; frame-src 'self' http://127.0.0.1:* http://localhost:*; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'";
const cspNoBuild = (): Plugin => ({
  name: 'studio-csp',
  apply: 'build',
  transformIndexHtml: (html) => html.replace('<meta charset="UTF-8" />', `<meta charset="UTF-8" />\n    <meta http-equiv="Content-Security-Policy" content="${CSP}" />`),
});

// O Studio só é servido em loopback. A porta é fixa para que a origem entre na allowlist CORS da API
// (LANGCHAIN_SEIF_API_ORIGENS_PERMITIDAS=http://127.0.0.1:5180), e o servidor recusa subir em outra.
export default defineConfig({
  plugins: [react(), cspNoBuild()],
  server: { host: '127.0.0.1', port: 5180, strictPort: true },
  preview: { host: '127.0.0.1', port: 5180, strictPort: true },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: ['src/test-setup.ts'],
    css: false,
  },
});

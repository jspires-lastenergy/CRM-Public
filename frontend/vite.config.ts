import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
const target = process.env.API_TARGET || 'http://127.0.0.1:8000';
export default defineConfig({
  plugins: [react()],
  server: { watch: { usePolling: true, interval: 300 }, host: '127.0.0.1', port: 3000, strictPort: true, proxy: {
    '/api': { target }, '/accounts': { target }, '/health': { target }, '/static': { target },
  }},
});

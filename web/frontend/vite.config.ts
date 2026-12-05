import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const viteCacheDir = process.env.VITE_CACHE_DIR || path.join('node_modules', '.vite');

export default defineConfig({
  plugins: [react()],
  cacheDir: viteCacheDir,
  build: {
    outDir: path.resolve(__dirname, '../dist'),
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks: {
          'vendor-react': ['react', 'react-dom', 'motion'],
          'vendor-ui': [
            '@radix-ui/react-dialog',
            '@radix-ui/react-popover',
            '@radix-ui/react-tooltip',
            '@radix-ui/react-dropdown-menu',
            '@radix-ui/react-switch',
            'cmdk',
            'lucide-react',
            'react-resizable-panels',
            'react-virtuoso',
          ],
          'vendor-echarts': ['echarts'],
        },
      },
    },
  },
  server: {
    port: 5178,
    proxy: {
      '/api': 'http://127.0.0.1:28798',
      '/media': 'http://127.0.0.1:28798',
    },
  },
  resolve: {
    conditions: ['browser'],
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    css: true,
  },
});

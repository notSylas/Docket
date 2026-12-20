import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
// Everything is bundled: the window never loads anything from a network.
export default defineConfig({ plugins: [react()], base: './', build: { target: 'safari16', outDir: 'dist', emptyOutDir: true, modulePreload: { polyfill: false }, assetsInlineLimit: 0 } });

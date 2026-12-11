import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

// 员工端：kpos.com。打包到 dist/app，和总后台分开部署
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const mock = mode === 'mock' || env.VITE_MOCK === '1';
  return {
    root: 'app',
    base: './', // hash 路由，放在任何子路径（如 kpos.com/pc/）都能打开
    envDir: '..',
    publicDir: mock ? fileURLToPath(new URL('./demo-media', import.meta.url)) : 'public',
    plugins: [react()],
    define: { __MOCK__: JSON.stringify(mock) },
    // 本地连正式服务器：VITE_API_PROXY=https://kpos.com。changeOrigin 让请求的 Host 是 kpos.com
    server: { port: 5173, proxy: { '^/api/': { target: env.VITE_API_PROXY || 'http://localhost:8000', changeOrigin: true, secure: true } } },
    preview: { port: 4173, proxy: { '^/api/': { target: env.VITE_API_PROXY || 'http://localhost:8000', changeOrigin: true, secure: true } } },
    build: { outDir: '../dist/app', emptyOutDir: true },
  };
});

import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import { defineConfig } from 'vite';

const rootDir = dirname(fileURLToPath(import.meta.url));

/** 后端地址：dev / preview 都可被环境变量覆盖，默认本地 FastAPI 8787。 */
const apiTarget = process.env.MULTIJ_API_TARGET || 'http://127.0.0.1:8787';
const previewApiTarget =
  process.env.MULTIJ_PREVIEW_API_TARGET || process.env.MULTIJ_API_TARGET || 'http://127.0.0.1:8787';

/**
 * 同源代理（/api + /openapi.json）。
 * - changeOrigin: false —— 保持 Host 头为前端地址，让后端下发的 HttpOnly Cookie 与
 *   SameSite 校验在开发/预览时按同源处理，SSE（text/event-stream）也直接可用。
 * - timeout / proxyTimeout 设为 0（不超时），避免长连接 SSE 被代理提前掐断。
 * - ws: false —— 本项目只用 SSE，不需要 WebSocket 升级。
 */
function apiProxy(target) {
  const entry = {
    target,
    changeOrigin: false,
    ws: false,
    timeout: 0,
    proxyTimeout: 0,
    // 显式关闭代理层缓冲，保证 text/event-stream 逐条下发。
    configure: (proxy) => {
      proxy.on('proxyReq', (proxyReq) => {
        proxyReq.setHeader('X-Forwarded-Prefix', '');
      });
      proxy.on('proxyRes', (proxyRes) => {
        const contentType = proxyRes.headers['content-type'] || '';
        if (String(contentType).includes('text/event-stream')) {
          proxyRes.headers['cache-control'] = 'no-cache, no-transform';
          proxyRes.headers['x-accel-buffering'] = 'no';
          delete proxyRes.headers['content-length'];
        }
      });
    },
  };
  return {
    '/api': entry,
    '/openapi.json': { target, changeOrigin: false, ws: false },
  };
}

export default defineConfig({
  root: rootDir,
  base: '/',
  publicDir: false,
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: false,
    proxy: apiProxy(apiTarget),
  },
  preview: {
    host: '127.0.0.1',
    port: 4173,
    strictPort: false,
    proxy: apiProxy(previewApiTarget),
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    target: ['es2022', 'chrome110', 'edge110', 'firefox110', 'safari16'],
    sourcemap: false,
    cssCodeSplit: false,
    assetsInlineLimit: 0,
    chunkSizeWarningLimit: 2048,
    rollupOptions: {
      output: {
        entryFileNames: 'assets/[name]-[hash].js',
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
      },
    },
  },
});

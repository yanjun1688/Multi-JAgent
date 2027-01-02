#!/usr/bin/env node
/*
 * 前端构建产物体积预算校验（frontend/scripts/check-bundle-budget.mjs）。
 *
 * 纯 Node ESM，只用 node: 内置模块，不引入任何第三方依赖；由 `npm run budget` 调用。
 * 校验对象是 `vite build` 产出的 frontend/dist：
 *   - 入口 JS：dist/assets/index-*.js 中最大的那个
 *   - 任意单 chunk JS：dist 下所有 .js 的最大值
 *   - CSS 合计
 *   - 图片合计（.jpg/.jpeg/.png/.webp/.avif/.svg）
 *   并且：dist 下不允许出现 sourcemap（.map 文件）
 *
 * 任一项超限 → 打印超限项并以退出码 1 结束。
 */
import { readdirSync, statSync } from 'node:fs';
import { dirname, extname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const distDir = join(projectRoot, 'dist');

const KIB = 1024;
// 阈值先放宽（尚未做懒加载 / 图片转 WebP），后续逐步收紧。
const LIMITS = {
  entryJs: 256 * KIB, // 262144 B
  anyChunk: 768 * KIB, // 786432 B
  cssTotal: 256 * KIB, // 262144 B
  imageTotal: 1024 * KIB, // 1048576 B（当前 home-backdrop.jpg ≈ 604 KiB）
};
const IMAGE_EXTS = new Set(['.jpg', '.jpeg', '.png', '.webp', '.avif', '.svg']);

function formatKib(bytes) {
  return `${(bytes / KIB).toFixed(1)} KiB`;
}

function walk(dir, out = []) {
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) walk(full, out);
    else out.push({ path: full, size: st.size });
  }
  return out;
}

let distOk = false;
try {
  distOk = statSync(distDir).isDirectory();
} catch {
  distOk = false;
}
if (!distOk) {
  console.error('未找到 frontend/dist：请先在 frontend/ 下执行 `npm run build`，再运行 `npm run budget`。');
  process.exit(1);
}

const files = walk(distDir);
const jsFiles = files.filter((f) => /\.m?js$/i.test(f.path));
const cssFiles = files.filter((f) => /\.css$/i.test(f.path));
const imageFiles = files.filter((f) => IMAGE_EXTS.has(extname(f.path).toLowerCase()));
const mapFiles = files.filter((f) => /\.map$/i.test(f.path));

const entryCandidates = jsFiles.filter((f) => /[\\/]assets[\\/]index-[^\\/]*\.js$/i.test(f.path));
const entryJs = entryCandidates.reduce((max, f) => (f.size > max ? f.size : max), 0);
const anyChunk = jsFiles.reduce((max, f) => (f.size > max ? f.size : max), 0);
const cssTotal = cssFiles.reduce((sum, f) => sum + f.size, 0);
const imageTotal = imageFiles.reduce((sum, f) => sum + f.size, 0);

const rows = [
  { label: 'entry-js', actual: entryJs, limit: LIMITS.entryJs },
  { label: 'max-chunk', actual: anyChunk, limit: LIMITS.anyChunk },
  { label: 'css-total', actual: cssTotal, limit: LIMITS.cssTotal },
  { label: 'image-total', actual: imageTotal, limit: LIMITS.imageTotal },
];

let failed = entryJs === 0;
const summary = rows
  .map((row) => {
    const over = row.actual > row.limit;
    if (over) failed = true;
    return `${row.label} ${formatKib(row.actual)}/${formatKib(row.limit)}${over ? ' OVER' : ''}`;
  })
  .join(' | ');
console.log(`bundle budget: ${summary} | sourcemaps=${mapFiles.length}`);

if (entryJs === 0) {
  console.error('未找到 dist/assets/index-*.js 入口产物，无法校验入口体积。');
}

for (const row of rows) {
  if (row.actual > row.limit) {
    console.error(`${row.label} 超限：${formatKib(row.actual)} > 上限 ${formatKib(row.limit)}`);
  }
}

if (mapFiles.length) {
  failed = true;
  console.error(`dist 下不允许存在 sourcemap 文件，实际找到 ${mapFiles.length} 个：`);
  for (const f of mapFiles) {
    console.error(`  - ${relative(projectRoot, f.path).replace(/\\/g, '/')}`);
  }
}

if (failed) {
  console.error('体积预算校验失败');
  process.exit(1);
}
console.log('体积预算校验通过');

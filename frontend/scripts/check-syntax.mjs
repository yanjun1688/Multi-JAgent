#!/usr/bin/env node
/*
 * 跨平台语法校验：遍历 src/ 下所有 .js 文件（以及 vite.config.js），
 * 逐个执行 `node --check`。Windows cmd.exe 下不能写 Unix shell 循环，
 * 因此用 Node 脚本实现，`npm run check` 直接调用本文件。
 */
import { spawnSync } from 'node:child_process';
import { readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative, resolve } from 'node:path';

const projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const targets = ['src', 'vite.config.js'];

function collectJsFiles(dir, out) {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === 'dist' || entry.startsWith('.')) continue;
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) collectJsFiles(full, out);
    else if (/\.(js|mjs)$/i.test(entry)) out.push(full);
  }
  return out;
}

const files = [];
for (const t of targets) {
  const full = join(projectRoot, t);
  let st;
  try {
    st = statSync(full);
  } catch {
    continue;
  }
  if (st.isDirectory()) collectJsFiles(full, files);
  else files.push(full);
}

files.sort();

let failed = 0;
for (const file of files) {
  const rel = relative(projectRoot, file).replace(/\\/g, '/');
  const res = spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' });
  if (res.status === 0) {
    console.log(`ok   ${rel}`);
  } else {
    failed += 1;
    console.error(`FAIL ${rel}`);
    process.stderr.write(res.stderr || '');
    process.stdout.write(res.stdout || '');
  }
}

if (failed > 0) {
  console.error(`\n语法校验失败：${failed}/${files.length} 个文件`);
  process.exit(1);
}
console.log(`\n语法校验通过：${files.length} 个文件`);

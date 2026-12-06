#!/usr/bin/env node
/**
 * build_bundles.mjs — Bundle slot_src/diagram.mjs and slot_src/chart.mjs into
 * zero-dependency single-file ESM bundles in scripts/lib/ using esbuild.
 */
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC_DIR = path.dirname(fileURLToPath(import.meta.url));
const SCRIPTS_DIR = path.dirname(SRC_DIR);
const SKILL_ROOT = path.dirname(SCRIPTS_DIR);
const REPO_ROOT = path.resolve(SKILL_ROOT, '..', '..');
const LIB_DIR = path.join(SCRIPTS_DIR, 'lib');

const MODULE_CANDIDATES = [
  process.env.PLANNERS_PROTOTYPE_NODE_MODULES,
  process.env.SLOT_NODE_MODULES,
  path.join(SRC_DIR, 'node_modules'),
  path.join(SCRIPTS_DIR, 'node_modules'),
  path.join(SKILL_ROOT, 'node_modules'),
  path.join(REPO_ROOT, '07-SkillLab', 'planners-board', 'prototype', 'node_modules'),
].filter(Boolean);

const nodeModulesDir = MODULE_CANDIDATES.find((dir) =>
  fs.existsSync(path.join(dir, 'esbuild', 'lib', 'main.js'))
);
if (!nodeModulesDir) {
  throw new Error(
    `esbuild not found in any node_modules candidate (${MODULE_CANDIDATES.join(', ')}); set PLANNERS_PROTOTYPE_NODE_MODULES`
  );
}
const esbuildPkg = path.join(nodeModulesDir, 'esbuild', 'lib', 'main.js');

const require = createRequire(import.meta.url);
const esbuild = require(esbuildPkg);

const BANNER_JS = [
  'import { createRequire as __slotCreateRequire } from "node:module";',
  'const require = __slotCreateRequire(import.meta.url);',
].join('\n');

const stubCanvasPlugin = {
  name: 'stub-optional-native-canvas',
  setup(build) {
    build.onResolve({ filter: /^canvas$/ }, () => ({
      path: 'canvas',
      namespace: 'empty-canvas-stub',
    }));
    build.onLoad({ filter: /.*/, namespace: 'empty-canvas-stub' }, () => ({
      contents: 'export default {}; export const createCanvas = undefined;',
      loader: 'js',
    }));
  },
};

fs.mkdirSync(LIB_DIR, { recursive: true });

await esbuild.build({
  entryPoints: [path.join(SRC_DIR, 'diagram.mjs')],
  outfile: path.join(LIB_DIR, 'slot_diagram.mjs'),
  bundle: true,
  platform: 'node',
  format: 'esm',
  target: 'node18',
  minify: true,
  nodePaths: [nodeModulesDir],
  banner: { js: BANNER_JS },
});
fs.chmodSync(path.join(LIB_DIR, 'slot_diagram.mjs'), 0o755);
console.log('[bundle] built scripts/lib/slot_diagram.mjs');

if (fs.existsSync(path.join(SRC_DIR, 'chart.mjs'))) {
  await esbuild.build({
    entryPoints: [path.join(SRC_DIR, 'chart.mjs')],
    outfile: path.join(LIB_DIR, 'slot_chart.mjs'),
    bundle: true,
    platform: 'node',
    format: 'esm',
    target: 'node18',
    minify: true,
    nodePaths: [nodeModulesDir],
    plugins: [stubCanvasPlugin],
    banner: { js: BANNER_JS },
  });
  fs.chmodSync(path.join(LIB_DIR, 'slot_chart.mjs'), 0o755);
  console.log('[bundle] built scripts/lib/slot_chart.mjs');
}

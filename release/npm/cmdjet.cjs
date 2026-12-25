#!/usr/bin/env node
'use strict';
const {spawn} = require('node:child_process');
const {join,dirname} = require('node:path');
const meta = require('./package.json');
const target = '@luckysolanki902/cmdjet-' + process.platform + '-' + process.arch;
let manifest;
try {
  if (!Object.hasOwn(meta.optionalDependencies, target)) throw Error();
  manifest = require.resolve(target + '/package.json');
  if (require(manifest).version !== meta.version) throw Error();
} catch {
  console.error('CmdJet needs matching platform dependencies. Install with --include=optional on macOS or glibc Linux (x64/arm64).');
  process.exit(1);
}
const child = spawn(join(dirname(manifest),'bin','cmdjet'),process.argv.slice(2),{stdio:'inherit'});
for (const signal of ['SIGINT','SIGTERM','SIGHUP']) {
  process.on(signal, () => { if (child.exitCode === null) child.kill(signal); });
}
child.once('error', err => { console.error(err.message); process.exitCode = 1; });
child.once('exit', (code, signal) => {
  process.exitCode = code ?? (128 + require('node:os').constants.signals[signal]);
});

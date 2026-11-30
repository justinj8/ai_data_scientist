#!/usr/bin/env node
// Bundle budget: the JavaScript the browser must fetch before first paint (the entry script plus every
// modulepreload link in dist/index.html) must stay within 350 kB gzipped, and none of it may contain Plotly.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const BUDGET = 350 * 1024;
const dist = join(dirname(fileURLToPath(import.meta.url)), "..", "dist");

let html;
try {
  html = readFileSync(join(dist, "index.html"), "utf8");
} catch {
  console.error("dist/index.html not found - run `npm run build` first.");
  process.exit(1);
}

const files = new Set();
for (const tag of html.match(/<(?:script|link)\b[^>]*>/g) ?? []) {
  const isEntry = /^<script\b/.test(tag) && /\btype=["']module["']/.test(tag);
  const isPreload = /^<link\b/.test(tag) && /\brel=["']modulepreload["']/.test(tag);
  if (!isEntry && !isPreload) continue;
  const url = tag.match(/\b(?:src|href)=["']([^"']+)["']/)?.[1];
  if (url) files.add(url.replace(/^\//, ""));
}
if (files.size === 0) {
  console.error("No entry script found in dist/index.html.");
  process.exit(1);
}

const rows = [];
let total = 0;
const plotlyFiles = [];
for (const file of files) {
  const source = readFileSync(join(dist, file));
  const gzip = gzipSync(source).length;
  total += gzip;
  rows.push({ file, raw: source.length, gzip });
  if (/plotly/i.test(file) || /plotly/i.test(source.toString("utf8"))) plotlyFiles.push(file);
}

const kb = (n) => `${(n / 1024).toFixed(1)} kB`;
const width = Math.max(4, ...rows.map((r) => r.file.length));
console.log(`${"file".padEnd(width)}  ${"raw".padStart(10)}  ${"gzip".padStart(10)}`);
for (const r of rows) console.log(`${r.file.padEnd(width)}  ${kb(r.raw).padStart(10)}  ${kb(r.gzip).padStart(10)}`);
console.log(`${"total".padEnd(width)}  ${"".padStart(10)}  ${kb(total).padStart(10)}  (budget ${kb(BUDGET)})`);

let failed = false;
if (total > BUDGET) {
  console.error(`FAIL: entry JavaScript is ${kb(total)} gzipped, over the ${kb(BUDGET)} budget.`);
  failed = true;
}
if (plotlyFiles.length > 0) {
  console.error(`FAIL: Plotly is in the entry bundle (${plotlyFiles.join(", ")}); it must load lazily.`);
  failed = true;
}
process.exit(failed ? 1 : 0);

// Open Notebook icon pipeline — one command regenerates every derivative from
// packaging/icons/open-notebook.svg:
//
//   packaging/icons/icon.icns        macOS bundle icon (Apple grid: 824/1024 squircle)
//   packaging/icons/icon.ico         Windows exe icon (compact grid, 16…256)
//   packaging/icons/icon-1024.png    preview / store asset (macOS grid)
//   packaging/icons/icon-512.png     preview (macOS grid)
//   frontend/src/app/favicon.ico     browser tab icon (compact grid, 16/32/48)
//   frontend/public/logo.svg         in-app / README mark (copy of the master)
//
// Usage: node packaging/icons/build_icons.mjs
// Needs frontend/node_modules/sharp, macOS `iconutil` (icns) and ImageMagick `magick` (ico).
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import path from "node:path";
import fs from "node:fs";
import os from "node:os";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "../..");
const require = createRequire(path.join(REPO, "frontend", "package.json"));
const sharp = require("sharp");

const MASTER = path.join(HERE, "open-notebook.svg");
const masterSvg = fs.readFileSync(MASTER, "utf8");

// Compact variant: zoom the viewBox so the squircle fills ~89 % of the tile.
// Windows/browsers don't add their own padding the way macOS does, so the
// Apple-grid master looks shrunken there.
const COMPACT_VIEWBOX = 'viewBox="48 48 928 928"';
const compactSvg = masterSvg.replace('viewBox="0 0 1024 1024"', COMPACT_VIEWBOX);
if (compactSvg === masterSvg) throw new Error("master viewBox not found — update COMPACT_VIEWBOX");

/** Render an SVG to an exactly `size`×`size` PNG (2× supersampled, lanczos downscale). */
async function render(svg, size) {
  const density = (72 * 2 * size) / 1024; // 2× supersampling relative to the 1024 grid
  const hi = await sharp(Buffer.from(svg), { density }).png().toBuffer();
  return sharp(hi).resize(size, size, { kernel: "lanczos3" }).png().toBuffer();
}

async function writePng(svg, size, file) {
  fs.writeFileSync(file, await render(svg, size));
  console.log(`  ${path.relative(REPO, file)}  (${size}px)`);
}

// macOS iconset — file names are mandated by `iconutil`.
const ICONSET = [
  ["icon_16x16.png", 16], ["icon_16x16@2x.png", 32],
  ["icon_32x32.png", 32], ["icon_32x32@2x.png", 64],
  ["icon_128x128.png", 128], ["icon_128x128@2x.png", 256],
  ["icon_256x256.png", 256], ["icon_256x256@2x.png", 512],
  ["icon_512x512.png", 512], ["icon_512x512@2x.png", 1024],
];
const ICO_SIZES = [256, 128, 64, 48, 32, 16];
const FAVICON_SIZES = [48, 32, 16];

async function buildIcns() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "open-notebook-icns-"));
  // iconutil insists on a folder literally named *.iconset
  const dir = path.join(tmp, "icon.iconset");
  fs.mkdirSync(dir);
  try {
    for (const [name, size] of ICONSET) fs.writeFileSync(path.join(dir, name), await render(masterSvg, size));
    const out = path.join(HERE, "icon.icns");
    execFileSync("iconutil", ["-c", "icns", dir, "-o", out]);
    console.log(`  ${path.relative(REPO, out)}  (${ICONSET.length} sizes, ${(fs.statSync(out).size / 1024).toFixed(0)} KB)`);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

async function buildIco(svg, sizes, out) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "open-notebook.ico-"));
  try {
    const files = [];
    for (const size of sizes) {
      const f = path.join(dir, `${size}.png`);
      fs.writeFileSync(f, await render(svg, size));
      files.push(f);
    }
    execFileSync("magick", [...files, out]);
    console.log(`  ${path.relative(REPO, out)}  (${sizes.join("/")}px, ${(fs.statSync(out).size / 1024).toFixed(0)} KB)`);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

async function main() {
  console.log("[icons] macOS grid (824/1024 squircle)");
  await writePng(masterSvg, 1024, path.join(HERE, "icon-1024.png"));
  await writePng(masterSvg, 512, path.join(HERE, "icon-512.png"));
  await buildIcns();

  console.log("[icons] compact grid (~89 % tile) — Windows exe + browser favicon");
  await buildIco(compactSvg, ICO_SIZES, path.join(HERE, "icon.ico"));
  await buildIco(compactSvg, FAVICON_SIZES, path.join(REPO, "frontend", "src", "app", "favicon.ico"));

  fs.copyFileSync(MASTER, path.join(REPO, "frontend", "public", "logo.svg"));
  console.log("  frontend/public/logo.svg  (master copy)");
  console.log("[icons] done");
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});

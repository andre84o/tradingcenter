import { cpSync, mkdirSync, existsSync } from "fs";
import { join, dirname } from "path";
import { fileURLToPath } from "url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = join(__dirname, "..");
const src = join(root, ".next", "standalone");
const dest = join(root, "src-tauri", "resources", "server");

if (!existsSync(src)) {
  console.error("ERROR: .next/standalone not found. Run with TAURI_BUILD=1 first.");
  process.exit(1);
}

mkdirSync(dest, { recursive: true });
cpSync(src, dest, { recursive: true });

// Copy static assets
cpSync(join(root, ".next", "static"), join(dest, ".next", "static"), { recursive: true });

// Copy public folder only if it exists
const publicSrc = join(root, "public");
if (existsSync(publicSrc)) {
  cpSync(publicSrc, join(dest, "public"), { recursive: true });
}

console.log("✓ Standalone server copied to src-tauri/resources/server");

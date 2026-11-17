import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import { build } from "vite";
import vue from "@vitejs/plugin-vue";

// Build only this module in memory. Do not touch dist, caches, routes or servers.
const root = fileURLToPath(new URL("../../../", import.meta.url));
const results = await build({
  root,
  configFile: false,
  plugins: [vue()],
  resolve: { alias: { "@": resolve(root, "src") } },
  css: { postcss: { plugins: [] } },
  build: {
    write: false,
    emptyOutDir: false,
    minify: false,
    lib: {
      entry: fileURLToPath(new URL("./index.vue", import.meta.url)),
      formats: ["es"]
    },
    rollupOptions: {
      external: [
        "vue",
        "vue-router",
        "element-plus",
        "@element-plus/icons-vue",
        "@/utils/http"
      ]
    }
  }
});
const outputs = [results].flat().flatMap(result => result.output);
assert.ok(
  outputs.some(
    item => item.type === "chunk" && item.code.includes("供应链工作台")
  )
);
assert.ok(
  outputs.some(item => item.type === "asset" && item.fileName.endsWith(".css"))
);
console.log(
  `Supply-chain module build passed: ${outputs.length} in-memory outputs; no files written.`
);

import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import vm from "node:vm";
import { mappedPublicImage } from "./publicImageRegistry.ts";

const source = stripTypeScriptTypes(readFileSync(new URL("imageDisplay.ts", import.meta.url), "utf8"))
  .replace(/^import .*;\s*/m, "").replace("export function", "function");
export const localProductImage = vm.runInNewContext(source + ";localProductImage", {
  URL, location: { origin: "https://portal.test" }, mappedPublicImage
});

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

// Load the actual read-only projection and its local dependencies, not a stub.
function load(path, modules = {}) {
  const exports = {};
  const code = ts.transpileModule(
    readFileSync(new URL(path, import.meta.url), "utf8"),
    { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }
  ).outputText;
  new Function("require", "exports", code)(name => {
    assert(Object.hasOwn(modules, name), `Unexpected projection import ${name}`);
    return modules[name];
  }, exports);
  return exports;
}
const execution = load("./execution-advice.ts");
export const { createShippingTracePrecheck } = load("./shipping-trace-precheck.ts", {
  "./purchase-trace-batch": load("./purchase-trace-batch.ts")
});
const metrics = load("./decision-stock-metrics.ts");
const quantities = load("./queue-quantity-columns.ts", {
  "./execution-advice": execution, "./decision-stock-metrics": metrics
});
export const executionColumns = load("./queue-execution-columns.ts", {
  "./execution-advice": execution,
  "./decision-stock-metrics": metrics,
  "./queue-quantity-columns": quantities,
  "./procurement-basis": load("./procurement-basis.ts")
});

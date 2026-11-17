/**
 * 开发者网站地图 · 源码扫描器
 * ============================
 * 产出「源码里能看出来的那半张地图」:静态路由 / 页面→API→端点 / 后端 router 与表 / 文档索引。
 *
 * 为什么是扫描而不是手写:全仓 1000+ 端点、100 个 router、150+ 张表,手写的地图第二周就会
 * 和代码对不上(CLAUDE.md:「文档腐烂比没文档更糟」)。这份地图在**构建期**重新生成,
 * 永远跟着代码走。
 *
 * ⚠️ 权限形态的东西**不在这里**:动态路由树、菜单 key、DB 驱动的工具/看板,都由页面在运行时
 * 向后端实时拿(/get-async-routes、/api/portal/menu-acl、/api/portal/me/portal)。
 * 源码里啃 Python 的 if 分支既脆又会过期,服务器自己说的才是真的。
 *
 * 【失败必须软着陆】整个扫描包在 try/catch 里,任何一段挂掉只让那一段变空 + 记一条 error,
 * 绝不能让前端构建失败 —— 这页只是个地图,不值得为它挡住发版。
 *
 * 用法:
 *   构建期:被 build/sitemap/plugin.ts 作为 vite 虚拟模块 `virtual:dev-sitemap` 调用
 *   命令行:node build/sitemap/scan.mjs        (打印 JSON 摘要,用于对账)
 */
import { readFileSync, readdirSync, statSync, existsSync } from "node:fs";
import { join, resolve, sep } from "node:path";

/**
 * 根目录必须**可传入**,不能只靠 import.meta.dirname:vite 会把 vite.config.ts 连同它的相对
 * import 一起打包到临时目录再执行,那时 import.meta.dirname 指的是临时目录,扫出来会是空的。
 * 直接用 node 跑时走默认值。
 */
let FE = resolve(import.meta.dirname, "../..");
let REPO = resolve(FE, "..");
let BE = join(REPO, "backend");

function setRoots(feRoot) {
  FE = feRoot ? resolve(feRoot) : FE;
  REPO = resolve(FE, "..");
  BE = join(REPO, "backend");
}

const rel = p => p.replace(REPO + sep, "").split(sep).join("/");

function walk(dir, test, out = []) {
  let names;
  try {
    names = readdirSync(dir);
  } catch {
    return out;
  }
  for (const name of names) {
    if (
      name === "node_modules" ||
      name === "__pycache__" ||
      name === "dist" ||
      name === ".git" ||
      name === "venv" ||
      name.startsWith(".")
    )
      continue;
    const p = join(dir, name);
    let st;
    try {
      st = statSync(p);
    } catch {
      continue;
    }
    if (st.isDirectory()) walk(p, test, out);
    else if (test(name)) out.push(p);
  }
  return out;
}

const read = p => {
  try {
    return readFileSync(p, "utf8");
  } catch {
    return "";
  }
};

const lineAt = (text, idx) => text.slice(0, idx).split("\n").length;

/* ────────────────────────────────────────────────────────────────────────────
 * 1. URL 归一化
 *
 * 前端 URL 有 4 类形态(实测:501 条 api/ 调用里 310 条是模板串、9 条是裸标识符):
 *   "/api/todos"                  字面量
 *   `/api/todos/${id}`            模板串        → /api/todos/{id}
 *   `${BASE}/shelves/${id}`       常量前缀      → 先展开 BASE 再归一
 *   BASE                          裸标识符      → 整条就是常量
 * 常量必须 **per-file** 解析:同名 BASE 在 15 个文件里值各不相同。
 * ──────────────────────────────────────────────────────────────────────────── */

/** 从一个源文件里抽出 URL 前缀常量表(含两跳派生常量与空串常量) */
function constTable(text) {
  const t = {};
  // 行尾允许跟注释 —— disc/exam/mbti 那三个空串常量写的就是 `const BASE = ""; // 同源`,
  // 不放过注释的话这三个模块 19 个端点会全部变成「URL 不可解」。
  for (const m of text.matchAll(/^const\s+([A-Za-z_$][\w$]*)\s*=\s*"([^"]*)";?\s*(?:\/\/.*)?$/gm)) {
    // 只收 URL 常量:/ 开头,或空串(三个测评模块写成 `${BASE}/api/...`)
    if (m[2].startsWith("/") || m[2] === "") t[m[1]] = m[2];
  }
  // 派生常量:const SHELVES = `${BASE}/shelves`
  for (const m of text.matchAll(
    /^const\s+([A-Za-z_$][\w$]*)\s*=\s*`\$\{([A-Za-z_$][\w$]*)\}([^`]*)`;?\s*(?:\/\/.*)?$/gm
  )) {
    if (t[m[2]] !== undefined) t[m[1]] = t[m[2]] + m[3];
  }
  return t;
}

/** 把一个 URL 表达式(带引号/反引号/裸标识符)归一成 /api/x/{id} 形态;不可解时返回 null */
export function normUrl(raw, consts) {
  if (!raw) return null;
  let s = raw.trim();
  const quoted = /^[`"']/.test(s);
  if (quoted) s = s.slice(1, -1);
  else if (consts[s] !== undefined) s = consts[s];
  else return null; // 运行时才知道的 URL(函数形参 / 响应里带回来的代理地址)

  s = s.replace(/\$\{([A-Za-z_$][\w$]*)\}/g, (m, k) =>
    consts[k] !== undefined ? consts[k] : m
  );
  s = s.replace(/\$\{\s*encodeURIComponent\(([^)]*)\)\s*\}/g, "{$1}");
  s = s.replace(/\$\{([^{}]*)\}/g, (m, expr) => {
    const name = expr
      .trim()
      .replace(/\.value\b/g, "")
      .replace(/^.*[.[]/, "")
      .replace(/[^\w]/g, "");
    return "{" + (name || "x") + "}";
  });
  // 嵌套模板串 / 三元表达式会在这里留下残渣(全仓仅 1 处),在第一个非法字符处截断
  const cut = s.search(/[`$\s'"]/);
  if (cut > 0) s = s.slice(0, cut);
  // 紧跟在非 / 之后的占位符不是路径段,是拼在尾巴上的 query(`.../image${qs}`),
  // 留着它会让这条边永远匹配不上后端端点 —— 从那里截掉
  s = s.replace(/([^/])\{[^}]*\}.*$/, "$1");
  if (!s.startsWith("/")) return null;
  return s.replace(/\?$/, "");
}

/** URL 用于跨端匹配的形态:路径参数一律抹成 {} ,并丢掉 query */
const matchKey = u => u.split("?")[0].replace(/\{[^}]*\}/g, "{}").replace(/\/$/, "");

/**
 * 两端逐段比对,`{}` 是通配。**两边都要能当通配**:
 *   后端 `/api/grid-sheets/{sheet}/grid` ↔ 前端写死的 `/api/grid-sheets/daily-sales/grid`
 *   前端 `/api/supply-chain/tasks/{id}/{action}` ↔ 后端写死的 `.../{id}/approve`
 * 只按字符串相等匹配,这两类边在地图上会全部断掉(实测各影响 11 条与 1 条)。
 */
export function pathLike(a, b) {
  if (a === b) return true;
  const x = a.split("/");
  const y = b.split("/");
  if (x.length !== y.length) return false;
  return x.every((seg, i) => seg === y[i] || seg === "{}" || y[i] === "{}");
}

/* ────────────────────────────────────────────────────────────────────────────
 * 2. 前端 API 调用抽取(4 种调用形态 + 1 种写在 template 属性里的)
 *
 * 形态分布实测:http.request 533 次(其中 src/api/ 501)、http.get/post 简写 33 次(全在 views/)、
 * 裸 axios 20 次(exam/disc/mbti 三个测评模块刻意不走门户拦截器)、fetch 25 次(下载 blob / NDJSON 流)。
 * 只写 http.request 一条规则,会把整个 system/* 后台管理页漏光。
 * ──────────────────────────────────────────────────────────────────────────── */
function extractCalls(text, consts) {
  const calls = [];
  const push = (method, rawUrl, idx, via) => {
    const url = normUrl(rawUrl, consts);
    if (!url) {
      calls.push({ method, url: null, raw: rawUrl.slice(0, 60), line: lineAt(text, idx), via });
      return;
    }
    calls.push({ method: method.toUpperCase(), url, line: lineAt(text, idx), via });
  };

  // 泛型必须用 [\s\S]*? —— 有 17 处泛型是跨行的内联对象类型,用 <.*?> 会整条漏掉
  for (const m of text.matchAll(
    /http\.request(?:<[\s\S]*?>)?\(\s*["']([a-z]+)["']\s*,\s*(`[^`]*`|"[^"]*"|'[^']*'|[A-Za-z_$][\w$]*)/g
  ))
    push(m[1], m[2], m.index, "http.request");

  for (const m of text.matchAll(
    /http\.(get|post|put|delete|patch)\s*(?:<[\s\S]*?>)?\s*\(\s*(`[^`]*`|"[^"]*")/g
  ))
    push(m[1], m[2], m.index, "http.简写");

  for (const m of text.matchAll(
    /axios\s*\.\s*(get|post|put|delete|patch)\s*(?:<[\s\S]*?>)?\s*\(\s*(`[^`]*`|"[^"]*")/g
  ))
    push(m[1], m[2], m.index, "axios");

  // fetch 的 method 不在第一参数里,在紧跟的 options 对象;没写就是 GET
  for (const m of text.matchAll(/\bfetch\(\s*(`[^`]*`|"[^"]*")/g)) {
    const tail = text.slice(m.index, m.index + 260);
    const mm = tail.match(/method:\s*["'](\w+)["']/);
    push(mm ? mm[1] : "get", m[1], m.index, "fetch");
  }

  // 唯一一类写在 <template> 而不是 <script> 里的 API URL(BulkImportButton 的 props)。
  // 属性值本身不带引号,要补上才能走同一套归一化;方法记 ANY —— 下载模板是 GET、导入是 POST,
  // 写在属性里看不出来,硬猜一个会让它匹配不上后端。
  for (const m of text.matchAll(/:?(?:template-url|import-url)="(`?[^"]*`?)"/g)) {
    const v = m[1];
    push("any", v.startsWith("`") ? v : `"${v}"`, m.index, "template 属性");
  }

  return calls;
}

/* ────────────────────────────────────────────────────────────────────────────
 * 3. 前端静态路由(src/router/modules/*.ts)
 * ──────────────────────────────────────────────────────────────────────────── */
function scanStaticRoutes() {
  const dir = join(FE, "src/router/modules");
  const routes = [];
  for (const file of walk(dir, n => n.endsWith(".ts"))) {
    const text = read(file);
    const f = rel(file);

    for (const m of text.matchAll(
      /component:\s*\(\)\s*=>\s*import\(\s*"(@\/(?:views|layout)\/[^"]+)"\s*\)/g
    )) {
      const before = text.slice(Math.max(0, m.index - 700), m.index);
      // 该叶子对象自己的那段(从最近一个 { 起),避免把父路由的 path/name 抓过来
      const seg = before.slice(before.lastIndexOf("{"));
      const path = [...seg.matchAll(/path:\s*"([^"]+)"/g)].pop()?.[1];
      if (!path) continue;
      const name = [...seg.matchAll(/name:\s*"([^"]+)"/g)].pop()?.[1] ?? "";
      const after = text.slice(m.index, m.index + 500);
      const title =
        after.match(/title:\s*"([^"]*)"/)?.[1] ??
        after.match(/title:\s*\$t\("([^"]*)"\)/)?.[1] ??
        "";
      const comp = m[1].replace(/^@\//, "").replace(/\.vue$/, "");
      routes.push({
        path,
        name,
        title,
        view: comp.startsWith("views/") ? comp.slice(6) : comp,
        isLayoutComp: !comp.startsWith("views/"),
        // 绝大多数静态路由都写了 showLink: false(入口由工具表/后端下发控制),没写才是进菜单的
        showLink: !/showLink:\s*false/.test(after),
        devOnly: before.slice(-320).includes("import.meta.env.DEV"),
        file: f,
        line: lineAt(text, m.index)
      });
    }

    // 纯 redirect 兼容路由(无 component):/portal/admin/tools 等
    for (const m of text.matchAll(
      /path:\s*"([^"]+)",\s*name:\s*"([^"]+)",\s*redirect:\s*"([^"]+)"/g
    ))
      routes.push({
        path: m[1],
        name: m[2],
        title: text.slice(m.index, m.index + 300).match(/title:\s*"([^"]*)"/)?.[1] ?? "",
        view: "",
        redirect: m[3],
        showLink: !/showLink:\s*false/.test(text.slice(m.index, m.index + 300)),
        file: f,
        line: lineAt(text, m.index)
      });
  }

  // 404 兜底不在 modules/ 里,是动态路由注册完才 addRoute 上去的
  const utils = read(join(FE, "src/router/utils.ts"));
  if (utils.includes("addPathMatch"))
    routes.push({
      path: "/:pathMatch(.*)*",
      name: "PageNotFound",
      title: "404 兜底",
      view: "error/404",
      showLink: false,
      file: "pure-admin-thin/src/router/utils.ts",
      line: lineAt(utils, utils.indexOf("addPathMatch"))
    });

  return routes;
}

/* ────────────────────────────────────────────────────────────────────────────
 * 4. src/api/*.ts —— 模块 → 导出函数 → 端点
 *
 * 导出形态 4 种:箭头(463)、function(47)、泛型箭头(2)、命名空间对象(10 个,页面写成 examApi.submit())。
 * 这里把「最近一个导出名」挂到随后的调用上,命名空间对象内部的调用会挂到对象名下 —— 对地图够用。
 * ──────────────────────────────────────────────────────────────────────────── */
function scanApiModules() {
  const dir = join(FE, "src/api");
  const mods = [];
  for (const file of walk(dir, n => n.endsWith(".ts"))) {
    const text = read(file);
    const name = file.split(sep).pop().replace(/\.ts$/, "");
    const consts = constTable(text);

    // 导出名 → 起始偏移,用于把调用归到函数上
    const exports = [];
    for (const m of text.matchAll(
      /^export\s+(?:const\s+([A-Za-z0-9_$]+)\s*=|(?:async\s+)?function\s+([A-Za-z0-9_$]+))/gm
    ))
      exports.push({ name: m[1] || m[2], at: m.index });

    const calls = extractCalls(text, consts).map(c => {
      const owner = [...exports].reverse().find(e => e.at < textIndexOfLine(text, c.line));
      return { ...c, fn: owner ? owner.name : "" };
    });

    mods.push({
      name,
      file: rel(file),
      consts,
      exportCount: exports.length,
      calls
    });
  }
  return mods;
}

/** 行号 → 字符偏移(extractCalls 只回了行号,这里换算回去做归属) */
function textIndexOfLine(text, line) {
  let idx = 0;
  for (let i = 1; i < line; i++) {
    const n = text.indexOf("\n", idx);
    if (n < 0) return idx;
    idx = n + 1;
  }
  return idx;
}

/* ────────────────────────────────────────────────────────────────────────────
 * 5. 页面 → 用了哪些 api 模块 / 自己直连了哪些端点
 * ──────────────────────────────────────────────────────────────────────────── */
function scanViews() {
  const views = [];
  const roots = [join(FE, "src/views"), join(FE, "src/components")];
  for (const root of roots) {
    for (const file of walk(root, n => n.endsWith(".vue") || n.endsWith(".ts"))) {
      if (file.endsWith(".test.ts")) continue;
      const text = read(file);
      const consts = constTable(text);

      const imports = [];
      for (const m of text.matchAll(
        /import\s+(?:type\s+)?\{([^}]*)\}\s+from\s+"@\/api\/([A-Za-z0-9_-]+)"/g
      ))
        imports.push({
          module: m[2],
          names: m[1]
            .split(",")
            .map(s => s.trim().replace(/^type\s+/, "").split(/\s+as\s+/)[0])
            .filter(Boolean)
        });
      // 全仓唯一一处 `import * as api from "@/api/ops-opening"` —— 漏了它这页会整片空白
      for (const m of text.matchAll(
        /import\s+\*\s+as\s+\w+\s+from\s+"@\/api\/([A-Za-z0-9_-]+)"/g
      ))
        imports.push({ module: m[1], names: [], namespace: true });

      const direct = extractCalls(text, consts);
      if (!imports.length && !direct.length) continue;

      const p = rel(file);
      views.push({
        key: p
          .replace("pure-admin-thin/src/views/", "")
          .replace("pure-admin-thin/src/", "")
          .replace(/\.(vue|ts)$/, ""),
        file: p,
        kind: p.includes("/src/views/") ? "view" : "component",
        imports,
        direct
      });
    }
  }
  return views;
}

/* ────────────────────────────────────────────────────────────────────────────
 * 6. 后端:include_router 清单 → router 对象 → 前缀 → 端点 / 表 / 静态挂载
 * ──────────────────────────────────────────────────────────────────────────── */
function scanBackend() {
  const out = {
    routers: [],
    endpoints: [],
    tables: [],
    mounts: [],
    notes: []
  };
  if (!existsSync(BE)) {
    out.notes.push("backend/ 目录不存在(可能是只检出前端的构建环境),后端半张图为空");
    return out;
  }

  const mainPy = read(join(BE, "main.py"));

  // 括号包起来的多行 import 先拍平成一行,否则 assembly 那两个 router 解析不到
  //   from purchase_warehouse.assembly.router import (
  //       issue_router as warehouse_assembly_issue_router, …)
  const flatImports = mainPy.replace(
    /^(from\s+[\w.]+\s+import\s*)\(([\s\S]*?)\)/gm,
    (_m, head, body) => head + body.replace(/\s*\n\s*/g, " ")
  );

  // 变量别名 → (模块路径, 符号)
  const alias = new Map();
  for (const m of flatImports.matchAll(/^from\s+([\w.]+)\s+import\s+(.+)$/gm)) {
    for (const part of m[2].split(",")) {
      const as = part.trim().match(/^([\w]+)(?:\s+as\s+([\w]+))?$/);
      if (as) alias.set(as[2] || as[1], { module: m[1], symbol: as[1] });
    }
  }

  const included = [...mainPy.matchAll(/^app\.include_router\(\s*([\w]+)\s*\)/gm)].map(m => ({
    var: m[1],
    line: lineAt(mainPy, m.index)
  }));

  // 全仓 .py 一次读完,建立 文件 → router 对象表
  const pyFiles = walk(BE, n => n.endsWith(".py"));
  const fileText = new Map();
  const routerObjs = new Map(); // "relpath::objName" -> {prefix, tags, file, line}
  for (const file of pyFiles) {
    const text = read(file);
    // `@app.` 这条不能少:main.py 里 5 个根级端点(/、/healthz、数据库配置三条)不含 "APIRouter" 字样,
    // 只按 APIRouter 预筛会把整个 main.py 滤掉。
    if (!/APIRouter|@router|@app\.|__tablename__/.test(text)) continue;
    fileText.set(file, text);
    // 模块级字符串常量 —— assembly 的两个 router 写的是 prefix=_PREFIX,只认字面量会把
    // 它们的前缀当成空串,整个云仓组装模块在地图上就断了
    const pyConst = {};
    for (const m of text.matchAll(/^([A-Za-z_]\w*)\s*=\s*["']([^"']*)["']\s*$/gm))
      pyConst[m[1]] = m[2];

    for (const m of text.matchAll(/^([A-Za-z_]\w*)\s*=\s*APIRouter\(/gm)) {
      const args = balanced(text, m.index + m[0].length - 1);
      const litPrefix = args.match(/prefix\s*=\s*["']([^"']*)["']/)?.[1];
      const varPrefix = args.match(/prefix\s*=\s*([A-Za-z_]\w*)/)?.[1];
      routerObjs.set(rel(file) + "::" + m[1], {
        obj: m[1],
        prefix: litPrefix ?? (varPrefix ? (pyConst[varPrefix] ?? "") : ""),
        tags: args.match(/tags\s*=\s*\[([^\]]*)\]/)?.[1]?.replace(/["']/g, "").trim() ?? "",
        hasDeps: /dependencies\s*=\s*\[/.test(args),
        file: rel(file),
        line: lineAt(text, m.index)
      });
    }
  }

  // include_router 的变量 → 定义文件里的 router 对象
  for (const inc of included) {
    const a = alias.get(inc.var);
    let defFile = "";
    let obj = null;
    if (a) {
      const guess = join(BE, ...a.module.split(".")) + ".py";
      const guessPkg = join(BE, ...a.module.split("."), "__init__.py");
      defFile = existsSync(guess) ? guess : existsSync(guessPkg) ? guessPkg : "";
      if (defFile) obj = routerObjs.get(rel(defFile) + "::" + a.symbol) ?? null;
    }
    out.routers.push({
      var: inc.var,
      // router 对象名 —— 一个文件里可能有 2-3 个 router 对象(qc 有 3 个),
      // 端点要按 (文件, 对象名) 才能归到正确的 router 上,只按文件会串
      obj: a ? a.symbol : "",
      includeLine: inc.line,
      module: a ? a.module : "",
      moduleDir: a ? a.module.split(".")[0] : "",
      file: obj ? obj.file : defFile ? rel(defFile) : "",
      line: obj ? obj.line : 0,
      prefix: obj ? obj.prefix : "",
      tags: obj ? obj.tags : "",
      resolved: !!obj
    });
  }

  // 端点:装饰器可能多行、中间可能夹 @cached_endpoint 之类的装饰器
  for (const [file, text] of fileText) {
    const objs = new Map();
    for (const [k, v] of routerObjs) if (k.startsWith(rel(file) + "::")) objs.set(v.obj, v);

    for (const m of text.matchAll(
      /^@([A-Za-z_]\w*)\.(get|post|put|delete|patch|head|options|api_route)\(\s*\n?\s*["']([^"']*)["']/gm
    )) {
      const owner = objs.get(m[1]);
      const isApp = m[1] === "app";
      if (!owner && !isApp) continue;
      // 装饰器之后的第一个 def(中间可能还有别的装饰器)
      const tail = text.slice(m.index, m.index + 3000);
      const fn = tail.match(/^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\(/m)?.[1] ?? "";
      const prefix = owner ? owner.prefix : "";
      const full = (prefix + m[3]) || prefix || m[3];
      out.endpoints.push({
        method: m[2] === "api_route" ? "ANY" : m[2].toUpperCase(),
        path: full,
        fn,
        obj: m[1],
        file: rel(file),
        line: lineAt(text, m.index),
        module: moduleOf(rel(file))
      });
    }

    for (const m of text.matchAll(/^\s*__tablename__\s*=\s*["']([^"']+)["']/gm)) {
      const before = text.slice(0, m.index);
      const cls = [...before.matchAll(/^class\s+(\w+)\s*\(/gm)].pop()?.[1] ?? "";
      out.tables.push({
        table: m[1],
        cls,
        file: rel(file),
        line: lineAt(text, m.index),
        module: moduleOf(rel(file))
      });
    }
  }

  for (const m of mainPy.matchAll(/app\.mount\(\s*["']([^"']+)["']/g))
    out.mounts.push({ url: m[1], line: lineAt(mainPy, m.index) });

  return out;
}

/** backend/xxx/yyy.py → xxx ;backend/zzz.py → zzz */
function moduleOf(relPath) {
  const parts = relPath.replace(/^backend\//, "").split("/");
  return parts.length > 1 ? parts[0] : parts[0].replace(/\.py$/, "");
}

/** 从 openIdx(一个左括号)起做括号配平,返回括号内的文本 */
function balanced(text, openIdx) {
  let depth = 0;
  for (let i = openIdx; i < text.length && i < openIdx + 4000; i++) {
    const c = text[i];
    if (c === "(") depth++;
    else if (c === ")") {
      depth--;
      if (depth === 0) return text.slice(openIdx + 1, i);
    }
  }
  return "";
}

/* ────────────────────────────────────────────────────────────────────────────
 * 7. 文档索引:PROJECT_DOCUMENTATION.md §四 速查表 + docs/modules/
 * ──────────────────────────────────────────────────────────────────────────── */
function scanDocs() {
  const doc = read(join(REPO, "PROJECT_DOCUMENTATION.md"));
  const rows = [];
  const lines = doc.split("\n");
  const start = lines.findIndex(l => /^##\s*四、/.test(l));
  if (start >= 0) {
    for (let i = start; i < lines.length; i++) {
      const l = lines[i];
      if (!l.startsWith("|")) {
        if (rows.length) break;
        continue;
      }
      if (/^\|\s*-+/.test(l) || /^\|\s*Router\s*\|/.test(l)) continue;
      const cells = l.split("|").slice(1, -1);
      if (cells.length < 4) continue;
      const tokens = [...cells[0].matchAll(/`([^`]+)`/g)].map(m => m[1]);
      rows.push({
        tokens: tokens.flatMap(t => t.split("/").map(s => s.trim()).filter(Boolean)),
        raw: cells[0].trim(),
        prefix: cells[1].trim().replace(/`/g, ""),
        duty: summarize(cells[2].trim()),
        dutyFull: cells[2].trim(),
        links: [...cells[3].matchAll(/\[([^\]]+)\]\(([^)]+)\)/g)].map(m => ({
          text: m[1].replace(/`/g, ""),
          href: m[2]
        }))
      });
    }
  }

  const moduleDocs = walk(join(REPO, "docs/modules"), n => n.endsWith(".md")).map(f =>
    f.split(sep).pop().replace(/\.md$/, "")
  );
  return { rows, moduleDocs };
}

/** §四 第 3 列名叫「一句话职责」但最长的一格有 2000+ 字,这里截出真正的一句话 */
function summarize(s) {
  let t = s.replace(/\*\*/g, "").replace(/`/g, "").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1");
  const cut = t.search(/[:：;；。]/);
  if (cut > 8) t = t.slice(0, cut);
  return t.length > 64 ? t.slice(0, 64) + "…" : t;
}

/* ────────────────────────────────────────────────────────────────────────────
 * 8. 汇总 + 体检
 * ──────────────────────────────────────────────────────────────────────────── */
export function scan(feRoot) {
  setRoots(feRoot);
  const errors = [];
  const safe = (label, fn, fallback) => {
    try {
      return fn();
    } catch (e) {
      errors.push(`${label}: ${e && e.message ? e.message : String(e)}`);
      return fallback;
    }
  };

  const staticRoutes = safe("静态路由", scanStaticRoutes, []);
  const apiModules = safe("api 模块", scanApiModules, []);
  const views = safe("页面", scanViews, []);
  const backend = safe("后端", scanBackend, { routers: [], endpoints: [], tables: [], mounts: [], notes: [] });
  const docs = safe("文档索引", scanDocs, { rows: [], moduleDocs: [] });

  // ── 端点两侧对账 ──
  const beByKey = new Map();
  for (const e of backend.endpoints) {
    const k = e.method + " " + matchKey(e.path);
    if (!beByKey.has(k)) beByKey.set(k, e);
  }
  const bePrefixes = backend.routers
    .filter(r => r.prefix)
    .sort((a, b) => b.prefix.length - a.prefix.length);

  // 精确键失配时再退到逐段通配比对(只在同方法或 ANY 里找,避免 GET 撞上同路径的 DELETE)
  const beList = backend.endpoints.map(e => ({ e, key: matchKey(e.path) }));
  const fuzzy = (method, key) =>
    beList.find(
      x => (x.e.method === method || x.e.method === "ANY" || method === "ANY") && pathLike(x.key, key)
    )?.e ?? null;

  const feCalls = [];
  const seenFe = new Set();
  const addCall = (c, owner) => {
    if (!c.url || !c.url.startsWith("/api")) return;
    const k = matchKey(c.url);
    const hit =
      beByKey.get(c.method + " " + k) || beByKey.get("ANY " + k) || fuzzy(c.method, k);
    const router = bePrefixes.find(r => c.url.startsWith(r.prefix));
    feCalls.push({
      method: c.method,
      url: c.url,
      owner,
      fn: c.fn || "",
      via: c.via,
      matched: !!hit,
      router: router ? router.var : "",
      module: router ? router.moduleDir : hit ? hit.module : ""
    });
    // 记的是命中的那条后端端点本身(file:line),不是 URL 字符串 —— 逐段通配匹配上的那些,
    // URL 两边本来就长得不一样
    if (hit) seenFe.add(hit.file + ":" + hit.line);
  };
  for (const m of apiModules) for (const c of m.calls) addCall(c, "api/" + m.name);
  for (const v of views) for (const c of v.direct) addCall(c, v.key);

  const docTokens = new Set(docs.rows.flatMap(r => r.tokens));
  const beModules = new Set(backend.routers.map(r => r.moduleDir).filter(Boolean));

  const health = [];
  const addH = (kind, severity, title, items) =>
    items.length && health.push({ kind, severity, title, count: items.length, items });

  addH(
    "doc",
    "warn",
    "已注册的 router 不在 PROJECT_DOCUMENTATION.md §四 速查表里",
    backend.routers.filter(r => !docTokens.has(r.var)).map(r => `${r.var}  ${r.prefix || "(无前缀)"}`)
  );
  addH(
    "doc",
    "info",
    "§四 表里有、但 main.py 没有同名 include_router(可能是模块名或已下线)",
    docs.rows
      .filter(r => r.tokens.length && !r.tokens.some(t => backend.routers.some(x => x.var === t)))
      .map(r => `${r.raw}  ${r.prefix}`)
  );
  addH(
    "doc",
    "warn",
    "后端模块没有 docs/modules/ 文档",
    // 单文件 router(warehouse_bi_router.py)的模块名带 _router 后缀,文档名不带 —— 两种都试
    [...beModules]
      .filter(m => !docs.moduleDocs.includes(m) && !docs.moduleDocs.includes(m.replace(/_router$/, "")))
      .sort()
  );
  addH(
    "api",
    "danger",
    "前端调了、后端找不到同名端点(路径参数已抹平后仍对不上)",
    feCalls.filter(c => !c.matched).map(c => `${c.method} ${c.url}   ← ${c.owner}`)
  );
  addH(
    "api",
    "info",
    "后端端点门户前端没调用(可能给 legacy HTML / 外部系统用,不等于死代码)",
    backend.endpoints
      .filter(e => e.path.startsWith("/api") && !seenFe.has(e.file + ":" + e.line))
      .map(e => `${e.method} ${e.path}   ${e.module}`)
  );
  addH(
    "scan",
    "info",
    "URL 静态不可解(函数形参 / 响应里带回来的地址),地图上画不出这几条边",
    [
      ...apiModules.flatMap(m => m.calls.filter(c => !c.url).map(c => `api/${m.name}:${c.line}  ${c.raw}`)),
      ...views.flatMap(v => v.direct.filter(c => !c.url).map(c => `${v.key}:${c.line}  ${c.raw}`))
    ]
  );
  addH(
    "scan",
    "warn",
    "include_router 的变量没能解析到 APIRouter 定义",
    backend.routers.filter(r => !r.resolved).map(r => `${r.var}  (main.py:${r.includeLine})`)
  );

  return {
    scannedAt: new Date().toISOString(),
    errors: [...errors, ...backend.notes],
    staticRoutes,
    apiModules: apiModules.map(m => ({
      name: m.name,
      file: m.file,
      exportCount: m.exportCount,
      calls: m.calls.map(c => ({ method: c.method, url: c.url, fn: c.fn, via: c.via, line: c.line }))
    })),
    views: views.map(v => ({
      key: v.key,
      file: v.file,
      kind: v.kind,
      imports: v.imports,
      direct: v.direct.map(c => ({ method: c.method, url: c.url, via: c.via, line: c.line }))
    })),
    backend,
    docs,
    feCalls,
    health,
    stats: {
      staticRoutes: staticRoutes.length,
      apiModules: apiModules.length,
      views: views.length,
      routers: backend.routers.length,
      endpoints: backend.endpoints.length,
      tables: backend.tables.length,
      feCalls: feCalls.length,
      matchedCalls: feCalls.filter(c => c.matched).length
    }
  };
}

// 直接 node 跑:打印统计摘要,用来和实测数对账
if (process.argv[1] && process.argv[1].endsWith("scan.mjs")) {
  const r = scan();
  console.log(JSON.stringify({ stats: r.stats, errors: r.errors, health: r.health.map(h => `${h.title}: ${h.count}`) }, null, 2));
}

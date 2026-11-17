/**
 * scan.mjs 是纯 JS(要能被 node 直接跑),而 tsconfig 是 allowJs:false ——
 * 没有这份声明,vite.config.ts 一路 import 过来会让 `pnpm typecheck` 的 tsc 段直接报错,
 * 而 typecheck 是 `tsc && vue-tsc`:tsc 挂了 vue-tsc 根本不会跑,.vue 的错误会集体消失。
 */
export declare function scan(feRoot?: string): SitemapData;
export declare function normUrl(raw: string, consts: Record<string, string>): string | null;
export declare function pathLike(a: string, b: string): boolean;

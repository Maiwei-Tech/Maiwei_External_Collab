// 注:ACL 重构后(2026-05)删除了 ./auth 和 ./perms 两个指令。
// 原 v-auth / v-perms 全代码库零引用,且数据源(store.permissions)硬编码全权限,
// 即使被引用也永远 true。前端权限完全由动态路由 + 菜单 ACL 控制,不再需要按钮级指令。
export * from "./copy";
export * from "./longpress";
export * from "./optimize";
export * from "./ripple";

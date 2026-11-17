import { getPluginsList } from "./build/plugins";
import { include, exclude } from "./build/optimize";
import { type UserConfigExport, type ConfigEnv, loadEnv } from "vite";
import {
  root,
  alias,
  wrapperEnv,
  pathResolve,
  __APP_INFO__
} from "./build/utils";

export default ({ mode }: ConfigEnv): UserConfigExport => {
  const {
    VITE_CDN,
    VITE_PORT,
    VITE_COMPRESSION,
    VITE_PUBLIC_PATH,
    VITE_API_TARGET
  } = wrapperEnv(loadEnv(mode, root));
  return {
    base: VITE_PUBLIC_PATH,
    root,
    resolve: {
      alias
    },
    // 服务端渲染
    server: {
      // 端口号
      port: VITE_PORT,
      // IPv6 unspecified address is dual-stack on Windows: localhost (::1)
      // no longer waits for an IPv4 fallback, while LAN/DDNS IPv4 still works.
      host: "::",
      // DDNS / 反代域名白名单 — Vite 默认按 Host 头做 DNS-rebinding 防护,
      // 经 internal.example.invalid 转发进来的请求 Host 不是 localhost,需显式放行,
      // 否则 Vite 返回 "Blocked request. This host is not allowed."
      allowedHosts: ["internal.example.invalid"],
      // 本地跨域代理 https://cn.vitejs.dev/config/server-options.html#server-proxy
      proxy: {
        "/music": {
          target: VITE_API_TARGET,
          changeOrigin: false
        },
        "/api": {
          target: VITE_API_TARGET,
          changeOrigin: true,
          // changeOrigin 会把 Host 改写成 localhost:8008,后端用请求 origin 拼的
          // 外链(飞书卡片「打开详情」等)就全成了 localhost。把浏览器原始 Host
          // 透传给后端,链接自动跟随实际访问域名(internal.example.invalid 等)。
          configure(proxy) {
            proxy.on("proxyReq", (proxyReq, req) => {
              if (req.headers.host) {
                proxyReq.setHeader("x-forwarded-host", req.headers.host);
              }
            });
          }
        },
        "/get-async-routes": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/static": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/listing-app": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/product-lifecycle-app": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/mwkj2-app": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/shipping-app": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/weekly-forecast-app": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/purchase-warehouse-app": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/sp": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/js": {
          target: VITE_API_TARGET,
          changeOrigin: true
        },
        "/css": {
          target: VITE_API_TARGET,
          changeOrigin: true
        }
      },
      // 预热文件以提前转换和缓存结果，降低启动期间的初始页面加载时长并防止转换瀑布
      warmup: {
        clientFiles: ["./index.html", "./src/{views,components}/*"]
      }
    },
    plugins: getPluginsList(VITE_CDN, VITE_COMPRESSION),
    // https://cn.vitejs.dev/config/dep-optimization-options.html#dep-optimization-options
    optimizeDeps: {
      // Only the application entry; .qa-* folders contain old built HTML.
      entries: ["index.html"],
      include,
      exclude
    },
    build: {
      // https://cn.vitejs.dev/guide/build.html#browser-compatibility
      target: "es2015",
      sourcemap: false,
      // 消除打包大小超过500kb警告
      chunkSizeWarningLimit: 4000,
      rollupOptions: {
        input: {
          index: pathResolve("./index.html", import.meta.url)
        },
        // 静态资源分类打包。注意:用 assets/ 而非 static/ —— 生产由后端直接 serve dist 时,
        // 后端已把 /static 挂给上传图片(listing-image-cache / prompt-gen / brand-generator),
        // 构建产物若也落 /static 会与之冲突导致 bundle 404。assets/ 与后端各 mount 均不撞。
        output: {
          chunkFileNames: "assets/js/[name]-[hash].js",
          entryFileNames: "assets/js/[name]-[hash].js",
          assetFileNames: "assets/[ext]/[name]-[hash].[ext]"
        }
      }
    },
    define: {
      __INTLIFY_PROD_DEVTOOLS__: false,
      __APP_INFO__: JSON.stringify(__APP_INFO__)
    }
  };
};

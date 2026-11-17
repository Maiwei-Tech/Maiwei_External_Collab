import Axios, {
  type AxiosInstance,
  type AxiosRequestConfig,
  type CustomParamsSerializer
} from "axios";
import type {
  PureHttpError,
  RequestMethods,
  PureHttpResponse,
  PureHttpRequestConfig
} from "./types.d";
import { stringify } from "qs";
import { getToken, setToken, removeToken, formatToken } from "@/utils/auth";
import { readTokenExpiry } from "@/utils/tokenExpiry";
import { useUserStoreHook } from "@/store/modules/user";
import { usePermissionStoreHook } from "@/store/modules/permission";
import router from "@/router";
import { ElMessage } from "element-plus";
import { RefreshRequestQueue } from "./refreshQueue";

// 防止短时间多次 401 弹多个 toast
let _authExpiredHandled = false;
function handleAuthExpired() {
  if (_authExpiredHandled) return;
  _authExpiredHandled = true;
  removeToken();
  try {
    ElMessage.warning("会话已过期,请重新登录");
  } catch {}
  const onLoginPage =
    location.hash.startsWith("#/login") || location.pathname.endsWith("/login");
  if (!onLoginPage) {
    router.push("/login").catch(() => {
      /* ignore */
    });
  }
  // 1.5s 后允许下一次失败再触发(避免页面跳完后又有别的并发请求继续触发)
  setTimeout(() => {
    _authExpiredHandled = false;
  }, 1500);
}

/**
 * 菜单权限被 admin 收回时的兜底:
 *   - 触发条件:后端 require_menu(...) 抛的 403,detail 形如「无访问『XXX』菜单的权限」
 *   - 场景:同事进页面时菜单还在内存 (Pinia wholeMenus),但 admin 已经撤了 ACL
 *   - 处理:清掉前端 menu 缓存 → toast 提示 → 1s 后硬刷新到首页
 *     · 硬刷新是为了重新跑 initRouter() → /get-async-routes 拿到新菜单
 *     · 不用 router.push("/"),那走 SPA 内导航,wholeMenus 不会重建
 *     · 也避免了「停留在 403 页/按钮但菜单还在」的死锁视觉
 */
let _menuPermStaleHandled = false;
function handleMenuPermStale(menuKey?: string) {
  if (_menuPermStaleHandled) return;
  _menuPermStaleHandled = true;
  try {
    // 清空 Pinia 菜单 → 即便不刷新,下一次 router.beforeEach 也会触发 initRouter()
    usePermissionStoreHook().clearAllCachePage();
  } catch {
    /* store 未初始化时静默 */
  }
  try {
    ElMessage.warning({
      message: menuKey
        ? `菜单「${menuKey}」权限已被收回,正在刷新…`
        : "菜单权限已变更,正在刷新…",
      duration: 1500
    });
  } catch {}
  // 给 toast 一个露脸时间,然后硬刷新到首页
  // 不用 location.reload — 当前页面已经 403,reload 还是 403。回首页 + 重新跑 initRouter
  // 不用 router.push("/") — SPA 内导航不触发 initRouter,wholeMenus 不会重建
  setTimeout(() => {
    location.href = "/";
  }, 1100);
}

// 相关配置请参考：www.axios-js.com/zh-cn/docs/#axios-request-config-1
const defaultConfig: AxiosRequestConfig = {
  // 请求超时时间
  timeout: 10000,
  headers: {
    Accept: "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "X-Requested-With": "XMLHttpRequest"
  },
  // 数组格式参数序列化（https://github.com/axios/axios/issues/5142）
  paramsSerializer: {
    serialize: stringify as unknown as CustomParamsSerializer
  }
};

class PureHttp {
  constructor() {
    this.httpInterceptorsRequest();
    this.httpInterceptorsResponse();
  }

  /** `token`过期后，暂存待执行的请求 */
  private static refreshQueue = new RefreshRequestQueue();

  /** 防止重复刷新`token` */
  private static isRefreshing = false;

  /** 初始化配置对象 */
  private static initConfig: PureHttpRequestConfig = {};

  /** 保存当前`Axios`实例对象 */
  private static axiosInstance: AxiosInstance = Axios.create(defaultConfig);

  /** 请求拦截 */
  private httpInterceptorsRequest(): void {
    PureHttp.axiosInstance.interceptors.request.use(
      async (config: PureHttpRequestConfig): Promise<any> => {
        // 优先判断post/get等方法是否传入回调，否则执行初始化设置等回调
        if (typeof config.beforeRequestCallback === "function") {
          config.beforeRequestCallback(config);
          return config;
        }
        if (PureHttp.initConfig.beforeRequestCallback) {
          PureHttp.initConfig.beforeRequestCallback(config);
          return config;
        }
        /** 请求白名单，放置一些不需要`token`的接口（通过设置请求白名单，防止`token`过期后再请求造成的死循环问题） */
        const whiteList = ["/api/refresh-token", "/api/login"];
        return whiteList.some(url => config.url.endsWith(url))
          ? config
          : new Promise(resolve => {
              const data = getToken();
              if (data) {
                const now = new Date().getTime();
                const expired = parseInt(data.expires) - now <= 0;
                if (expired) {
                  const pendingRequest = PureHttp.refreshQueue.wait(config);
                  if (!PureHttp.isRefreshing) {
                    PureHttp.isRefreshing = true;
                    // token过期刷新
                    useUserStoreHook()
                      .handRefreshToken({
                        refreshToken: data.refreshToken,
                        accessToken: data.accessToken
                      })
                      .then(res => {
                        const token = res.data.accessToken;
                        if (!token) {
                          throw new Error(
                            "refresh token response missing accessToken"
                          );
                        }
                        PureHttp.refreshQueue.resolve(token);
                      })
                      .catch(error => {
                        PureHttp.refreshQueue.reject(error);
                        handleAuthExpired();
                      })
                      .finally(() => {
                        PureHttp.isRefreshing = false;
                      });
                  }
                  resolve(pendingRequest);
                } else {
                  config.headers["Authorization"] = formatToken(
                    data.accessToken
                  );
                  resolve(config);
                }
              } else {
                resolve(config);
              }
            });
      },
      error => {
        return Promise.reject(error);
      }
    );
  }

  /** 响应拦截 */
  private httpInterceptorsResponse(): void {
    const instance = PureHttp.axiosInstance;
    instance.interceptors.response.use(
      (response: PureHttpResponse) => {
        // 后端滑动续期:若响应头带 X-New-Access-Token 就替换本地 token
        const newToken = (response.headers?.["x-new-access-token"] ||
          response.headers?.["X-New-Access-Token"]) as string | undefined;
        if (newToken) {
          const cur = getToken();
          if (cur) {
            // expires 必须跟着新 token 一起更新。只换 accessToken 的话,
            // 本地记的还是旧 token 的到期时间,setToken 会照着它设 cookie —— 续期就白续了,
            // 用户天天在用也会在原到期点被踢出去重登。解析不出来就维持原值(不会更糟)。
            const expiresAt = readTokenExpiry(newToken);
            setToken({
              ...cur,
              accessToken: newToken,
              expires: expiresAt ? new Date(expiresAt) : cur.expires
            } as any);
          }
        }

        const $config = response.config;
        if (typeof $config.beforeResponseCallback === "function") {
          $config.beforeResponseCallback(response);
          return response.data;
        }
        if (PureHttp.initConfig.beforeResponseCallback) {
          PureHttp.initConfig.beforeResponseCallback(response);
          return response.data;
        }
        return response.data;
      },
      (error: PureHttpError) => {
        const $error = error;
        $error.isCancelRequest = Axios.isCancel($error);
        const status = (error as any)?.response?.status;

        // 登录凭据错误由登录页反馈，不应误报成会话过期。
        const isLoginRequest = error.config?.url?.endsWith("/api/login");
        if (!$error.isCancelRequest && status === 401 && !isLoginRequest) {
          // 考生在 /exam/* 公开页时,顶栏铃当残留的 todo 轮询若打回 401
          // 不能把考生踢去登录页(他根本不是来登录的)
          const onExamPage =
            location.hash.startsWith("#/exam/") ||
            location.pathname.startsWith("/exam/");
          if (!onExamPage) handleAuthExpired();
        }

        // 403 + detail 匹配菜单 ACL 文案 → 菜单权限被收回,清前端菜单缓存 + 硬刷新
        // 后端文案 (backend/portal/menu_access.py:40):
        //   raise HTTPException(403, f"无访问「{menu_key}」菜单的权限")
        // 用文案匹配比 URL 匹配更稳:require_menu 装在很多模块上,URL 规律差
        if (!$error.isCancelRequest && status === 403) {
          const skipMenuPermissionStaleRedirect = Boolean(
            (error.config as PureHttpRequestConfig | undefined)
              ?.skipMenuPermissionStaleRedirect
          );
          const detail: string | undefined = (error as any)?.response?.data
            ?.detail;
          if (typeof detail === "string" && detail.startsWith("无访问")) {
            // 抽出菜单 key 给 toast 用 — 不抽得到也无所谓
            const m = detail.match(/「([^」]+)」/);
            if (!skipMenuPermissionStaleRedirect) {
              handleMenuPermStale(m?.[1]);
            }
          }
        }
        return Promise.reject($error);
      }
    );
  }

  /** 通用请求工具函数 */
  public request<T>(
    method: RequestMethods,
    url: string,
    param?: AxiosRequestConfig,
    axiosConfig?: PureHttpRequestConfig
  ): Promise<T> {
    const config = {
      method,
      url,
      ...param,
      ...axiosConfig
    } as PureHttpRequestConfig;

    // 4.1 修复:dev-only,生产 build 被 Vite tree-shake 删干净(原:每个请求泄漏 Authorization 到 console)
    if (import.meta.env.DEV) {
      console.log(`[DEBUG] HTTP ${method.toUpperCase()} ${url}`, config);
    }

    // 单独处理自定义请求/响应回调
    return new Promise((resolve, reject) => {
      PureHttp.axiosInstance
        .request(config)
        .then((response: undefined) => {
          resolve(response);
        })
        .catch(error => {
          reject(error);
        });
    });
  }

  /** 单独抽离的`post`工具函数 */
  public post<T, P>(
    url: string,
    params?: AxiosRequestConfig<P>,
    config?: PureHttpRequestConfig
  ): Promise<T> {
    return this.request<T>("post", url, params, config);
  }

  /** 单独抽离的`get`工具函数 */
  public get<T, P>(
    url: string,
    params?: AxiosRequestConfig<P>,
    config?: PureHttpRequestConfig
  ): Promise<T> {
    return this.request<T>("get", url, params, config);
  }

  /** 单独抽离的`put`工具函数 */
  public put<T, P>(
    url: string,
    params?: AxiosRequestConfig<P>,
    config?: PureHttpRequestConfig
  ): Promise<T> {
    return this.request<T>("put", url, params, config);
  }

  /** 单独抽离的`delete`工具函数 */
  public delete<T, P>(
    url: string,
    params?: AxiosRequestConfig<P>,
    config?: PureHttpRequestConfig
  ): Promise<T> {
    return this.request<T>("delete", url, params, config);
  }
}

export const http = new PureHttp();

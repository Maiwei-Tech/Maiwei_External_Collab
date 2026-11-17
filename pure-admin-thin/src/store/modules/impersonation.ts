import { defineStore } from "pinia";
import { store } from "@/store";
import { setToken } from "@/utils/auth";
import {
  startImpersonation,
  stopImpersonation,
  getImpersonationStatus
} from "@/api/impersonate";

/**
 * 管理员「以员工视角查看(impersonation / act-as)」状态。
 *
 * 切换身份(start / stop)采用「换 token + 整页刷新」:换掉 authorized-token 后整页重载,
 * 应用重新拉 /api/userinfo 与 /get-async-routes,菜单 / 数据 / 身份全部按新 token 重算。
 * 这是最稳的方式 —— 避免手动重置动态路由 / 清缓存的边角问题。
 * 因此本 store 不跨刷新存活,刷新后由 refresh() 从后端 status 重新判定。
 */
export const useImpersonationStore = defineStore("pure-impersonation", {
  state: () => ({
    active: false,
    targetName: "",
    actorName: "",
    loaded: false
  }),
  actions: {
    async refresh() {
      try {
        const res: any = await getImpersonationStatus();
        const d = res?.data ?? {};
        this.active = !!d.active;
        this.targetName = d.target_name || "";
        this.actorName = d.actor_name || "";
      } catch {
        this.active = false;
      } finally {
        this.loaded = true;
      }
    },
    /** 进入某员工视角 */
    async start(userId: number) {
      const res: any = await startImpersonation(userId);
      const d = res?.data;
      if (!d?.accessToken) throw new Error("start impersonation failed");
      setToken(d as any);
      // 整页刷新到首页,以新身份重新引导应用
      window.location.hash = "#/welcome";
      window.location.reload();
    },
    /** 退出视角,回到管理员 */
    async stop() {
      const res: any = await stopImpersonation();
      const d = res?.data;
      if (!d?.accessToken) throw new Error("stop impersonation failed");
      setToken(d as any);
      window.location.hash = "#/welcome";
      window.location.reload();
    }
  }
});

export function useImpersonationStoreHook() {
  return useImpersonationStore(store);
}

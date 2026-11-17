import { http } from "@/utils/http";

export type StoreStatus = "active" | "archived";

export interface UserMini {
  id: number;
  username: string;
  full_name?: string | null;
}

export interface Store {
  id: number;
  name: string;
  code?: string | null;
  platform?: string | null;
  region?: string | null;
  description?: string | null;
  owner_user_id?: number | null;
  status: StoreStatus;
  user_ids: number[];
  users: UserMini[];
  owner?: UserMini | null;
}

// 管理员
export const listStores = () => http.request<Store[]>("get", "/api/stores");

export const createStore = (data: Partial<Store>) =>
  http.request<Store>("post", "/api/stores", { data });

export const updateStore = (id: number, data: Partial<Store>) =>
  http.request<Store>("put", `/api/stores/${id}`, { data });

export const deleteStore = (id: number) =>
  http.request<{ success: boolean }>("delete", `/api/stores/${id}`);

// 双向编辑:店铺侧
export const setStoreUsers = (id: number, user_ids: number[]) =>
  http.request<Store>("put", `/api/stores/${id}/users`, {
    data: { store_ids: user_ids }
  });

// 双向编辑:用户侧
export const getUserStores = (user_id: number) =>
  http.request<number[]>("get", `/api/users/${user_id}/stores`);

export const setUserStores = (user_id: number, store_ids: number[]) =>
  http.request<number[]>("put", `/api/users/${user_id}/stores`, {
    data: { store_ids }
  });

// 当前用户可见(给以后 BI 用)
export const listMyVisibleStores = () =>
  http.request<Store[]>("get", "/api/stores/me/visible");

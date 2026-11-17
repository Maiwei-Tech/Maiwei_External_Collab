import { http } from "@/utils/http";

type Result = {
  success: boolean;
  data: Array<any>;
};

const degradedRoutes: Result = {
  success: true,
  data: [
    {
      path: "/profile",
      meta: { title: "个人", showLink: false, rank: 999 },
      children: [
        {
          path: "/profile/change-password",
          name: "ChangePassword",
          component: "profile/change-password",
          meta: { title: "修改密码", showLink: false }
        }
      ]
    },
    {
      path: "/my-accounts",
      redirect: "/my-accounts/index",
      meta: { title: "我的账号", icon: "ep:key", rank: 3 },
      children: [
        {
          path: "/my-accounts/index",
          name: "MyAccounts",
          component: "my-accounts/index",
          meta: { title: "我的账号", icon: "ep:key" }
        }
      ]
    },
    {
      path: "/amz",
      meta: { title: "亚马逊运营", icon: "ep:shopping-cart-full", rank: 10 },
      children: [
        {
          path: "/amz/bi",
          name: "AmzBi",
          meta: {
            title: "经营驾驶舱",
            icon: "ep:odometer",
            frameSrc:
              "/mwkj2-app/index.html?v=20260706-annual-yoy-archived-history-v1"
          }
        }
      ]
    }
  ]
};

export const getAsyncRoutes = async () => {
  try {
    return await http.request<Result>("get", "/get-async-routes");
  } catch (error) {
    console.warn(
      "[routes] /get-async-routes unavailable, using degraded routes",
      error
    );
    return degradedRoutes;
  }
};

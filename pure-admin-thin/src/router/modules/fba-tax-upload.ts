const Layout = () => import("@/layout/index.vue");

export default {
  path: "/fba-tax-upload",
  component: Layout,
  redirect: "/fba-tax-upload/index",
  meta: { title: "FBA 税金单上传", icon: "ri/file-pdf-line", showLink: false },
  children: [
    {
      path: "/fba-tax-upload/index",
      name: "FbaTaxUpload",
      component: () => import("@/views/fba-tax-upload/index.vue"),
      meta: { title: "FBA 税金单上传", showLink: false, hiddenTag: false }
    }
  ]
} satisfies RouteConfigsTable;

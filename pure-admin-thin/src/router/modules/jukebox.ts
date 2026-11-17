const Layout = () => import("@/layout/index.vue");

export default {
  path: "/jukebox",
  component: Layout,
  redirect: "/jukebox/index",
  meta: { title: "点歌台", icon: "ri/music-2-line", showLink: false },
  children: [
    {
      path: "/jukebox/index",
      name: "Jukebox",
      component: () => import("@/views/jukebox/index.vue"),
      meta: { title: "点歌台", showLink: false, keepAlive: false }
    }
  ]
} satisfies RouteConfigsTable;

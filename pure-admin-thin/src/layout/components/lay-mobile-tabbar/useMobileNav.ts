import { ref, watch, computed, toRaw } from "vue";
import { transformI18n } from "@/plugins/i18n";
import { usePermissionStoreHook } from "@/store/modules/permission";
import {
  getMySetting,
  saveMySetting,
  type MobileNavConfig
} from "@/api/portal";

/** 手机端底部导航:可选目的地 + 用户自定义 tab 的读写。
 *
 * 设计要点:
 * - 存的是路由 path,渲染前与当前 ACL 可见菜单取交集 —— 权限被收回后不会残留死入口。
 * - 顺序由用户决定,**不随使用频率变化**(会变动的 tab bar 让人找不到东西)。
 * - 未自定义时给一份确定的默认值,而不是留空。
 */

const NS = "mobile.nav";
/** 底部一共 4 格,最后一格固定是「菜单」(拉起抽屉),所以用户可自定义 3 个。 */
export const MAX_TABS = 3;

export interface NavDest {
  path: string;
  title: string;
  icon?: unknown;
  /** 0 = 顶级菜单,1 = 它的子页。用于选择器里的缩进层级。 */
  depth: number;
  /** true = 有多个子页的父菜单。**可以被钉到 tab**,但点击不是导航,
   *  而是浮出子项让用户选 —— 父菜单是容器,直接跳第一个子页等于替用户
   *  做了他没做过的选择(「仓库」落到「来货异常处理」,标签与落点不符)。
   *  浮层保住了「仓库」这种入口的表达力,又不替人选。 */
  group?: boolean;
  /** group 为 true 时带上其子页,供点击后的浮层渲染 */
  children?: NavDest[];
}

/** 首页不在动态菜单里(它是静态路由),但对所有人可见,单独作为候选。 */
const HOME: NavDest = {
  path: "/welcome",
  title: "首页",
  icon: "ep:home-filled",
  depth: 0
};

/** 展开成「顶级菜单 + 其子页」两层。
 *
 * 不要递归到叶子:顶级菜单「管理」的子页是 员工 / 部门 / 店铺……,
 * 递归展开会让默认 tab 变成「首页 / 员工 / 部门」——那是三级细分页,
 * 完全不该占据底部导航。父级菜单本身才是有意义的一级入口。 */
function collect(routes: any[], acc: NavDest[]) {
  for (const r of routes ?? []) {
    if (r?.meta?.showLink === false) continue;
    const kids = (r.children ?? []).filter(
      (c: any) => c?.meta?.showLink !== false
    );
    // 标题必须过 transformI18n:菜单 meta.title 可能是 i18n key(如 menus.pureHome)
    // 或 {zh,en} 对象,直接渲染会在底栏上出现「menus.pure...」这种原始 key。
    const title = transformI18n(r.meta?.title) || r.path;
    const icon = toRaw(r.meta?.icon);

    if (kids.length > 1) {
      // 多个子页 → 父级可钉(点击浮出子项),子页也各自可单独钉
      const children: NavDest[] = kids
        .filter((c: any) => c.path)
        .map((c: any) => ({
          path: c.path,
          title: transformI18n(c.meta?.title) || c.path,
          icon: toRaw(c.meta?.icon),
          depth: 1
        }));
      acc.push({ path: r.path, title, icon, depth: 0, group: true, children });
      acc.push(...children);
    } else {
      // 无子页,或只有一个子页(PureAdmin 在侧边栏里也是扁平化成一项显示):
      // 当作叶子,落点用那个唯一子页的 path,标题沿用父级 —— 目的地唯一,不存在替用户选择
      const path = kids.length === 1 ? kids[0].path : r.path;
      if (!path) continue;
      acc.push({ path, title, icon, depth: 0 });
    }
  }
}

/** 当前用户 ACL 可见的导航目的地(顶级菜单 + 子页两层),首页置顶。 */
export function useNavDestinations() {
  return computed<NavDest[]>(() => {
    const acc: NavDest[] = [];
    collect(usePermissionStoreHook().wholeMenus as any[], acc);
    // 同时按 path 和 title 去重:动态菜单里也有一项叫「首页」但 path 与静态 HOME 不同,
    // 只按 path 去重会让底栏出现两个「首页」。
    const paths = new Set([HOME.path]);
    const titles = new Set([HOME.title]);
    return [
      HOME,
      ...acc.filter(d => {
        if (paths.has(d.path) || titles.has(d.title)) return false;
        paths.add(d.path);
        titles.add(d.title);
        return true;
      })
    ];
  });
}

/** 默认 tab 的降权名单:这几个是「全员可见但低频」的入口,菜单 rank 又恰好很靠前
 *  (我的账号 rank 3 / 匿名建议 6.5 / 操作日志 91),不降权的话会把真正的业务菜单
 *  (如仓库 rank 100)挤出默认 tab —— 仓库工人开箱即用的体验会很差。
 *  只影响「用户还没自定义过」时的默认值,用户选过就完全按用户的来。 */
const DEPRIORITIZED = ["/my-accounts", "/suggestions", "/op-log"];

function defaultTabs(dests: NavDest[]): NavDest[] {
  const low = (d: NavDest) =>
    DEPRIORITIZED.some(p => d.path === p || d.path.startsWith(`${p}/`));
  // 只从顶级项里挑(父菜单也算,点它会浮出子项);稳定分区:先常规项(保持 rank 顺序),再降权项
  const top = dests.filter(d => d.depth === 0);
  return [...top.filter(d => !low(d)), ...top.filter(low)].slice(0, MAX_TABS);
}

/** null = 从未存过(区别于用户主动存成空数组) */
const saved = ref<string[] | null>(null);
/** 「已发起过读取」—— 只用来防重复请求 */
const loaded = ref(false);
/** 「读取结果已落地」—— 快照必须等这个,不能等 loaded:
 *  load() 是先置 loaded=true 再 await,用 loaded 做判据会在响应回来之前就快照,
 *  把默认值盖到用户已有的配置上。 */
const fetched = ref(false);
/** 读取失败时不要落库快照 —— 同样会盖掉用户真实存在的配置 */
let readFailed = false;
/** 快照只做一次;本模块是单例状态,多个组件调用 useMobileNav 共享它 */
let snapshotted = false;

export function useMobileNav() {
  const dests = useNavDestinations();

  /** 用户存的 tab 与当前可见菜单取交集;没存过则取默认。 */
  const tabs = computed<NavDest[]>(() => {
    const byPath = new Map(dests.value.map(d => [d.path, d]));
    if (saved.value?.length) {
      const picked = saved.value
        .map(p => byPath.get(p))
        .filter((d): d is NavDest => !!d)
        .slice(0, MAX_TABS);
      if (picked.length) return picked;
    }
    return defaultTabs(dests.value);
  });

  async function load() {
    if (loaded.value) return;
    loaded.value = true;
    try {
      const res: any = await getMySetting<MobileNavConfig>(NS);
      const val = res?.data?.value ?? res?.value ?? null;
      if (Array.isArray(val?.tabs)) saved.value = val.tabs;
      fetched.value = true;
    } catch {
      // 读失败就用默认值,不打断进入门户
      readFailed = true;
    }
  }

  /* ---- 首次使用时把默认 tab 固化进用户配置 ----
   *
   * 为什么要固化:默认值取自菜单 rank,而 rank 是管理员可改的 —— pure_admin_router
   * 用 menu_settings 的 menu_sort 覆盖 meta.rank(「菜单显示配置」页)。不固化的话,
   * 管理员调一次顺序、或新增一个 rank 靠前的菜单,**所有没自定义过的人底栏就会静默变样**。
   * 这与「底部导航必须固定、不能自己漂移」相悖(当初否掉「按使用频率生成」就是这个理由)。
   *
   * 固化后它成为该用户自己的配置,不再随全局菜单顺序变动;用户仍可随时改。
   * 权限被收回时,上面 tabs 的交集逻辑照常摘掉失效的格子,不会留死入口。
   *
   * 必须等菜单真的下发才能快照:动态路由是异步注入的,menus 还没到时 dests 只有首页,
   * 此时快照会把「只有首页」永久存成用户配置。 */
  watch(
    [dests, fetched],
    ([list, isFetched]) => {
      if (snapshotted || readFailed) return;
      if (!isFetched || saved.value !== null) return;
      if (list.length <= 1) return; // 动态菜单尚未下发
      const picked = defaultTabs(list).map(d => d.path);
      if (!picked.length) return;
      snapshotted = true;
      save(picked);
    },
    { immediate: true }
  );

  async function save(paths: string[]) {
    const next = paths.slice(0, MAX_TABS);
    saved.value = next;
    try {
      await saveMySetting<MobileNavConfig>(NS, { tabs: next });
    } catch {
      // 存失败保留本次会话的选择,下次进来回落到上一次成功的值
    }
  }

  return { dests, tabs, load, save, saved };
}

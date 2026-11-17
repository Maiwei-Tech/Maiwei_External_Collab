"""admin_overview — 员工权限总览聚合端点。

提供 admin 后台的"以员工为中心"权限视角:一页看完该员工的所有 ACL 状态
(角色 / 部门 / 是否组长 / 店铺绑定 / 别名 / 可见菜单+工具+看板)。

后端只做查询聚合,前端 `pure-admin-thin/src/views/system/permission-overview/index.vue`
展示 + 跳转到具体配置页编辑。

ACL 策略:strict admin only(`Depends(require_admin)`)。
"""

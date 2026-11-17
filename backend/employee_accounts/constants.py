"""员工账号分发 — 共享常量。

NAME_PRESETS 必须跟前端保持同步:
    pure-admin-thin/src/views/admin/employee-accounts/index.vue:67

改其中一处时,**手动同步另一处**(目前无自动校验)。
"""

ACCOUNT_NAME_PRESETS = [
    "NAS账号",
    "领星账号",
    "店小秘账号",
    "1688账号",
    "卖家精灵账号",
    "紫鸟账号",
]

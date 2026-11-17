/**
 * auth-helper.js - 前端认证公共库
 * 所有页面引入此文件，自动处理 Token、用户信息、权限
 */

const AUTH = {
    // 获取存储的 token
    // 托管进门户后:门户当前会话(Cookie "authorized-token",URL-encoded JSON
    // {accessToken,expires,refreshToken})是唯一真相。先取门户 token;若与本地缓存
    // mwkj_token 不一致(切换账号 / 被旧 SP 引导脚本钉死),用门户 token 覆盖并清掉
    // 可能属于上一个用户的缓存身份(mwkj_user),避免跨用户身份串号 / 越权。
    // 仅当门户会话完全不可用时,才回落到本地 mwkj_token。
    getToken() {
        // 门户当前会话(_getPortalToken: Cookie authorized-token → localStorage user-info,
        // 均门户当前态)是唯一真相。把缓存 mwkj_token 同步到门户当前态;门户会话不存在
        // (登出/过期)时清掉缓存并返回 '' 强制重新鉴权 —— 绝不回落陈旧 mwkj_token,否则
        // A 登出后 B(或残留态)会复用 A 的 token,造成跨用户身份串号 / 越权。
        const portal = this._getPortalToken();
        if (localStorage.getItem('mwkj_token') !== portal) {
            if (portal) localStorage.setItem('mwkj_token', portal);
            else localStorage.removeItem('mwkj_token');
            localStorage.removeItem('mwkj_user');
        }
        return portal || '';
    },

    // 从门户登录态提取 accessToken(只读,不写回 mwkj_token)
    _getPortalToken() {
        // 1) Cookie authorized-token —— js-cookie 写入时做了 URL 编码,值为
        //    JSON.stringify({accessToken,expires,refreshToken})
        try {
            const m = document.cookie.match(/(?:^|;\s*)authorized-token=([^;]+)/);
            if (m && m[1]) {
                const obj = JSON.parse(decodeURIComponent(m[1]));
                if (obj && obj.accessToken) return obj.accessToken;
            }
        } catch (e) { /* ignore */ }
        // 2) 回落 localStorage user-info(pure-admin storageLocal 存的对象,
        //    可能是裸 JSON 或 {value:{...}} 包装,两种都兼容)
        try {
            const raw = localStorage.getItem('user-info');
            if (raw) {
                const parsed = JSON.parse(raw);
                const info = (parsed && parsed.value) ? parsed.value : parsed;
                if (info && info.accessToken) return info.accessToken;
            }
        } catch (e) { /* ignore */ }
        return '';
    },

    // 获取用户信息
    getUser() {
        try {
            return JSON.parse(localStorage.getItem('mwkj_user') || 'null');
        } catch { return null; }
    },

    // 保存登录信息
    saveLogin(token, user) {
        localStorage.setItem('mwkj_token', token);
        localStorage.setItem('mwkj_user', JSON.stringify(user));
    },

    // 退出登录
    logout() {
        localStorage.removeItem('mwkj_token');
        localStorage.removeItem('mwkj_user');
        // 托管进门户:门户没有 /login.html,不能跳那里。改为回门户首页 "/"
        // (由门户路由守卫接管登录态);在 iframe 内则让父窗口跳。
        console.warn('[mwkj2] auth logout / 401 — 跳转门户首页 /');
        if (window.parent !== window) {
            window.parent.location.href = '/';
        } else {
            window.location.href = '/';
        }
    },

    // 检查是否已登录（如未登录跳转登录页）
    async checkAuth() {
        const token = this.getToken();
        if (!token) {
            this.logout();
            return null;
        }
        try {
            const res = await fetch('/api/auth/me', {
                headers: { 'Authorization': 'Bearer ' + token }
            });
            if (res.status === 401) {
                this.logout();
                return null;
            }
            const user = await res.json();
            // 更新本地缓存
            localStorage.setItem('mwkj_user', JSON.stringify(user));
            return user;
        } catch {
            // 网络错误时不踢出，用本地缓存
            return this.getUser();
        }
    },

    // 带 Token 的 fetch 封装
    async fetch(url, options = {}) {
        const token = this.getToken();
        const headers = { ...(options.headers || {}) };
        if (token) {
            headers['Authorization'] = 'Bearer ' + token;
        }
        const res = await fetch(url, { ...options, headers });
        if (res.status === 401) {
            this.logout();
            throw new Error('unauthorized');
        }
        return res;
    },

    // 是否管理员
    isAdmin() {
        const u = this.getUser();
        return u && u.role === 'admin';
    },

    // 是否组长
    isLeader() {
        const u = this.getUser();
        return u && u.role === 'leader';
    },

    // 是否运营
    isOperator() {
        const u = this.getUser();
        return u && u.role === 'operator';
    }
};

// 重写全局 fetch，自动附加 Authorization 头
(function() {
    const _originalFetch = window.fetch;
    window.fetch = function(url, options = {}) {
        // 只对 /api/ 请求（非 auth/login）自动带 token
        if (typeof url === 'string' && url.startsWith('/api/') && !url.includes('/api/auth/login')) {
            const token = AUTH.getToken();
            if (token) {
                options.headers = options.headers || {};
                if (options.headers instanceof Headers) {
                    if (!options.headers.has('Authorization')) {
                        options.headers.set('Authorization', 'Bearer ' + token);
                    }
                } else {
                    if (!options.headers['Authorization']) {
                        options.headers['Authorization'] = 'Bearer ' + token;
                    }
                }
            }
        }
        return _originalFetch.call(this, url, options).then(res => {
            // 401 自动跳登录（但不对 auth 接口本身触发）
            if (res.status === 401 && typeof url === 'string' && !url.includes('/api/auth/')) {
                AUTH.logout();
            }
            return res;
        });
    };
})();

// 用户展示、退出和改密统一交给门户外层处理；mwkj2 内页只保留鉴权与权限收口。

<script setup lang="ts">
import { useI18n } from "vue-i18n";
import Motion from "./utils/motion";
import { useRoute, useRouter } from "vue-router";
import { message } from "@/utils/message";
import { loginRules } from "./utils/rule";
import { ref, reactive, toRaw } from "vue";
import { debounce } from "@pureadmin/utils";
import { useEventListener } from "@vueuse/core";
import type { FormInstance } from "element-plus";
import { $t, transformI18n } from "@/plugins/i18n";
import { useLayout } from "@/layout/hooks/useLayout";
import { useUserStoreHook } from "@/store/modules/user";
import { initRouter, getTopMenu, safeRedirectPath } from "@/router/utils";
import { bg, avatar, illustration } from "./utils/static";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import { useDataThemeChange } from "@/layout/hooks/useDataThemeChange";
import dayIcon from "@/assets/svg/day.svg?component";
import darkIcon from "@/assets/svg/dark.svg?component";
import Lock from "~icons/ri/lock-fill";
import User from "~icons/ri/user-3-fill";

defineOptions({
  name: "Login"
});

const router = useRouter();
const route = useRoute();
const loading = ref(false);
const disabled = ref(false);
const ruleFormRef = ref<FormInstance>();

const { initStorage } = useLayout();
initStorage();

const { t } = useI18n();
const { dataTheme, overallStyle, dataThemeChange } = useDataThemeChange();
dataThemeChange(overallStyle.value);

const ruleForm = reactive({
  username: "",
  password: ""
});

const onLogin = async (formEl: FormInstance | undefined) => {
  if (!formEl || loading.value || disabled.value) return;
  loading.value = true;
  try {
    const valid = await formEl.validate().catch(() => false);
    if (!valid) return;
    const res = await useUserStoreHook().loginByUsername({
      username: ruleForm.username,
      password: ruleForm.password
    });
    if (!res.success) {
      message(t("login.pureLoginFail"), { type: "error" });
      return;
    }
    disabled.value = true;
    await initRouter();
    // 从登录墙回跳:守卫把深链存在 ?redirect= 里(router/index.ts 未登录分支),这里优先
    // 送回去;没有或不合法(站外 / 登录页自己)才落首页。
    await router.push(
      safeRedirectPath(route.query.redirect) || getTopMenu(true).path
    );
    message(t("login.pureLoginSuccess"), { type: "success" });
  } catch (error) {
    const failure = error as { code?: string; response?: { status?: number } };
    const status = failure?.response?.status;
    let text = "登录未完成，请重试；仍失败请联系管理员";
    if (["ECONNABORTED", "ETIMEDOUT"].includes(failure?.code)) {
      text = "登录请求超时，请稍后重试";
    } else if (status >= 500 || failure?.code === "ERR_NETWORK") {
      text = "无法连接登录服务，请稍后重试或联系管理员";
    } else if (status === 401 || status === 400) {
      text = "工号或密码不正确，请检查后重试";
    } else if (status === 403) {
      text = "账号暂不可用，请联系管理员";
    } else if (status === 429) {
      text = "登录尝试过于频繁，请稍后再试";
    }
    message(text, { type: "error" });
  } finally {
    loading.value = false;
    disabled.value = false;
  }
};

const immediateDebounce: any = debounce(
  formRef => onLogin(formRef),
  1000,
  true
);

useEventListener(document, "keydown", ({ code }) => {
  if (
    ["Enter", "NumpadEnter"].includes(code) &&
    !disabled.value &&
    !loading.value
  )
    immediateDebounce(ruleFormRef.value);
});
</script>

<template>
  <div class="select-none">
    <img :src="bg" class="wave" />
    <div class="flex-c absolute right-5 top-3 login-top-bar">
      <!-- 主题 -->
      <el-switch
        v-model="dataTheme"
        inline-prompt
        :active-icon="dayIcon"
        :inactive-icon="darkIcon"
        @change="dataThemeChange"
      />
      <!-- 面试考试入口(替换原语言切换) -->
      <router-link to="/exam/start" class="exam-entry">
        <span class="exam-entry-dot" />
        <span class="exam-entry-label">
          <span class="mono">EXAM</span>
          <span class="exam-entry-cn">面试考试</span>
        </span>
        <span class="mono exam-entry-arrow">→</span>
      </router-link>
    </div>
    <div class="login-container">
      <!-- 左侧:品牌叙事面板 -->
      <aside class="brand-panel">
        <!-- 装饰背景:超大 logo 浮雕 + 网格 -->
        <div class="brand-bg-grid" aria-hidden="true" />
        <img src="/logo.svg" class="brand-bg-mark" alt="" aria-hidden="true" />

        <!-- 顶部小标签 -->
        <div class="brand-eyebrow">
          <span class="dot" />
          <span>MAIWEI · INTERNAL PORTAL</span>
        </div>

        <!-- 中部主题区 -->
        <div class="brand-headline">
          <Motion :delay="0">
            <div class="brand-mark-row">
              <img src="/logo.svg" class="brand-mark" alt="迈为科技" />
              <div class="brand-wordmark">
                <span class="wm-primary">MAIWEI</span>
                <span class="wm-rule" />
                <span class="wm-secondary">迈为科技</span>
              </div>
            </div>
          </Motion>
          <Motion :delay="100">
            <h2 class="brand-tagline">
              跨境电商 · 运营中枢
              <span class="brand-tagline-en">CROSS-BORDER COMMERCE OPS</span>
            </h2>
          </Motion>
          <Motion :delay="180">
            <p class="brand-blurb">
              一个为迈为员工打造的内网工作门户。<br />
              数据 · 工具 · 协同,集中入口。
            </p>
          </Motion>
        </div>

        <!-- 底部坐标行 -->
        <div class="brand-foot">
          <div class="bf-col">
            <span class="bf-key">EST.</span>
            <span class="bf-val">2024</span>
          </div>
          <div class="bf-col">
            <span class="bf-key">DEPT.</span>
            <span class="bf-val">CROSS-BORDER</span>
          </div>
          <div class="bf-col">
            <span class="bf-key">ACCESS</span>
            <span class="bf-val">EMPLOYEES ONLY</span>
          </div>
        </div>
      </aside>

      <!-- 右侧:登录表单 -->
      <div class="login-box">
        <div class="login-form">
          <Motion :delay="60">
            <div class="login-greet">
              <span class="login-step mono">01 / SIGN IN</span>
              <p class="login-greet-cn">欢迎登录</p>
              <p class="login-greet-en">使用您的工号和密码进入门户</p>
            </div>
          </Motion>

          <el-form
            ref="ruleFormRef"
            :model="ruleForm"
            :rules="loginRules"
            size="large"
          >
            <Motion :delay="120">
              <el-form-item
                :rules="[
                  {
                    required: true,
                    message: transformI18n($t('login.pureUsernameReg')),
                    trigger: 'blur'
                  }
                ]"
                prop="username"
              >
                <el-input
                  v-model="ruleForm.username"
                  clearable
                  :placeholder="t('login.pureUsername')"
                  :prefix-icon="useRenderIcon(User)"
                />
              </el-form-item>
            </Motion>

            <Motion :delay="170">
              <el-form-item prop="password">
                <el-input
                  v-model="ruleForm.password"
                  clearable
                  show-password
                  :placeholder="t('login.purePassword')"
                  :prefix-icon="useRenderIcon(Lock)"
                />
              </el-form-item>
            </Motion>

            <Motion :delay="240">
              <el-button
                class="w-full mt-4! login-submit"
                size="default"
                type="primary"
                :loading="loading"
                :disabled="disabled"
                @click="onLogin(ruleFormRef)"
              >
                {{ t("login.pureLogin") }}
              </el-button>
            </Motion>
          </el-form>

          <div class="login-foot">
            <span class="lf-line">© 2026 MAIWEI TECH</span>
            <span class="lf-sep">·</span>
            <span class="lf-line">遇到问题请联系 IT 管理员</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
@import url("@/style/login.css");
</style>

<style lang="scss" scoped>
:deep(.el-input-group__append, .el-input-group__prepend) {
  padding: 0;
}

/* 顶右 EXAM 入口 */
.login-top-bar {
  z-index: 5;
  gap: 12px;
}
.exam-entry {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 14px 0 12px;
  margin-left: 12px;
  background: #fff;
  border: 1px solid var(--brand-600, #024eba);
  color: var(--brand-600, #024eba);
  border-radius: 6px;
  font-family: var(--font-sans, "Inter", sans-serif);
  font-size: 12px;
  text-decoration: none;
  transition:
    background 0.15s,
    color 0.15s,
    transform 0.1s;

  .exam-entry-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #5fffb1;
    box-shadow: 0 0 0 3px rgb(95 255 177 / 0.3);
    animation: exam-entry-pulse 1.6s ease-in-out infinite;
  }
  .exam-entry-label {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-weight: 500;
    letter-spacing: 0.06em;
  }
  .mono {
    font-family: var(--font-mono, "JetBrains Mono", monospace);
    font-size: 10.5px;
    letter-spacing: 0.18em;
    font-weight: 600;
  }
  .exam-entry-cn {
    font-size: 13px;
  }
  .exam-entry-arrow {
    font-size: 13px;
    transition: transform 0.2s;
  }

  &:hover {
    background: var(--brand-600, #024eba);
    color: #fff;
    .exam-entry-dot {
      background: #fff;
      box-shadow: 0 0 0 3px rgb(255 255 255 / 0.3);
    }
    .exam-entry-arrow {
      transform: translateX(3px);
    }
  }
  &:active {
    transform: scale(0.98);
  }
}
@keyframes exam-entry-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.4;
  }
}

/* ============================================================
 * Engineered Minimalism · Login (Split-Screen)
 * 左:品牌叙事面板(brand-blue 实色)| 右:表单(白)
 * ============================================================ */

.select-none {
  position: relative;
  background: var(--surface-base);
  min-height: 100vh;
  isolation: isolate;
  /* 注意:不能 overflow: hidden,否则手机端堆叠后页面无法滚到底,登录按钮点不到 */
  overflow-x: hidden;
}

:deep(.wave) {
  display: none;
}
:deep(.img) {
  display: none !important;
}

:deep(.login-container) {
  background: transparent;
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(440px, 0.95fr);
  align-items: stretch;
  /* 覆盖 login.css 里写死的 height: 100vh + width: 100vw */
  width: 100%;
  height: auto;
  min-height: 100vh;
  padding: 0;
  grid-gap: 0;
}

/* ---------- 左侧品牌面板 ---------- */
.brand-panel {
  position: relative;
  background:
    radial-gradient(
      1200px 700px at 12% 18%,
      rgb(255 255 255 / 0.06) 0%,
      transparent 60%
    ),
    linear-gradient(160deg, #013a8c 0%, #024eba 38%, #023a93 78%, #01265e 100%);
  color: #fff;
  padding: 56px 64px 48px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  overflow: hidden;
  isolation: isolate;
}

/* 网格底纹 */
.brand-bg-grid {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgb(255 255 255 / 0.055) 1px, transparent 1px),
    linear-gradient(90deg, rgb(255 255 255 / 0.055) 1px, transparent 1px);
  background-size: 56px 56px;
  mask-image: radial-gradient(
    ellipse 90% 70% at 30% 50%,
    #000 50%,
    transparent 100%
  );
  pointer-events: none;
  z-index: 0;
}

/* 浮雕大 logo */
.brand-bg-mark {
  position: absolute;
  right: -120px;
  bottom: -160px;
  width: 720px;
  height: 720px;
  opacity: 0.07;
  filter: brightness(0) invert(1);
  pointer-events: none;
  z-index: 0;
  animation: brand-mark-drift 28s ease-in-out infinite;
}
@keyframes brand-mark-drift {
  0%,
  100% {
    transform: translate(0, 0) rotate(0deg);
  }
  50% {
    transform: translate(-18px, -10px) rotate(2deg);
  }
}

/* 顶部小标 */
.brand-eyebrow {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.24em;
  color: rgb(255 255 255 / 0.7);

  .dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #5fffb1;
    box-shadow: 0 0 0 3px rgb(95 255 177 / 0.18);
    animation: brand-dot-pulse 2.4s ease-in-out infinite;
  }
}
@keyframes brand-dot-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.55;
  }
}

/* 中部 headline */
.brand-headline {
  position: relative;
  z-index: 1;
  margin: 24px 0;
}
.brand-mark-row {
  display: inline-flex;
  align-items: center;
  gap: 18px;
  margin-bottom: 36px;
}
.brand-mark {
  width: 56px;
  height: 56px;
  filter: brightness(0) invert(1);
}
.brand-wordmark {
  display: flex;
  flex-direction: column;
  line-height: 1;
}
.wm-primary {
  font-family: var(--font-sans);
  font-weight: 700;
  font-size: 22px;
  letter-spacing: 0.18em;
  color: #fff;
}
.wm-rule {
  width: 100%;
  height: 1px;
  background: rgb(255 255 255 / 0.55);
  margin: 7px 0 5px;
}
.wm-secondary {
  font-family: var(--font-mono);
  font-size: 10px;
  letter-spacing: 0.32em;
  color: rgb(255 255 255 / 0.65);
}

.brand-tagline {
  font-family: var(--font-sans);
  font-size: 44px;
  font-weight: 500;
  line-height: 1.12;
  letter-spacing: -0.015em;
  color: #fff;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.brand-tagline-en {
  font-family: var(--font-mono);
  font-size: 12px;
  font-weight: 500;
  letter-spacing: 0.28em;
  color: rgb(255 255 255 / 0.55);
}
.brand-blurb {
  margin: 28px 0 0;
  font-family: var(--font-sans);
  font-size: 14px;
  line-height: 1.75;
  color: rgb(255 255 255 / 0.72);
  max-width: 380px;
}

/* 底部坐标 */
.brand-foot {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: repeat(3, auto);
  gap: 0 48px;
  padding-top: 24px;
  border-top: 1px solid rgb(255 255 255 / 0.15);
}
.bf-col {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.bf-key {
  font-family: var(--font-mono);
  font-size: 10px;
  font-weight: 500;
  letter-spacing: 0.24em;
  color: rgb(255 255 255 / 0.45);
}
.bf-val {
  font-family: var(--font-mono);
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0.06em;
  color: #fff;
}

/* ---------- 右侧表单 ---------- */
:deep(.login-box) {
  background: var(--surface-base);
  box-shadow: none;
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 48px 40px;
  /* 覆盖 login.css 默认的 overflow:hidden,否则按钮可能被裁掉 */
  overflow: visible;
}

:deep(.login-form) {
  position: relative;
  background: transparent;
  border: none;
  border-radius: 0;
  padding: 0;
  box-shadow: none;
  width: 100%;
  max-width: 380px;

  .avatar {
    display: none;
  }

  .login-greet {
    margin-bottom: 36px;
  }
  .login-step {
    display: inline-block;
    font-family: var(--font-mono);
    font-size: 10px;
    font-weight: 500;
    letter-spacing: 0.24em;
    color: var(--brand-600);
    padding: 4px 10px 4px 0;
    margin-bottom: 18px;
    border-bottom: 1px solid var(--brand-600);
  }
  .login-greet-cn {
    font-family: var(--font-sans);
    font-size: 30px;
    font-weight: 500;
    line-height: 1.15;
    letter-spacing: -0.01em;
    color: var(--ink-strong);
    margin: 0 0 8px;
  }
  .login-greet-en {
    font-family: var(--font-sans);
    font-size: 13px;
    color: var(--ink-muted);
    margin: 0;
    letter-spacing: 0.02em;
  }

  .login-foot {
    margin-top: 32px;
    padding-top: 18px;
    border-top: 1px solid var(--line);
    display: flex;
    align-items: center;
    gap: 8px;
    font-family: var(--font-mono);
    font-size: 10px;
    letter-spacing: 0.12em;
    color: var(--ink-faint);
  }
  .lf-sep {
    color: var(--ink-ghost);
  }

  .el-input__wrapper {
    box-shadow: none !important;
    border: 1px solid var(--line-strong);
    border-radius: var(--radius-sm);
    background: var(--surface-base);
    transition:
      border-color 0.15s ease-out,
      box-shadow 0.15s ease-out;
    padding: 0 12px;
    height: 44px;

    &:hover {
      border-color: var(--ink-muted);
    }
    &.is-focus {
      border-color: var(--brand-600) !important;
      box-shadow: 0 0 0 3px rgb(2 78 186 / 0.12) !important;
    }
  }

  .el-input__inner {
    font-family: var(--font-sans);
    font-size: 14px;
    color: var(--ink-strong);
    height: 42px;
  }

  .login-submit.el-button--primary,
  .el-button--primary {
    background: var(--brand-600);
    border-color: var(--brand-600);
    border-radius: var(--radius-sm);
    height: 46px;
    font-family: var(--font-sans);
    font-weight: 500;
    font-size: 14px;
    letter-spacing: 0.14em;
    transition: all 0.15s ease-out;
    position: relative;
    overflow: hidden;

    &:hover {
      background: var(--brand-700);
      border-color: var(--brand-700);
      transform: translateY(-1px);
      box-shadow: 0 6px 16px rgb(2 78 186 / 0.25);
    }
    &:active {
      transform: translateY(0);
    }

    &::after {
      content: " →";
      font-family: var(--font-mono);
      display: inline-block;
      transition: transform 0.2s ease-out;
    }
    &:hover::after {
      transform: translateX(3px);
    }
  }
}

/* ---------- 响应式 ---------- */

/* 平板:左右 → 上下 */
@media (max-width: 960px) {
  :deep(.login-container) {
    grid-template-columns: 1fr;
    min-height: auto;
  }
  .brand-panel {
    padding: 40px 32px;
    min-height: 280px;
  }
  .brand-tagline {
    font-size: 32px;
  }
  .brand-foot {
    gap: 0 24px;
  }
  :deep(.login-box) {
    padding: 40px 24px;
  }
}

/* 手机:品牌区压成紧凑横幅,表单占主视野 */
@media (max-width: 640px) {
  .select-none {
    /* 让整页随内容伸展,iOS 上 100vh 不准 */
    min-height: 100dvh;
  }
  :deep(.login-container) {
    min-height: 100dvh;
    grid-template-rows: auto 1fr;
  }

  /* 顶右栏:理论位置不变,但给手机让位 */
  .login-top-bar {
    top: 10px;
    right: 12px;
    gap: 8px;
  }
  .exam-entry {
    height: 30px;
    padding: 0 10px;
    margin-left: 8px;
    .exam-entry-cn {
      display: none;
    } /* 只留 EXAM + 箭头 */
    .exam-entry-arrow {
      font-size: 12px;
    }
  }

  /* 品牌区:压扁,文字精简 */
  .brand-panel {
    padding: 56px 22px 22px; /* 顶部留给绝对定位的开关条 */
    min-height: auto;
  }
  .brand-bg-mark {
    display: none;
  } /* 浮雕大 logo 在手机上必溢出,直接砍 */
  .brand-bg-grid {
    background-size: 36px 36px;
  }

  .brand-eyebrow {
    font-size: 9.5px;
    letter-spacing: 0.2em;
    gap: 8px;
    .dot {
      width: 5px;
      height: 5px;
    }
  }
  .brand-headline {
    margin: 14px 0 16px;
  }
  .brand-mark-row {
    gap: 12px;
    margin-bottom: 18px;
  }
  .brand-mark {
    width: 40px;
    height: 40px;
  }
  .wm-primary {
    font-size: 17px;
    letter-spacing: 0.16em;
  }
  .wm-rule {
    margin: 5px 0 4px;
  }
  .wm-secondary {
    font-size: 9px;
    letter-spacing: 0.26em;
  }

  .brand-tagline {
    font-size: 22px;
    gap: 8px;
    line-height: 1.2;
  }
  .brand-tagline-en {
    font-size: 10px;
    letter-spacing: 0.22em;
  }
  .brand-blurb {
    display: none;
  } /* 副本在小屏意义不大,留出空间给 KPI 行 */

  /* 底部坐标行:横向滚动友好,缩小字号 */
  .brand-foot {
    grid-template-columns: repeat(3, 1fr);
    gap: 10px;
    padding-top: 14px;
  }
  .bf-key {
    font-size: 8.5px;
    letter-spacing: 0.18em;
  }
  .bf-val {
    font-size: 11px;
    letter-spacing: 0.04em;
  }

  /* 表单区 */
  :deep(.login-box) {
    padding: 28px 20px 36px;
    align-items: flex-start;
  }
  :deep(.login-form) {
    max-width: 100%;

    .login-greet {
      margin-bottom: 22px;
    }
    .login-step {
      font-size: 9.5px;
      margin-bottom: 12px;
    }
    .login-greet-cn {
      font-size: 24px;
    }
    .login-greet-en {
      font-size: 12.5px;
    }

    /* 输入框 16px 起防 iOS 聚焦时自动 zoom */
    .el-input__wrapper {
      height: 46px;
    }
    .el-input__inner {
      font-size: 16px;
      height: 44px;
    }

    .login-submit.el-button--primary,
    .el-button--primary {
      height: 50px;
      font-size: 15px;
      letter-spacing: 0.12em;
    }

    .login-foot {
      margin-top: 20px;
      padding-top: 14px;
      flex-wrap: wrap;
      row-gap: 4px;
      font-size: 9.5px;
    }
  }
}

/* 极窄(≤360,iPhone SE 横竖切换等) */
@media (max-width: 360px) {
  .brand-panel {
    padding: 52px 16px 18px;
  }
  :deep(.login-box) {
    padding: 24px 16px 28px;
  }
  .brand-tagline {
    font-size: 19px;
  }
  .brand-foot {
    gap: 8px;
  }
}

/* ---------- 深色模式微调 ---------- */
:deep(html.dark) .brand-panel {
  background:
    radial-gradient(
      1200px 700px at 12% 18%,
      rgb(255 255 255 / 0.04) 0%,
      transparent 60%
    ),
    linear-gradient(160deg, #001a4f 0%, #013a8c 50%, #00112e 100%);
}
</style>

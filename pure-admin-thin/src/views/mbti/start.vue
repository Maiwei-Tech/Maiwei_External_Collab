<script setup lang="ts">
// 候选人 MBTI 测评入口(免登录,全屏自包含视觉 —— STYLE.md §0.4 豁免)。
//
// 2026-08-03 用 taste-skill 重做。Design read:内部自评产品的入口页,面向非设计师同事,
// 克制的编辑式科技语言。Dials: VARIANCE 6 / MOTION 4 / DENSITY 3。
// Redesign 模式 = 保留品牌(蓝色与 DISC 测评一致,不能换),重构版面。
//
// 改掉的 AI tell(逐条对应 taste-skill 检查表):
//   §4.3 反居中:原来是一张居中卡片,改成非对称左右分栏(左说事、右填表)。
//   §4.7 eyebrow:原有 JUNGIAN TYPE / RULES / PROFILE 三条 mono 小标签,全删。
//        标题本身就够了,不需要给每段加个帽子。
//   §9.F 装饰:删掉背景十字网格、删掉「© MAIWEI TECH · TYPE ASSESSMENT · 2026」页脚条、
//        删掉 ~5' 和 ∞ 这种装饰性大数字。
//   §9.F 中间点:原来每行都是 A · B · C,现在一行最多一个,分隔改用细竖线。
//   §6.C 深色模式:原来只有浅色,现在跟随系统。
import { ref, reactive, onMounted } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  mbtiApi,
  saveSession,
  loadSession,
  clearSession,
  type MbtiConfig
} from "@/api/mbti";

defineOptions({ name: "MbtiStart" });

const router = useRouter();
const submitting = ref(false);
const cfg = ref<MbtiConfig | null>(null);

async function loadCfg() {
  try {
    cfg.value = await mbtiApi.config();
  } catch {
    cfg.value = null;
  }
}

const form = reactive({ name: "", phone: "" });
const errors = reactive<{ name: string | null; phone: string | null }>({
  name: null,
  phone: null
});

function validate(): boolean {
  errors.name = null;
  errors.phone = null;
  if (!form.name.trim()) errors.name = "请输入姓名";
  const phone = form.phone.trim().replace(/[\s-]/g, "");
  if (!phone) errors.phone = "请输入手机号";
  else if (!/^\d{5,15}$/.test(phone)) errors.phone = "手机号格式不对";
  return !errors.name && !errors.phone;
}

async function handleStart() {
  if (!validate()) return;
  submitting.value = true;
  try {
    const res = await mbtiApi.start(
      form.name.trim(),
      form.phone.trim().replace(/[\s-]/g, "")
    );
    saveSession({ attempt_id: res.attempt_id, token: res.token });
    router.push(`/mbti/take/${res.attempt_id}`);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "开始失败");
  } finally {
    submitting.value = false;
  }
}

onMounted(async () => {
  loadCfg();
  const sess = loadSession();
  if (!sess) return;
  try {
    const res = await mbtiApi.resume(sess.attempt_id, sess.token);
    if (res.status !== "in_progress") {
      clearSession();
      return;
    }
    const action = await ElMessageBox.confirm(
      "检测到你有未完成的性格测评。继续作答?",
      "未完成的测评",
      {
        confirmButtonText: "继续作答",
        cancelButtonText: "重新开始",
        type: "info"
      }
    ).catch(() => "cancel");
    if (action !== "cancel") {
      router.push(`/mbti/take/${sess.attempt_id}`);
    } else {
      clearSession();
    }
  } catch {
    clearSession();
  }
});
</script>

<template>
  <div class="ms">
    <!-- 非对称分栏:左边说这是什么,右边直接开始。CTA 首屏可见,不用滚。 -->
    <div class="ms-split">
      <!-- ============ 左:说事 ============ -->
      <section class="ms-say">
        <h1 class="ms-title">十六型<br />性格测评</h1>

        <p class="ms-lede">
          32 道题,看看你在四个偏好维度上分别偏向哪一边。没有好坏,只有习惯不同。
        </p>

        <!-- 三个事实用细竖线分隔,不做三张等宽卡片(§9.C 禁三等分卡) -->
        <ul class="ms-facts">
          <li>
            <span class="f-num">{{ cfg?.total_items ?? 32 }}</span>
            <span class="f-lab">道题</span>
          </li>
          <li>
            <span class="f-num">5</span>
            <span class="f-lab">分钟左右</span>
          </li>
          <li>
            <span class="f-num">不</span>
            <span class="f-lab">计时</span>
          </li>
        </ul>

        <dl class="ms-rules">
          <div>
            <dt>怎么答</dt>
            <dd>每题给一对相反的描述,在中间五档里选更像你的那边。</dd>
          </div>
          <div>
            <dt>按平时的你</dt>
            <dd>凭第一直觉,不是理想中的自己。拿不准就选中间。</dd>
          </div>
          <div>
            <dt>可以中断</dt>
            <dd>不计时,关掉浏览器再回到本页可以接着答。</dd>
          </div>
        </dl>
      </section>

      <!-- ============ 右:开始 ============ -->
      <section class="ms-do">
        <div class="ms-form">
          <h2 class="fm-title">开始之前</h2>

          <div class="field">
            <label for="ms-name">姓名</label>
            <input
              id="ms-name"
              v-model="form.name"
              type="text"
              autocomplete="name"
              placeholder="你的真实姓名"
              maxlength="50"
              :class="{ err: errors.name }"
              :aria-invalid="!!errors.name"
              @input="errors.name = null"
            />
            <span v-if="errors.name" class="err-msg">{{ errors.name }}</span>
          </div>

          <div class="field">
            <label for="ms-phone">手机号</label>
            <input
              id="ms-phone"
              v-model="form.phone"
              type="tel"
              autocomplete="tel"
              placeholder="用于区分身份"
              maxlength="20"
              :class="{ err: errors.phone }"
              :aria-invalid="!!errors.phone"
              @input="errors.phone = null"
              @keyup.enter="handleStart"
            />
            <span v-if="errors.phone" class="err-msg">{{ errors.phone }}</span>
          </div>

          <button class="fm-go" :disabled="submitting" @click="handleStart">
            {{ submitting ? "正在开始" : "开始测评" }}
          </button>

          <p class="fm-note">
            {{
              cfg?.attribution ||
              "结果仅供自我认知与团队沟通参考,不作为招聘、晋升、绩效等人事决策依据;性格偏好本就会随情境和时间变化,换个时间重测结果可能不同。"
            }}
          </p>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use "./theme.scss" as t;

.ms {
  @include t.mbti-theme;
  @include t.mbti-type;

  min-height: 100dvh; /* §3.E:不用 100vh,iOS 地址栏会跳 */
  background: var(--c-bg);
  color: var(--c-ink);
  display: flex;
  align-items: center;
  padding: 48px 40px;
}

/* ---------- 非对称分栏:左 1.15fr / 右 1fr ---------- */
.ms-split {
  width: 100%;
  max-width: 1180px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: 1.15fr 1fr;
  gap: 96px;
  align-items: center;
}

/* ---------- 左:说事 ---------- */
.ms-title {
  margin: 0;
  font-size: clamp(44px, 5.2vw, 68px);
  font-weight: 600;
  line-height: 1.08;
  letter-spacing: -0.025em;
  color: var(--c-ink);
}
.ms-lede {
  margin: 24px 0 0;
  max-width: 30em;
  font-size: 17px;
  line-height: 1.75;
  color: var(--c-body);
}

.ms-facts {
  display: flex;
  align-items: baseline;
  gap: 0;
  margin: 40px 0 0;
  padding: 0;
  list-style: none;

  li {
    display: flex;
    align-items: baseline;
    gap: 7px;
    padding-right: 26px;

    & + li {
      padding-left: 26px;
      border-left: 1px solid var(--c-line);
    }
  }
}
.f-num {
  @include t.mbti-mono;
  font-size: 26px;
  font-weight: 600;
  color: var(--c-ink);
  letter-spacing: -0.02em;
}
.f-lab {
  font-size: 14px;
  color: var(--c-muted);
}

.ms-rules {
  margin: 44px 0 0;
  padding: 0;

  > div {
    display: grid;
    grid-template-columns: 108px 1fr;
    gap: 20px;
    padding: 16px 0;
    border-top: 1px solid var(--c-line);
  }
  dt {
    font-size: 14.5px;
    font-weight: 600;
    color: var(--c-ink);
  }
  dd {
    margin: 0;
    font-size: 14.5px;
    line-height: 1.75;
    color: var(--c-body);
  }
}

/* ---------- 右:开始 ---------- */
.ms-form {
  background: var(--c-panel);
  border: 1px solid var(--c-line);
  border-radius: var(--r-panel);
  box-shadow: var(--shadow-panel);
  padding: 40px 36px 32px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}
.fm-title {
  margin: 0;
  font-size: 19px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--c-ink);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 8px;

  /* §4.6:label 在上,不用 placeholder 当 label */
  label {
    font-size: 14px;
    font-weight: 500;
    color: var(--c-body);
  }
  input {
    height: 50px;
    padding: 0 15px;
    border: 1px solid var(--c-line-strong);
    border-radius: var(--r-control);
    background: var(--c-panel);
    font-family: inherit;
    font-size: 15.5px;
    color: var(--c-ink);
    outline: none;
    transition:
      border-color 0.15s ease,
      box-shadow 0.15s ease;

    /* §4.5 表单对比度:占位符也要读得清 */
    /* §4.5:占位符属于必须读得清的表单文字,用 muted 不用 faint */
    &::placeholder {
      color: var(--c-muted);
    }
    &:hover {
      border-color: var(--c-muted);
    }
    &:focus {
      border-color: var(--c-brand);
      box-shadow: 0 0 0 3px var(--c-brand-soft);
    }
    &.err {
      border-color: var(--c-warn);
      box-shadow: 0 0 0 3px var(--c-warn-soft);
    }
  }
}
.err-msg {
  font-size: 13.5px;
  color: var(--c-warn);
}

.fm-go {
  margin-top: 2px;
  height: 52px;
  border: 0;
  border-radius: var(--r-control);
  background: var(--c-brand);
  color: var(--c-brand-ink); /* §4.5 按钮对比度:亮底配深字 / 深底配亮字 */
  font-family: inherit;
  font-size: 16px;
  font-weight: 500;
  letter-spacing: 0.01em;
  white-space: nowrap; /* §4.5 CTA 不许折行 */
  cursor: pointer;
  transition:
    filter 0.15s ease,
    transform 0.1s ease;

  &:hover:not(:disabled) {
    filter: brightness(1.08);
  }
  /* §4.5 触觉反馈 */
  &:active:not(:disabled) {
    transform: translateY(1px);
  }
  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

.fm-note {
  margin: 2px 0 0;
  font-size: 13px;
  line-height: 1.75;
  color: var(--c-muted);
}

/* ---------- 窄屏:严格单列(§7 MOBILE OVERRIDE) ---------- */
@media (max-width: 1024px) {
  .ms-split {
    grid-template-columns: 1fr;
    gap: 44px;
    max-width: 620px;
  }
}
@media (max-width: 640px) {
  .ms {
    padding: 32px 18px 48px;
    align-items: flex-start;
  }
  .ms-lede {
    font-size: 15.5px;
    margin-top: 18px;
  }
  .ms-facts {
    margin-top: 30px;

    li {
      padding-right: 16px;

      & + li {
        padding-left: 16px;
      }
    }
  }
  .f-num {
    font-size: 21px;
  }
  .ms-rules {
    margin-top: 32px;

    > div {
      grid-template-columns: 1fr;
      gap: 6px;
    }
  }
  .ms-form {
    padding: 28px 22px 24px;
  }
}
</style>

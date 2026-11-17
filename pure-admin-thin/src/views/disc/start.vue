<script setup lang="ts">
import { ref, reactive, onMounted } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import axios from "axios";
import { discApi, saveSession, loadSession, clearSession } from "@/api/disc";

defineOptions({ name: "DiscStart" });

const router = useRouter();
const submitting = ref(false);

const cfg = ref<{ total_groups: number; total_items: number } | null>(null);

async function loadCfg() {
  try {
    cfg.value = (await axios.get("/api/disc/config")).data;
  } catch {
    cfg.value = { total_groups: 28, total_items: 112 };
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
    const res = await discApi.start(
      form.name.trim(),
      form.phone.trim().replace(/[\s-]/g, "")
    );
    saveSession({ attempt_id: res.attempt_id, token: res.token });
    router.push(`/disc/take/${res.attempt_id}`);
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
    const res = await discApi.resume(sess.attempt_id, sess.token);
    if (res.status !== "in_progress") {
      clearSession();
      return;
    }
    const action = await ElMessageBox.confirm(
      "检测到你有未完成的 DISC 测评。继续作答?",
      "未完成的测评",
      {
        confirmButtonText: "继续作答",
        cancelButtonText: "重新开始",
        type: "info"
      }
    ).catch(() => "cancel");
    if (action !== "cancel") {
      router.push(`/disc/take/${sess.attempt_id}`);
    } else {
      clearSession();
    }
  } catch {
    clearSession();
  }
});
</script>

<template>
  <div class="disc-start">
    <div class="bg-grid" aria-hidden="true" />

    <main class="ds-card">
      <header class="ds-head">
        <div class="ds-eyebrow mono">DISC · 行为风格测评</div>
        <h1 class="ds-title">DISC 性格测评</h1>
        <p class="ds-sub">迈为科技 · 了解你的行为风格</p>
      </header>

      <section class="ds-meta">
        <div class="meta-cell">
          <div class="meta-num mono">{{ cfg?.total_groups ?? 28 }}</div>
          <div class="meta-lab">题组</div>
        </div>
        <div class="meta-sep" />
        <div class="meta-cell">
          <div class="meta-num mono">~5<span class="meta-unit">'</span></div>
          <div class="meta-lab">约需</div>
        </div>
        <div class="meta-sep" />
        <div class="meta-cell">
          <div class="meta-num mono">∞</div>
          <div class="meta-lab">不计时</div>
        </div>
      </section>

      <section class="ds-rules">
        <div class="rules-eyebrow mono">RULES · 作答须知</div>
        <ul class="rules-list">
          <li>
            每屏一组
            <strong>4 个形容词</strong
            >，各选一个<strong>最像你</strong>、一个<strong>最不像你</strong>的
          </li>
          <li><strong>没有对错</strong>，凭第一直觉、以工作中的你为准</li>
          <li>
            <strong>不计时</strong>，中途可关闭，凭手机号<strong>续答</strong>
          </li>
          <li>
            全部完成后即可看到你的 <strong>D / I / S / C 画像</strong>与解读
          </li>
        </ul>
      </section>

      <section class="ds-form">
        <div class="form-eyebrow mono">PROFILE · 你的信息</div>

        <div class="field">
          <label>姓名</label>
          <input
            v-model="form.name"
            type="text"
            placeholder="请输入真实姓名"
            maxlength="50"
            :class="{ err: errors.name }"
            @input="errors.name = null"
          />
          <span v-if="errors.name" class="err-msg">{{ errors.name }}</span>
        </div>

        <div class="field">
          <label>手机号</label>
          <input
            v-model="form.phone"
            type="tel"
            placeholder="作为身份标识，可凭此续答"
            maxlength="20"
            :class="{ err: errors.phone }"
            @input="errors.phone = null"
            @keyup.enter="handleStart"
          />
          <span v-if="errors.phone" class="err-msg">{{ errors.phone }}</span>
        </div>

        <button class="ds-submit" :disabled="submitting" @click="handleStart">
          <span v-if="!submitting">开始测评</span>
          <span v-else class="mono">STARTING...</span>
          <span class="ds-submit-arrow">→</span>
        </button>

        <p class="ds-disclaimer mono">
          点击「开始测评」即视为同意作答规则。<br />
          DISC 描述的是行为风格、无关能力高低，结果仅用于了解与协作。
        </p>
      </section>

      <footer class="ds-foot mono">
        © MAIWEI TECH · DISC ASSESSMENT · 2026
      </footer>
    </main>
  </div>
</template>

<style scoped lang="scss">
.disc-start {
  min-height: 100vh;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 56px 24px 80px;
  background: #fafaf5;
  position: relative;
  isolation: isolate;
  font-family: var(--font-sans, "Inter", "PingFang SC", sans-serif);
}
.mono {
  font-family: var(--font-mono, "JetBrains Mono", "Menlo", monospace);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.bg-grid {
  position: fixed;
  inset: 0;
  background-image:
    linear-gradient(rgb(2 78 186 / 0.04) 1px, transparent 1px),
    linear-gradient(90deg, rgb(2 78 186 / 0.04) 1px, transparent 1px);
  background-size: 64px 64px;
  mask-image: radial-gradient(
    ellipse 80% 60% at 50% 30%,
    #000 40%,
    transparent 100%
  );
  pointer-events: none;
  z-index: -1;
}
.ds-card {
  width: 100%;
  max-width: 640px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 56px 56px 48px;
  position: relative;
  box-shadow: 0 8px 32px rgb(2 78 186 / 0.06);
  &::before {
    content: "";
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 4px;
    background: linear-gradient(90deg, #024eba, #4a8df0);
    border-radius: 12px 12px 0 0;
  }
}
.ds-head {
  margin-bottom: 36px;
}
.ds-eyebrow {
  font-size: 12px;
  letter-spacing: 0.24em;
  font-weight: 500;
  color: #024eba;
  margin-bottom: 16px;
}
.ds-title {
  font-size: 44px;
  font-weight: 600;
  letter-spacing: -0.02em;
  margin: 0 0 10px;
  color: #18181b;
  position: relative;
  padding-left: 20px;
  &::before {
    content: "";
    position: absolute;
    left: 0;
    top: 12px;
    bottom: 12px;
    width: 4px;
    background: #024eba;
  }
}
.ds-sub {
  font-size: 16px;
  color: #71717a;
  margin: 0;
  letter-spacing: 0.04em;
  padding-left: 20px;
}
.ds-meta {
  display: flex;
  align-items: stretch;
  justify-content: space-around;
  padding: 26px 0;
  border-top: 1px solid #e5e7eb;
  border-bottom: 1px solid #e5e7eb;
  margin-bottom: 36px;
}
.meta-cell {
  flex: 1;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}
.meta-num {
  font-size: 44px;
  font-weight: 600;
  color: #18181b;
  line-height: 1;
  letter-spacing: -0.02em;
}
.meta-unit {
  font-size: 22px;
  color: #71717a;
  margin-left: 2px;
  font-weight: 500;
}
.meta-lab {
  font-size: 12px;
  color: #71717a;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  font-weight: 500;
}
.meta-sep {
  width: 1px;
  background: #e5e7eb;
  align-self: center;
  height: 44px;
}
.ds-rules {
  background: rgb(2 78 186 / 0.03);
  border-left: 3px solid #024eba;
  border-radius: 0 6px 6px 0;
  padding: 20px 22px;
  margin-bottom: 36px;
}
.rules-eyebrow {
  font-size: 11.5px;
  letter-spacing: 0.2em;
  font-weight: 600;
  color: #024eba;
  margin-bottom: 12px;
  text-transform: uppercase;
}
.rules-list {
  margin: 0;
  padding-left: 20px;
  font-size: 14.5px;
  line-height: 1.9;
  color: #3f3f46;
  strong {
    color: #024eba;
    font-weight: 600;
  }
}
.ds-form {
  display: flex;
  flex-direction: column;
  gap: 20px;
}
.form-eyebrow {
  font-size: 11.5px;
  letter-spacing: 0.2em;
  font-weight: 600;
  color: #18181b;
  margin-bottom: -2px;
  text-transform: uppercase;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 8px;
  position: relative;
  label {
    font-size: 13px;
    color: #71717a;
    letter-spacing: 0.04em;
    font-weight: 500;
  }
  input {
    height: 48px;
    padding: 0 16px;
    border: 1px solid #d4d4d8;
    border-radius: 6px;
    background: #fff;
    font-size: 15px;
    color: #18181b;
    font-family: inherit;
    transition:
      border-color 0.15s,
      box-shadow 0.15s;
    outline: none;
    &:hover {
      border-color: #a1a1aa;
    }
    &:focus {
      border-color: #024eba;
      box-shadow: 0 0 0 3px rgb(2 78 186 / 0.12);
    }
    &.err {
      border-color: #dc2626;
      box-shadow: 0 0 0 3px rgb(220 38 38 / 0.08);
    }
  }
  .err-msg {
    font-size: 11.5px;
    color: #dc2626;
    margin-top: -2px;
    font-family: var(--font-mono);
    letter-spacing: 0.04em;
  }
}
.ds-submit {
  margin-top: 12px;
  height: 54px;
  background: #024eba;
  border: 1px solid #013a8c;
  border-radius: 6px;
  color: #fff;
  font-size: 16px;
  font-weight: 500;
  letter-spacing: 0.16em;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  transition:
    background 0.15s,
    transform 0.1s,
    box-shadow 0.15s;
  font-family: inherit;
  &:hover:not(:disabled) {
    background: #013a8c;
    box-shadow: 0 6px 16px rgb(2 78 186 / 0.32);
    transform: translateY(-1px);
    .ds-submit-arrow {
      transform: translateX(4px);
    }
  }
  &:active:not(:disabled) {
    transform: translateY(0);
  }
  &:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }
}
.ds-submit-arrow {
  font-family: var(--font-mono);
  font-size: 18px;
  transition: transform 0.2s ease-out;
}
.ds-disclaimer {
  margin: 0;
  padding-top: 14px;
  font-size: 11.5px;
  letter-spacing: 0.06em;
  color: #a1a1aa;
  text-align: center;
  line-height: 1.7;
}
.ds-foot {
  margin-top: 36px;
  padding-top: 20px;
  border-top: 1px solid #e5e7eb;
  text-align: center;
  font-size: 9px;
  letter-spacing: 0.24em;
  color: #d4d4d8;
}
@media (max-width: 640px) {
  .ds-card {
    padding: 32px 24px;
  }
  .ds-title {
    font-size: 30px;
  }
  .meta-num {
    font-size: 28px;
  }
}
</style>

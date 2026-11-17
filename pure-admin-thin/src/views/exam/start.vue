<script setup lang="ts">
import { ref, reactive, onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { examApi, saveSession, loadSession, clearSession } from "@/api/exam";

defineOptions({ name: "ExamStart" });

const route = useRoute();
const router = useRouter();
const submitting = ref(false);

const paperCode = (route.params.code as string) || "";

const publicCfg = ref<{
  paper_name?: string;
  duration_minutes: number;
  total_questions: number;
  total_score: number;
  score_per_question: number;
  section_count: number;
} | null>(null);

async function loadPublicCfg() {
  try {
    publicCfg.value = paperCode
      ? await examApi.paperInfo(paperCode)
      : await examApi.config();
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "该考试链接无效或试卷已停用");
  }
}

const form = reactive({
  name: "",
  phone: ""
});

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
    const res = await examApi.start(
      form.name.trim(),
      form.phone.trim().replace(/[\s-]/g, ""),
      paperCode || undefined
    );
    saveSession({ attempt_id: res.attempt_id, token: res.token });
    router.push(`/exam/take/${res.attempt_id}`);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "开始失败");
  } finally {
    submitting.value = false;
  }
}

// 检查是否已有进行中的会话
onMounted(async () => {
  loadPublicCfg();
  const sess = loadSession();
  if (!sess) return;
  try {
    const res = await examApi.resume(sess.attempt_id, sess.token);
    // 如果已交卷,清掉(让候选人重新开始)
    // 这里我们不强制让他续答 — 让他选
    const action = await ElMessageBox.confirm(
      `检测到你有未完成的考试(开考时间 ${new Date(res.deadline_at).toLocaleString()} 截止)。继续答题?`,
      "未完成的考试",
      {
        confirmButtonText: "继续答题",
        cancelButtonText: "重新开始",
        type: "info"
      }
    ).catch(() => "cancel");
    if (action !== "cancel") {
      router.push(`/exam/take/${sess.attempt_id}`);
    } else {
      clearSession();
    }
  } catch {
    clearSession();
  }
});
</script>

<template>
  <div class="ex-start">
    <!-- 装饰背景 -->
    <div class="bg-grid" aria-hidden="true" />

    <main class="es-card">
      <header class="es-head">
        <div class="es-eyebrow mono">EXAM · 跨境运营专业能力测试</div>
        <h1 class="es-title">面试考试</h1>
        <p class="es-sub">
          {{ publicCfg?.paper_name || "迈为科技 · 跨境电商运营岗" }}
        </p>
      </header>

      <section class="es-meta">
        <div class="meta-cell">
          <div class="meta-num mono">
            {{ publicCfg?.total_questions ?? "—" }}
          </div>
          <div class="meta-lab">题目</div>
        </div>
        <div class="meta-sep" />
        <div class="meta-cell">
          <div class="meta-num mono">{{ publicCfg?.total_score ?? "—" }}</div>
          <div class="meta-lab">满分</div>
        </div>
        <div class="meta-sep" />
        <div class="meta-cell">
          <div class="meta-num mono">
            {{ publicCfg?.duration_minutes ?? "—"
            }}<span class="meta-unit">'</span>
          </div>
          <div class="meta-lab">限时</div>
        </div>
      </section>

      <section class="es-rules">
        <div class="rules-eyebrow mono">RULES · 答题须知</div>
        <ul class="rules-list">
          <li>
            共
            <strong>{{ publicCfg?.total_questions ?? "—" }}</strong> 道单选题,
            每题 {{ publicCfg?.score_per_question ?? "—" }} 分,
            <strong>满分 {{ publicCfg?.total_score ?? "—" }}</strong>
          </li>
          <li>
            <strong>限时 {{ publicCfg?.duration_minutes ?? "—" }} 分钟</strong
            >,倒计时归零自动交卷
          </li>
          <li>题序与选项均经随机打乱,每位考生看到的顺序不同</li>
        </ul>
      </section>

      <section class="es-form">
        <div class="form-eyebrow mono">CANDIDATE · 候选人信息</div>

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
            placeholder="作为身份标识,可凭此续答"
            maxlength="20"
            :class="{ err: errors.phone }"
            @input="errors.phone = null"
            @keyup.enter="handleStart"
          />
          <span v-if="errors.phone" class="err-msg">{{ errors.phone }}</span>
        </div>

        <button class="es-submit" :disabled="submitting" @click="handleStart">
          <span v-if="!submitting">开始考试</span>
          <span v-else class="mono">STARTING...</span>
          <span class="es-submit-arrow">→</span>
        </button>

        <p class="es-disclaimer mono">
          点击「开始考试」即视为同意作答规则。<br />
          本次答题结果仅用于面试评估,迈为科技不会用于其它用途。
        </p>
      </section>

      <footer class="es-foot mono">
        © MAIWEI TECH · CROSS-BORDER OPS · 2026
      </footer>
    </main>
  </div>
</template>

<style scoped lang="scss">
.ex-start {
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

/* 网格底纹 */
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

.es-card {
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

/* 头 */
.es-head {
  margin-bottom: 36px;
}
.es-eyebrow {
  font-size: 12px;
  letter-spacing: 0.24em;
  font-weight: 500;
  color: #024eba;
  margin-bottom: 16px;
}
.es-title {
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
.es-sub {
  font-size: 16px;
  color: #71717a;
  margin: 0;
  letter-spacing: 0.04em;
  padding-left: 20px;
}

/* meta KPI 横条 */
.es-meta {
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

/* 规则 */
.es-rules {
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

/* 表单 */
.es-form {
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

.es-submit {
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
    .es-submit-arrow {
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
.es-submit-arrow {
  font-family: var(--font-mono);
  font-size: 18px;
  transition: transform 0.2s ease-out;
}

.es-disclaimer {
  margin: 0;
  padding-top: 14px;
  font-size: 11.5px;
  letter-spacing: 0.06em;
  color: #a1a1aa;
  text-align: center;
  line-height: 1.7;
}

.es-foot {
  margin-top: 36px;
  padding-top: 20px;
  border-top: 1px solid #e5e7eb;
  text-align: center;
  font-size: 9px;
  letter-spacing: 0.24em;
  color: #d4d4d8;
}

@media (max-width: 640px) {
  .es-card {
    padding: 32px 24px;
  }
  .es-title {
    font-size: 30px;
  }
  .meta-num {
    font-size: 28px;
  }
}
</style>

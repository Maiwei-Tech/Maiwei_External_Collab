<script setup lang="ts">
import { ref, reactive, computed } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { http } from "@/utils/http";
import { storageLocal } from "@pureadmin/utils";
import { userKey, type DataInfo } from "@/utils/auth";
import { useUserStoreHook } from "@/store/modules/user";

defineOptions({ name: "ChangePassword" });

const router = useRouter();
const formRef = ref<FormInstance>();
const submitting = ref(false);

const form = reactive({
  old_password: "",
  new_password: "",
  confirm: ""
});

const userInfo = storageLocal().getItem<DataInfo<number>>(userKey);
const isForced = computed(() => !!userInfo?.mustChangePassword);

const rules: FormRules = {
  old_password: [{ required: true, message: "请输入原密码", trigger: "blur" }],
  new_password: [
    { required: true, message: "请输入新密码", trigger: "blur" },
    { min: 6, message: "至少 6 位", trigger: "blur" },
    {
      validator: (_r, v, cb) => {
        if (v === "REPLACE_ME_EXTERNAL_SECRET") cb(new Error("不能使用默认密码"));
        else cb();
      },
      trigger: "blur"
    }
  ],
  confirm: [
    { required: true, message: "请再次输入新密码", trigger: "blur" },
    {
      validator: (_r, v, cb) => {
        if (v !== form.new_password) cb(new Error("两次输入不一致"));
        else cb();
      },
      trigger: "blur"
    }
  ]
};

async function submit() {
  if (!formRef.value) return;
  await formRef.value.validate();
  submitting.value = true;
  try {
    await http.request("post", "/api/users/me/change-password", {
      data: {
        old_password: form.old_password,
        new_password: form.new_password
      }
    });
    ElMessage.success("密码已更新,请妥善保管");

    // 清掉本地的 mustChangePassword 标记
    const u = storageLocal().getItem<any>(userKey);
    if (u) {
      u.mustChangePassword = false;
      storageLocal().setItem(userKey, u);
    }

    // 强制改密流程改完进首页;从头像菜单进来的退回原来那页 —— 没有来路
    // (直接输地址进来的)才去首页,否则 back() 会退出门户。
    setTimeout(() => {
      if (!isForced.value && window.history.state?.back) router.back();
      else router.push("/welcome");
    }, 600);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || "修改失败");
  } finally {
    submitting.value = false;
  }
}

function handleLogout() {
  useUserStoreHook().logOut();
}
</script>

<template>
  <div class="cp-page">
    <div class="cp-card">
      <div class="cp-head">
        <h1 class="cp-title">修改登录密码</h1>
        <p v-if="isForced" class="cp-banner">
          您当前使用的是<strong>默认密码</strong>,必须修改后才能继续使用门户。
        </p>
        <p v-else class="cp-sub">请定期更换密码,确保账号安全。</p>
      </div>

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        size="large"
        class="cp-form"
        @submit.prevent="submit"
      >
        <el-form-item label="原密码" prop="old_password">
          <el-input
            v-model="form.old_password"
            type="password"
            show-password
            :placeholder="isForced ? '默认密码 REPLACE_ME_EXTERNAL_SECRET' : '请输入当前密码'"
            autocomplete="current-password"
          />
        </el-form-item>

        <el-form-item label="新密码" prop="new_password">
          <el-input
            v-model="form.new_password"
            type="password"
            show-password
            placeholder="至少 6 位"
            autocomplete="new-password"
          />
        </el-form-item>

        <el-form-item label="再次输入新密码" prop="confirm">
          <el-input
            v-model="form.confirm"
            type="password"
            show-password
            placeholder="再输入一次确认"
            autocomplete="new-password"
            @keyup.enter="submit"
          />
        </el-form-item>

        <div class="cp-actions">
          <el-button
            type="primary"
            size="large"
            :loading="submitting"
            class="cp-submit"
            @click="submit"
          >
            提交修改
          </el-button>
          <el-button v-if="isForced" size="large" text @click="handleLogout">
            退出登录
          </el-button>
        </div>
      </el-form>
    </div>
  </div>
</template>

<style scoped lang="scss">
.cp-page {
  min-height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 56px 24px;
  background: var(--surface-base);
}

.cp-card {
  width: 100%;
  max-width: 460px;
  background: var(--surface-panel);
  border: 1px solid var(--studio-line);
  border-radius: var(--studio-radius);
  padding: 42px 42px 38px;
  position: relative;
  box-shadow: var(--shadow-1);
}

.cp-head {
  margin-bottom: 28px;
}
.cp-title {
  font-size: 18px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--ink-strong);
  margin: 0 0 12px;
}
.cp-banner {
  background: color-mix(in srgb, var(--danger) 7%, var(--surface-panel));
  border-left: 3px solid var(--danger);
  padding: 12px 14px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--danger);
  border-radius: 0 calc(var(--radius-lg) + 4px) calc(var(--radius-lg) + 4px) 0;
  margin: 12px 0 0;

  strong {
    font-weight: 600;
    margin: 0 2px;
  }
}
.cp-sub {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
  color: var(--ink-muted);
}

.cp-form {
  :deep(.el-form-item__label) {
    font-size: 13.5px;
    color: var(--ink-muted);
    font-weight: 600;
    letter-spacing: 0;
    padding-bottom: 6px;
  }
  :deep(.el-input__wrapper) {
    border-radius: calc(var(--radius-lg) + 4px);
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--line) 84%, transparent) inset !important;
    background: color-mix(
      in srgb,
      var(--surface-panel) 88%,
      var(--surface-base)
    );

    &.is-focus {
      box-shadow:
        0 0 0 1px var(--brand-600) inset,
        0 0 0 4px color-mix(in srgb, var(--brand-600) 10%, transparent) !important;
    }
  }
  :deep(.el-input__inner) {
    font-size: 14px;
  }
}

.cp-actions {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-top: 28px;
}
.cp-submit {
  flex: 1;
  letter-spacing: 0.04em;
  font-weight: 700;
  border-radius: calc(var(--radius-lg) + 4px);
}

@media (max-width: 640px) {
  .cp-page {
    padding: 24px 14px;
  }
  .cp-card {
    padding: 30px 22px 26px;
  }
  .cp-sub,
  .cp-banner {
    font-size: 14px;
  }
  .cp-actions {
    flex-direction: column-reverse;
    align-items: stretch;
    gap: 10px;
    margin-top: 22px;
  }
  .cp-submit {
    width: 100%;
    height: 46px;
  }
}
</style>

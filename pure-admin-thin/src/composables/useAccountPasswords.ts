import { onDeactivated, onBeforeUnmount, ref } from "vue";
import { ElMessage } from "element-plus";

/** 两个账号页共用:密码仅在显式操作后读取,退出/切人/刷新即清除。 */
export function useAccountPasswords(
  reveal: (id: number) => Promise<{ password: string }>,
  copyText: (text: string, label: string) => Promise<void>
) {
  const passwords = ref<Record<number, string>>({});
  const passwordLoading = ref<Record<number, boolean>>({});
  let generation = 0;

  function clearPasswords() {
    generation += 1;
    passwords.value = {};
    passwordLoading.value = {};
  }
  onDeactivated(clearPasswords);
  onBeforeUnmount(clearPasswords);

  async function readPassword(id: number, copy: boolean) {
    if (passwordLoading.value[id]) return;
    const requestGeneration = generation;
    passwordLoading.value[id] = true;
    try {
      const result = await reveal(id);
      // 旧页面/旧员工的在途响应不能把已清除的密码写回来。
      if (requestGeneration !== generation) return;
      if (copy) await copyText(result.password, "密码");
      else passwords.value[id] = result.password;
    } catch {
      if (requestGeneration === generation)
        ElMessage.error("密码读取失败，请重试");
    } finally {
      if (requestGeneration === generation) delete passwordLoading.value[id];
    }
  }

  function togglePassword(id: number) {
    if (id in passwords.value) delete passwords.value[id];
    else void readPassword(id, false);
  }

  function copyPassword(id: number) {
    // 每次复制都重新鉴权和审计,也不把返回值留在列表或表单里。
    void readPassword(id, true);
  }

  return {
    passwords,
    passwordLoading,
    clearPasswords,
    togglePassword,
    copyPassword
  };
}

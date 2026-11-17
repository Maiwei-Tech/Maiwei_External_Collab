<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { createTraceCamera } from "./traceCamera";
import { chooseTraceCandidate } from "./traceCode";

const emit = defineEmits<{
  code: [value: string];
  cancel: [];
  manual: [];
}>();
const video = ref<HTMLVideoElement>();
const error = ref("");
let disposed = false;
let camera: ReturnType<typeof createTraceCamera> | undefined;
type Decoder = {
  warmup: () => Promise<string>;
  unavailable: () => boolean;
  decode: (video: HTMLVideoElement) => Promise<string | null>;
  decodeCandidates?: (video: HTMLVideoElement) => Promise<{ raw: string }[]>;
};

async function loadDecoder(): Promise<Decoder> {
  const target = window as Window & { MWScan?: Decoder };
  if (target.MWScan) return target.MWScan;
  await new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "/purchase-warehouse-app/lib/scan-decoder.js";
    script.onload = () => resolve();
    script.onerror = () => {
      script.remove();
      reject(new Error("扫码组件读取失败"));
    };
    document.head.appendChild(script);
  });
  if (!target.MWScan) throw new Error("扫码组件不可用");
  return target.MWScan;
}
function close(action: "cancel" | "manual") {
  camera?.stop();
  disposed = true;
  if (action === "manual") emit("manual");
  else emit("cancel");
}
onMounted(async () => {
  if (!navigator.mediaDevices?.getUserMedia) {
    error.value = "当前环境不能使用相机，请回查询框输入单号。";
    return;
  }
  try {
    const decoder = await loadDecoder();
    await decoder.warmup();
    if (disposed) return;
    if (decoder.unavailable())
      throw new Error("扫码组件不可用，请回查询框输入单号。");
    camera = createTraceCamera({
      video: video.value!,
      getMedia: () =>
        navigator.mediaDevices.getUserMedia({
          video: {
            facingMode: { ideal: "environment" },
            width: { ideal: 1280 }
          },
          audio: false
        }),
      decode: async frame => {
        if (!decoder.decodeCandidates) return decoder.decode(frame);
        const codes = await decoder.decodeCandidates(frame);
        if (!codes.length) return null;
        try {
          const code = chooseTraceCandidate(codes);
          error.value = code ? "" : "未识别出查询标签，请重扫或输入单号。";
          return code;
        } catch (e: any) {
          error.value = e.message;
          return null;
        }
      },
      onCode: code => emit("code", code),
      onError: () => {
        error.value =
          "相机未能打开或已中断，请检查相机权限，或回查询框输入单号。";
      }
    });
    await camera.start();
  } catch (e: any) {
    if (!disposed)
      error.value = e?.message || "相机不可用，请回查询框输入单号。";
  }
});
onBeforeUnmount(() => {
  disposed = true;
  camera?.stop();
});
</script>

<template>
  <el-dialog
    :model-value="true"
    title="扫码查询"
    fullscreen
    append-to-body
    :show-close="false"
    :close-on-click-modal="false"
    @close="close('cancel')"
  >
    <template #header="{ titleId }"
      ><header>
        <h2 :id="titleId">扫码查询</h2>
        <el-button @click="close('cancel')">取消</el-button>
      </header></template
    >
    <div class="trace-camera">
      <p>对准快递面单、单件标签、子件标签或板码。</p>
      <video ref="video" autoplay muted playsinline aria-label="扫码取景画面" />
      <p v-if="error" class="camera-error" role="status">{{ error }}</p>
      <el-button class="camera-manual" @click="close('manual')"
        >无法扫码？回查询框输入</el-button
      >
      <p>扫码只查询，不改变质检、上板或入库状态。</p>
    </div>
  </el-dialog>
</template>

<style scoped>
.trace-camera {
  display: flex;
  flex-direction: column;
  gap: 16px;
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: var(--text-reading);
  overflow: auto;
}
header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
h2 {
  margin: 0;
  font-size: var(--text-lg);
  color: var(--ink-strong);
}
p {
  margin: 0;
  line-height: 1.6;
}
video {
  display: block;
  width: 100%;
  max-width: 680px;
  min-height: 200px;
  max-height: 55dvh;
  aspect-ratio: 4/3;
  object-fit: cover;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  margin-inline: auto;
}
.camera-error {
  color: var(--danger-ink);
}
.camera-manual {
  min-height: 44px;
  align-self: center;
  margin: 0;
  white-space: normal;
}
@media (max-width: 640px) {
  .trace-camera {
    gap: 12px;
  }
}
</style>

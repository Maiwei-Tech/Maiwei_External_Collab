/** 单次相机会话：关闭后迟到的授权结果也立即释放，不重新点亮镜头。 */
export function createTraceCamera(options: {
  video: HTMLVideoElement;
  getMedia: () => Promise<MediaStream>;
  decode: (video: HTMLVideoElement) => Promise<string | null>;
  onCode: (value: string) => void;
  onError: () => void;
}) {
  let active = true;
  let stream: MediaStream | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  function stop() {
    active = false;
    clearTimeout(timer);
    stream?.getTracks().forEach(track => track.stop());
    stream = null;
    options.video.srcObject = null;
  }
  async function read() {
    if (!active) return;
    const value = await options.decode(options.video);
    if (!active) return;
    if (value) {
      stop();
      options.onCode(value);
      return;
    }
    timer = setTimeout(() => void read().catch(fail), 100);
  }
  function fail() {
    if (!active) return;
    stop();
    options.onError();
  }
  async function start() {
    try {
      const acquired = await options.getMedia();
      if (!active) {
        acquired.getTracks().forEach(track => track.stop());
        return;
      }
      stream = acquired;
      options.video.srcObject = stream;
      await options.video.play();
      if (active) await read();
    } catch {
      fail();
    }
  }
  return { start, stop };
}

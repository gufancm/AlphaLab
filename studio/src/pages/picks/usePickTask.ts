import { useCallback, useEffect, useRef, useState } from "react";
import { readTask, submitTask } from "../../api/picks";
import type { Channel, PickTask, TaskInput } from "../../api/picks";

/** A route owns its polling timer only. Submission and results belong to the server. */
export function usePickTask(channel: Channel) {
  const [task, show] = useState<PickTask | null>();
  const [error, fail] = useState("");
  const [sending, wait] = useState(false);
  const [refresh, request] = useState(0);
  const version = useRef(0);
  const submitted = useRef("");
  const running = task?.status === "running";
  useEffect(() => {
    if (sending) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const id = version.current;
      let delay = 12000;
      try {
        const response = await readTask(channel);
        if (stopped || id !== version.current) return;
        show(response.task);
        if (response.task?.status === "running") delay = 1500;
        fail("");
      } catch {
        if (stopped || id !== version.current) return;
        fail("暂时无法读取后台进度。正在重新连接，请勿重复提交。");
        delay = 3000;
      }
      timer = setTimeout(poll, delay);
    }
    const focus = () => request((n) => n + 1);
    window.addEventListener("focus", focus);
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
      window.removeEventListener("focus", focus);
    };
  }, [channel, refresh, sending]);
  const [rejected, reject] = useState("");
  const begin = useCallback(async (input: TaskInput) => {
    version.current++;
    wait(true);
    fail("");
    reject("");
    try {
      const response = await submitTask(input);
      submitted.current = response.task.run;
      show(response.task);
    } catch (e) {
      reject(e instanceof Error ? e.message : "未能提交，正在核对后台状态。");
    } finally {
      wait(false);
    }
  }, []);
  return {
    task,
    begin,
    submitted,
    waiting: running || sending || task === undefined || !!error,
    message: error || rejected,
    sending,
  };
}

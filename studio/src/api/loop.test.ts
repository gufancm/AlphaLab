import { describe, expect, it, vi } from "vitest";
import type { Job } from "./loop";
import { active, mergeJob, subscribe } from "./loop";

const fixture = (revision: number, id = "a") => ({ revision, id, status: "running" } as Job);

describe("loop updates", () => {
  it("ignores stale events and events for another selection", () => {
    const job = fixture(5);
    expect(mergeJob(job, fixture(3))).toBe(job);
    expect(mergeJob(job, fixture(6, "b"))).toBe(job);
    expect(mergeJob(job, fixture(6))?.revision).toBe(6);
  });
  it("streams through a pause request and stops at approval", () => {
    expect(active("pausing")).toBe(true);
    expect(active("approval")).toBe(false);
    expect(active("failed")).toBe(false);
  });
  it("closes the event stream on terminal checkpoints", () => {
    const close = vi.fn();
    let stream!: EventSource;
    vi.stubGlobal("EventSource", class {
      close = close;
      constructor() { stream = this as unknown as EventSource; }
    });
    try {
      const update = vi.fn();
      subscribe("x", update, vi.fn());
      stream.onmessage?.(new MessageEvent("message", { data: JSON.stringify({status: "completed"}) }));
      expect(update).toHaveBeenCalledWith({status: "completed"});
      expect(close).toHaveBeenCalledTimes(1);
    } finally { vi.unstubAllGlobals(); }
  });
});

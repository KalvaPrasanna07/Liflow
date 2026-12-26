import { describe, expect, it } from "vitest";
import { scoreTask } from "./index";

describe("schedule task priority", () => {
  it("scores urgent tasks above low-priority tasks", () => {
    const urgent = scoreTask({ priority: "URGENT", deadline: new Date(Date.now() + 86400000), estimatedMinutes: 30 });
    const low = scoreTask({ priority: "LOW", deadline: null, estimatedMinutes: 30 });
    expect(urgent).toBeGreaterThan(low);
  });

  it("moves near deadlines ahead of tasks without deadlines", () => {
    const near = scoreTask({ priority: "MEDIUM", deadline: new Date(Date.now() + 86400000), estimatedMinutes: 30 });
    const none = scoreTask({ priority: "MEDIUM", deadline: null, estimatedMinutes: 30 });
    expect(near).toBeGreaterThan(none);
  });
});

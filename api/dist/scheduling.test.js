"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
const vitest_1 = require("vitest");
const index_1 = require("./index");
(0, vitest_1.describe)("schedule task priority", () => {
    (0, vitest_1.it)("scores urgent tasks above low-priority tasks", () => {
        const urgent = (0, index_1.scoreTask)({ priority: "URGENT", deadline: new Date(Date.now() + 86400000), estimatedMinutes: 30 });
        const low = (0, index_1.scoreTask)({ priority: "LOW", deadline: null, estimatedMinutes: 30 });
        (0, vitest_1.expect)(urgent).toBeGreaterThan(low);
    });
    (0, vitest_1.it)("moves near deadlines ahead of tasks without deadlines", () => {
        const near = (0, index_1.scoreTask)({ priority: "MEDIUM", deadline: new Date(Date.now() + 86400000), estimatedMinutes: 30 });
        const none = (0, index_1.scoreTask)({ priority: "MEDIUM", deadline: null, estimatedMinutes: 30 });
        (0, vitest_1.expect)(near).toBeGreaterThan(none);
    });
});

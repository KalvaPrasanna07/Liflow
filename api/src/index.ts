import "dotenv/config";
import express, { NextFunction, Request, Response } from "express";
import cors from "cors";
import helmet from "helmet";
import rateLimit from "express-rate-limit";
import bcrypt from "bcryptjs";
import jwt, { JwtPayload } from "jsonwebtoken";
import crypto from "node:crypto";
import { PrismaClient } from "@prisma/client";
import { z } from "zod";
import swaggerUi from "swagger-ui-express";

const app = express();
const prisma = new PrismaClient();
const jwtSecret = process.env.JWT_SECRET || "development-only-change-me";
const refreshSecret = process.env.REFRESH_SECRET || "development-refresh-change-me";

app.use(helmet());
app.use(cors({ origin: process.env.CORS_ORIGIN || "http://localhost:5173", credentials: true }));
app.use(express.json({ limit: "1mb" }));
app.use(rateLimit({ windowMs: 15 * 60 * 1000, limit: 300 }));

type AuthedRequest = Request & { userId?: string };

function routeParam(req: Request, key: string): string {
  const value = req.params[key];
  return Array.isArray(value) ? value[0] : value;
}

function signAccess(userId: string) {
  return jwt.sign({ sub: userId }, jwtSecret, { expiresIn: "15m" });
}

function requireAuth(req: AuthedRequest, res: Response, next: NextFunction) {
  const token = req.headers.authorization?.replace(/^Bearer /, "");
  if (!token) return res.status(401).json({ error: "Authentication required" });
  try {
    const payload = jwt.verify(token, jwtSecret) as JwtPayload;
    req.userId = payload.sub;
    return next();
  } catch {
    return res.status(401).json({ error: "Invalid or expired access token" });
  }
}

async function audit(req: AuthedRequest, action: string, resource: string, details?: string) {
  await prisma.auditLog.create({
    data: { userId: req.userId, action, resource, details, ipAddress: req.ip }
  });
}

const authSchema = z.object({
  name: z.string().min(1).max(100).optional(),
  email: z.string().email(),
  password: z.string().min(8).max(128)
});

app.post("/api/auth/register", async (req, res, next) => {
  try {
    const input = authSchema.extend({ name: z.string().min(1).max(100) }).parse(req.body);
    if (await prisma.user.findUnique({ where: { email: input.email.toLowerCase() } })) {
      return res.status(409).json({ error: "An account with this email already exists" });
    }
    const user = await prisma.user.create({
      data: {
        email: input.email.toLowerCase(),
        name: input.name,
        passwordHash: await bcrypt.hash(input.password, 12),
        profile: { create: {} },
        productivityProfile: { create: {} }
      }
    });
    const refresh = jwt.sign({ sub: user.id }, refreshSecret, { expiresIn: "30d" });
    await prisma.authSession.create({
      data: {
        userId: user.id,
        tokenHash: crypto.createHash("sha256").update(refresh).digest("hex"),
        expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000)
      }
    });
    res.status(201).json({ accessToken: signAccess(user.id), refreshToken: refresh, user: { id: user.id, name: user.name, email: user.email } });
  } catch (error) { next(error); }
});

app.post("/api/auth/login", async (req, res, next) => {
  try {
    const input = authSchema.omit({ name: true }).parse(req.body);
    const user = await prisma.user.findUnique({ where: { email: input.email.toLowerCase() } });
    if (!user || !(await bcrypt.compare(input.password, user.passwordHash))) {
      return res.status(401).json({ error: "Invalid email or password" });
    }
    const refresh = jwt.sign({ sub: user.id }, refreshSecret, { expiresIn: "30d" });
    await prisma.authSession.create({
      data: { userId: user.id, tokenHash: crypto.createHash("sha256").update(refresh).digest("hex"), expiresAt: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000) }
    });
    res.json({ accessToken: signAccess(user.id), refreshToken: refresh, user: { id: user.id, name: user.name, email: user.email } });
  } catch (error) { next(error); }
});

app.post("/api/auth/refresh", async (req, res, next) => {
  try {
    const refresh = z.object({ refreshToken: z.string() }).parse(req.body).refreshToken;
    const payload = jwt.verify(refresh, refreshSecret) as JwtPayload;
    const hash = crypto.createHash("sha256").update(refresh).digest("hex");
    const session = await prisma.authSession.findFirst({ where: { tokenHash: hash, userId: payload.sub, revokedAt: null, expiresAt: { gt: new Date() } } });
    if (!session) return res.status(401).json({ error: "Refresh session is invalid or revoked" });
    res.json({ accessToken: signAccess(payload.sub!) });
  } catch { res.status(401).json({ error: "Refresh token is invalid" }); }
});

app.post("/api/auth/logout", requireAuth, async (req: AuthedRequest, res) => {
  await prisma.authSession.updateMany({ where: { userId: req.userId, revokedAt: null }, data: { revokedAt: new Date() } });
  res.status(204).send();
});

app.get("/api/me", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const user = await prisma.user.findUnique({ where: { id: req.userId }, include: { profile: true } });
    res.json({ id: user!.id, name: user!.name, email: user!.email, profile: user!.profile });
  } catch (error) { next(error); }
});

app.patch("/api/me", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({
      name: z.string().min(1).max(100).optional(),
      profile: z.object({
        ageRange: z.string().optional(), occupation: z.string().optional(), wakeTime: z.string().optional(),
        sleepTime: z.string().optional(), workHours: z.string().optional(), preferredHours: z.string().optional(),
        breakPreference: z.string().optional(), restDays: z.string().optional(), goals: z.string().optional(),
        planningStyle: z.string().optional(), timeZone: z.string().optional(), language: z.string().optional()
      }).partial().optional()
    }).parse(req.body);
    const user = await prisma.user.update({
      where: { id: req.userId },
      data: {
        name: input.name,
        profile: input.profile ? { update: input.profile } : undefined
      },
      include: { profile: true }
    });
    await audit(req, "UPDATE", "USER_PROFILE");
    res.json({ id: user.id, name: user.name, email: user.email, profile: user.profile });
  } catch (error) { next(error); }
});

const taskSchema = z.object({
  title: z.string().min(1).max(200),
  description: z.string().optional(),
  category: z.enum(["ACADEMIC","PROFESSIONAL","PERSONAL","HEALTH","FITNESS","FAMILY","LEISURE","OTHER"]).optional(),
  priority: z.enum(["LOW","MEDIUM","HIGH","URGENT"]).optional(),
  startDate: z.string().datetime().optional().nullable(),
  deadline: z.string().datetime().optional().nullable(),
  estimatedMinutes: z.number().int().positive().max(1440).optional(),
  actualMinutes: z.number().int().nonnegative().optional(),
  completed: z.boolean().optional(),
  recurrence: z.string().optional().nullable(),
  tags: z.array(z.string()).optional(),
  notes: z.string().optional()
});

app.get("/api/tasks", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const completed = req.query.completed;
    const search = typeof req.query.search === "string" ? req.query.search : undefined;
    const tasks = await prisma.task.findMany({
      where: {
        userId: req.userId,
        ...(completed !== undefined ? { completed: completed === "true" } : {}),
        ...(search ? { OR: [{ title: { contains: search } }, { description: { contains: search } }] } : {})
      },
      include: { subtasks: true },
      orderBy: [{ completed: "asc" }, { deadline: "asc" }, { createdAt: "desc" }]
    });
    res.json(tasks.map(t => ({ ...t, tags: JSON.parse(t.tags) })));
  } catch (error) { next(error); }
});

app.post("/api/tasks", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = taskSchema.parse(req.body);
    const task = await prisma.task.create({
      data: {
        userId: req.userId!,
        title: input.title,
        description: input.description,
        category: input.category,
        priority: input.priority,
        startDate: input.startDate ? new Date(input.startDate) : undefined,
        deadline: input.deadline ? new Date(input.deadline) : undefined,
        estimatedMinutes: input.estimatedMinutes,
        actualMinutes: input.actualMinutes,
        completed: input.completed,
        recurrence: input.recurrence,
        tags: JSON.stringify(input.tags || []),
        notes: input.notes,
        history: { create: { action: "CREATED" } }
      },
      include: { subtasks: true }
    });
    await audit(req, "CREATE", "TASK", task.id);
    res.status(201).json({ ...task, tags: JSON.parse(task.tags) });
  } catch (error) { next(error); }
});

app.patch("/api/tasks/:id", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = taskSchema.partial().parse(req.body);
    const existing = await prisma.task.findFirst({ where: { id: routeParam(req, "id"), userId: req.userId } });
    if (!existing) return res.status(404).json({ error: "Task not found" });
    const task = await prisma.task.update({
      where: { id: existing.id },
      data: {
        ...input,
        startDate: input.startDate === undefined ? undefined : input.startDate ? new Date(input.startDate) : null,
        deadline: input.deadline === undefined ? undefined : input.deadline ? new Date(input.deadline) : null,
        recurrence: input.recurrence,
        tags: input.tags ? JSON.stringify(input.tags) : undefined,
        completedAt: input.completed === true ? new Date() : input.completed === false ? null : undefined,
        history: { create: { action: input.completed === true ? "COMPLETED" : "UPDATED" } }
      },
      include: { subtasks: true }
    });
    await audit(req, "UPDATE", "TASK", task.id);
    res.json({ ...task, tags: JSON.parse(task.tags) });
  } catch (error) { next(error); }
});

app.delete("/api/tasks/:id", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const deleted = await prisma.task.deleteMany({ where: { id: routeParam(req, "id"), userId: req.userId } });
    if (!deleted.count) return res.status(404).json({ error: "Task not found" });
    await audit(req, "DELETE", "TASK", routeParam(req, "id"));
    res.status(204).send();
  } catch (error) { next(error); }
});

app.post("/api/tasks/:id/subtasks", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const task = await prisma.task.findFirst({ where: { id: routeParam(req, "id"), userId: req.userId } });
    if (!task) return res.status(404).json({ error: "Task not found" });
    const input = z.object({ title: z.string().min(1).max(200) }).parse(req.body);
    res.status(201).json(await prisma.subtask.create({ data: { taskId: task.id, title: input.title } }));
  } catch (error) { next(error); }
});

app.patch("/api/subtasks/:id", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const subtask = await prisma.subtask.findFirst({ where: { id: routeParam(req, "id"), task: { userId: req.userId } } });
    if (!subtask) return res.status(404).json({ error: "Subtask not found" });
    res.json(await prisma.subtask.update({ where: { id: subtask.id }, data: z.object({ completed: z.boolean(), title: z.string().min(1).optional() }).parse(req.body) }));
  } catch (error) { next(error); }
});

app.get("/api/commitments", requireAuth, async (req: AuthedRequest, res) =>
  res.json(await prisma.fixedCommitment.findMany({ where: { userId: req.userId }, orderBy: { startAt: "asc" } }))
);

app.post("/api/commitments", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ title: z.string().min(1), startAt: z.string().datetime(), endAt: z.string().datetime(), location: z.string().optional(), recurring: z.string().optional() }).parse(req.body);
    res.status(201).json(await prisma.fixedCommitment.create({ data: { userId: req.userId!, title: input.title, startAt: new Date(input.startAt), endAt: new Date(input.endAt), location: input.location, recurring: input.recurring } }));
  } catch (error) { next(error); }
});

export function scoreTask(task: { priority: string; deadline: Date | null; estimatedMinutes: number }) {
  const priority = { LOW: 1, MEDIUM: 2, HIGH: 3, URGENT: 4 }[task.priority as "LOW"|"MEDIUM"|"HIGH"|"URGENT"] || 2;
  const deadlineScore = task.deadline ? Math.max(0, 500 - Math.ceil((task.deadline.getTime() - Date.now()) / 86400000) * 20) : 0;
  return priority * 100 + deadlineScore - task.estimatedMinutes / 20;
}

app.get("/api/planner/:date", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const date = new Date(routeParam(req, "date"));
    if (Number.isNaN(date.getTime())) return res.status(400).json({ error: "Invalid date" });
    const dayStart = new Date(date); dayStart.setHours(0,0,0,0);
    const dayEnd = new Date(date); dayEnd.setHours(23,59,59,999);
    const tasks = await prisma.task.findMany({ where: { userId: req.userId, completed: false, OR: [{ deadline: null }, { deadline: { gte: dayStart } }] } });
    const commitments = await prisma.fixedCommitment.findMany({ where: { userId: req.userId, startAt: { gte: dayStart, lte: dayEnd } }, orderBy: { startAt: "asc" } });
    const sorted = [...tasks].sort((a,b) => scoreTask(b) - scoreTask(a));
    let cursor = new Date(dayStart); cursor.setHours(9,0,0,0);
    const occupied = commitments.map(c => [c.startAt.getTime(), c.endAt.getTime()]);
    const blocks: Array<{ taskId: string | null; title: string; startAt: Date; endAt: Date; type: string }> = commitments.map(c => ({ taskId: null, title: c.title, startAt: c.startAt, endAt: c.endAt, type: "COMMITMENT" }));
    for (const task of sorted) {
      let duration = Math.min(task.estimatedMinutes || 30, 120);
      while (cursor.getHours() < 18) {
        const end = new Date(cursor.getTime() + duration * 60000);
        const conflict = occupied.some(([start,finish]) => cursor.getTime() < finish && end.getTime() > start);
        if (!conflict) {
          blocks.push({ taskId: task.id, title: task.title, startAt: new Date(cursor), endAt: end, type: "TASK" });
          cursor = new Date(end.getTime() + 10 * 60000);
          break;
        }
        const next = occupied.find(([start,finish]) => cursor.getTime() < finish && end.getTime() > start);
        if (next) cursor = new Date(next[1]);
      }
    }
    blocks.sort((a,b) => a.startAt.getTime() - b.startAt.getTime());
    const plan = await prisma.schedulePlan.upsert({
      where: { userId_date: { userId: req.userId!, date: dayStart } },
      update: { blocks: { deleteMany: {}, create: blocks.map(b => ({ taskId: b.taskId, title: b.title, startAt: b.startAt, endAt: b.endAt, type: b.type })) } },
      create: { userId: req.userId!, date: dayStart, blocks: { create: blocks.map(b => ({ taskId: b.taskId, title: b.title, startAt: b.startAt, endAt: b.endAt, type: b.type })) } },
      include: { blocks: true }
    });
    res.json(plan);
  } catch (error) { next(error); }
});

app.post("/api/planner/:date/adapt", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ reason: z.string().min(1) }).parse(req.body);
    const date = new Date(routeParam(req, "date"));
    const plan = await prisma.schedulePlan.findUnique({ where: { userId_date: { userId: req.userId!, date } }, include: { blocks: true } });
    if (!plan) return res.status(404).json({ error: "Schedule not found" });
    const proposal = await prisma.scheduleChangeProposal.create({ data: { planId: plan.id, reason: input.reason, changes: JSON.stringify(plan.blocks.map(b => ({ id: b.id, startAt: b.startAt, endAt: b.endAt }))) } });
    res.status(201).json(proposal);
  } catch (error) { next(error); }
});

app.get("/api/goals", requireAuth, async (req: AuthedRequest, res) => res.json(await prisma.goal.findMany({ where: { userId: req.userId }, include: { milestones: true } })));
app.post("/api/goals", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ title: z.string().min(1), description: z.string().optional(), targetDate: z.string().datetime().optional(), progress: z.number().int().min(0).max(100).optional() }).parse(req.body);
    res.status(201).json(await prisma.goal.create({ data: { userId: req.userId!, title: input.title, description: input.description, targetDate: input.targetDate ? new Date(input.targetDate) : null, progress: input.progress } }));
  } catch (error) { next(error); }
});

app.get("/api/habits", requireAuth, async (req: AuthedRequest, res) => res.json(await prisma.habit.findMany({ where: { userId: req.userId }, include: { records: true } })));
app.post("/api/habits", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ title: z.string().min(1), frequency: z.string().optional(), targetCount: z.number().int().positive().optional() }).parse(req.body);
    res.status(201).json(await prisma.habit.create({ data: { userId: req.userId!, ...input } }));
  } catch (error) { next(error); }
});
app.post("/api/habits/:id/records", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const habit = await prisma.habit.findFirst({ where: { id: routeParam(req, "id"), userId: req.userId } });
    if (!habit) return res.status(404).json({ error: "Habit not found" });
    const input = z.object({ date: z.string().datetime().optional(), completed: z.boolean().optional() }).parse(req.body);
    const date = new Date(input.date || new Date().toISOString()); date.setHours(0,0,0,0);
    res.json(await prisma.habitRecord.upsert({ where: { habitId_date: { habitId: habit.id, date } }, update: { completed: input.completed ?? true }, create: { habitId: habit.id, date, completed: input.completed ?? true } }));
  } catch (error) { next(error); }
});

app.post("/api/mood", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ mood: z.number().int().min(1).max(5), energy: z.number().int().min(1).max(5), note: z.string().optional() }).parse(req.body);
    res.status(201).json(await prisma.moodEntry.create({ data: { userId: req.userId!, ...input } }));
  } catch (error) { next(error); }
});

app.post("/api/focus", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ minutes: z.number().int().positive().max(240).default(25), taskId: z.string().optional() }).parse(req.body);
    res.status(201).json(await prisma.focusSession.create({ data: { userId: req.userId!, startedAt: new Date(), minutes: input.minutes, taskId: input.taskId } }));
  } catch (error) { next(error); }
});

app.get("/api/exams", requireAuth, async (req: AuthedRequest, res) => res.json(await prisma.exam.findMany({ where: { userId: req.userId }, include: { subjects: { include: { topics: true } }, mockTests: true, revision: true } })));
app.post("/api/exams", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ name: z.string().min(1), examDate: z.string().datetime().optional(), syllabusSource: z.string().url().optional() }).parse(req.body);
    res.status(201).json(await prisma.exam.create({ data: { userId: req.userId!, name: input.name, examDate: input.examDate ? new Date(input.examDate) : null, syllabusSource: input.syllabusSource } }));
  } catch (error) { next(error); }
});

app.post("/api/ai/chat", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const input = z.object({ message: z.string().min(1).max(4000), conversationId: z.string().optional() }).parse(req.body);
    let conversation = input.conversationId
      ? await prisma.aIConversation.findFirst({ where: { id: input.conversationId, userId: req.userId } })
      : await prisma.aIConversation.create({ data: { userId: req.userId! } });
    if (!conversation) return res.status(404).json({ error: "Conversation not found" });
    await prisma.aIMessage.create({ data: { conversationId: conversation.id, role: "USER", content: input.message } });
    const lower = input.message.toLowerCase();
    let answer = "I can help plan your day, break down tasks, or review workload. Tell me what changed, and I will adjust the schedule.";
    if (lower.includes("schedule") || lower.includes("plan")) {
      answer = "Your next step is to open Daily Planner. The schedule engine prioritizes urgent and deadline-based tasks while avoiding fixed commitments.";
    } else if (lower.includes("break") || lower.includes("task")) {
      answer = "A good breakdown is: define the outcome, split it into 25-minute steps, add a deadline, and set the first small subtask.";
    } else if (lower.includes("overwhelmed") || lower.includes("stressed")) {
      answer = "Reduce the load: choose the top three priorities, move optional tasks, and schedule a real break.";
    }
    await prisma.aIMessage.create({ data: { conversationId: conversation.id, role: "ASSISTANT", content: answer } });
    res.json({ conversationId: conversation.id, reply: answer, fallback: !process.env.GEMINI_API_KEY });
  } catch (error) { next(error); }
});

app.get("/api/dashboard", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const now = new Date();
    const dayStart = new Date(now); dayStart.setHours(0,0,0,0);
    const dayEnd = new Date(now); dayEnd.setHours(23,59,59,999);
    const [tasks, schedule, goals, habits, focusMinutes, mood] = await Promise.all([
      prisma.task.findMany({ where: { userId: req.userId }, orderBy: [{ completed: "asc" }, { deadline: "asc" }] }),
      prisma.schedulePlan.findFirst({ where: { userId: req.userId, date: dayStart }, include: { blocks: true } }),
      prisma.goal.findMany({ where: { userId: req.userId } }),
      prisma.habit.findMany({ where: { userId: req.userId }, include: { records: true } }),
      prisma.focusSession.aggregate({ where: { userId: req.userId, startedAt: { gte: dayStart, lte: dayEnd }, completed: true }, _sum: { minutes: true } }),
      prisma.moodEntry.findFirst({ where: { userId: req.userId }, orderBy: { createdAt: "desc" } })
    ]);
    res.json({
      date: now,
      tasks,
      schedule: schedule?.blocks || [],
      importantTasks: tasks.filter(t => !t.completed).slice(0, 5),
      pendingTasks: tasks.filter(t => !t.completed).length,
      completedToday: tasks.filter(t => t.completedAt && t.completedAt >= dayStart && t.completedAt <= dayEnd).length,
      goals,
      habits,
      focusMinutes: focusMinutes._sum.minutes || 0,
      mood,
      recommendations: [{ title: "Daily review", message: "Review deadlines and mark completed work before planning tomorrow." }]
    });
  } catch (error) { next(error); }
});

app.get("/api/analytics", requireAuth, async (req: AuthedRequest, res, next) => {
  try {
    const start = new Date(); start.setDate(start.getDate() - 7); start.setHours(0,0,0,0);
    const [completed, focus] = await Promise.all([
      prisma.task.count({ where: { userId: req.userId, completed: true, completedAt: { gte: start } } }),
      prisma.focusSession.aggregate({ where: { userId: req.userId, startedAt: { gte: start }, completed: true }, _sum: { minutes: true } })
    ]);
    res.json({ period: "7d", completedTasks: completed, focusMinutes: focus._sum.minutes || 0 });
  } catch (error) { next(error); }
});

app.get("/api/docs", (_req, res) => res.json({ openapi: "3.0.0", info: { title: "Liflow API", version: "1.0.0" } }));
app.use("/api/docs/ui", swaggerUi.serve, swaggerUi.setup({ openapi: "3.0.0", info: { title: "Planner API", version: "1.0.0" } }));

app.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
  if (error instanceof z.ZodError) return res.status(400).json({ error: "Validation failed", details: error.flatten() });
  console.error(error);
  res.status(500).json({ error: "An unexpected error occurred" });
});

const port = Number(process.env.PORT || 4000);
if (process.env.NODE_ENV !== "test") {
  app.listen(port, () => console.log(`Planner API listening on http://localhost:${port}`));
}

export { app, prisma };

import { PrismaClient } from "@prisma/client";

const prisma = new PrismaClient();

async function main() {
  await prisma.rewardRule.upsert({ where: { action: "TASK_COMPLETED" }, update: { points: 10 }, create: { action: "TASK_COMPLETED", points: 10 } });
  await prisma.rewardRule.upsert({ where: { action: "HABIT_COMPLETED" }, update: { points: 5 }, create: { action: "HABIT_COMPLETED", points: 5 } });
  await prisma.achievement.upsert({
    where: { code: "FIRST_TASK" },
    update: {},
    create: { code: "FIRST_TASK", title: "First Step", description: "Complete your first task" }
  });
}

main().finally(() => prisma.$disconnect());

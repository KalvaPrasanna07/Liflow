export type TaskCategory = "ACADEMIC" | "PROFESSIONAL" | "PERSONAL" | "HEALTH" | "FITNESS" | "FAMILY" | "LEISURE" | "OTHER";
export type Priority = "LOW" | "MEDIUM" | "HIGH" | "URGENT";
export interface TaskInput {
    title: string;
    description?: string;
    category?: TaskCategory;
    priority?: Priority;
    startDate?: string;
    deadline?: string;
    estimatedMinutes?: number;
    notes?: string;
    tags?: string[];
}

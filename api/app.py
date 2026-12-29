import hashlib
import io
import json
import logging
import os
import re
import secrets
import urllib.error
import urllib.request
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
from time import perf_counter
from typing import Literal, Optional
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import bcrypt
import jwt
from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings
from monitoring import record_http_request, record_llm_result, render_metrics
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, and_, create_engine, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker


logger = logging.getLogger(__name__)

ROLE_LABELS = {
    "STUDENT": "Student",
    "WORKING_PROFESSIONAL": "Working Professional",
    "HOMEMAKER": "Homemaker",
    "OTHER": "Other",
}
ROLE_ALIASES = {"COLLEGE_STUDENT": "STUDENT"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def normalize_role(role: Optional[str]) -> Optional[str]:
    if not role:
        return None
    normalized = role.strip().upper().replace(" ", "_")
    normalized = ROLE_ALIASES.get(normalized, normalized)
    return normalized if normalized in ROLE_LABELS else None


def normalize_saved_role(role: Optional[str]) -> str:
    return normalize_role(role) or "OTHER"


class Settings(BaseSettings):
    database_url: str = "sqlite:///./planner.db"
    jwt_secret: str = "development-only-change-me"
    refresh_secret: str = "development-refresh-change-me"
    cors_origin: str = "http://localhost:5173"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = Field(default=12, gt=0, le=60)
    prometheus_metrics_token: str = ""

    model_config = {"env_file": ".env", "extra": "ignore", "env_prefix": ""}


settings = Settings()
if settings.database_url.startswith("file:"):
    settings.database_url = "sqlite:///./planner.db"
elif settings.database_url.startswith("postgres://"):
    settings.database_url = "postgresql+psycopg2://" + settings.database_url[len("postgres://"):]
elif settings.database_url.startswith("postgresql://"):
    settings.database_url = "postgresql+psycopg2://" + settings.database_url[len("postgresql://"):]
elif not settings.database_url.startswith(("sqlite:", "postgresql:", "mysql:", "mssql:", "oracle")):
    settings.database_url = "sqlite:///./planner.db"
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    email: Mapped[str] = mapped_column(String, unique=True, index=True)
    name: Mapped[str] = mapped_column(String)
    password_hash: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    profile: Mapped[Optional["UserProfile"]] = relationship(back_populates="user", uselist=False, cascade="all, delete")
    tasks: Mapped[list["Task"]] = relationship(back_populates="user", cascade="all, delete")


class UserProfile(Base):
    __tablename__ = "user_profiles"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    age_range: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    occupation: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    wake_time: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    sleep_time: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    work_hours: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    preferred_hours: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    break_preference: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    rest_days: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    goals: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    planning_style: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    user_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    qualification: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    course: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    college_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    academic_year: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    working_days: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    institution_start: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    institution_end: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    available_hours: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    preferred_time: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    daily_task_target: Mapped[int] = mapped_column(Integer, default=3)
    quiet_hours_start: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    quiet_hours_end: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    job_title: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    timer_preferences: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    additional_roles: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    custom_role_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    responsibilities: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    role_details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    daily_routines: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    interests: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    exam_preparation_enabled: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    reminders_enabled: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    notification_cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    time_zone: Mapped[str] = mapped_column(String, default="UTC")
    language: Mapped[str] = mapped_column(String, default="en")
    user: Mapped["User"] = relationship(back_populates="profile")


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String, default="OTHER")
    priority: Mapped[str] = mapped_column(String, default="MEDIUM")
    start_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    deadline: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    estimated_minutes: Mapped[int] = mapped_column(Integer, default=30)
    actual_minutes: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    recurrence: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    tags: Mapped[str] = mapped_column(Text, default="[]")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    cleared_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))
    user: Mapped["User"] = relationship(back_populates="tasks")
    subtasks: Mapped[list["Subtask"]] = relationship(back_populates="task", cascade="all, delete")
    history: Mapped[list["TaskHistory"]] = relationship(back_populates="task", cascade="all, delete")


class Subtask(Base):
    __tablename__ = "subtasks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    task: Mapped["Task"] = relationship(back_populates="subtasks")


class TaskHistory(Base):
    __tablename__ = "task_history"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    task: Mapped["Task"] = relationship(back_populates="history")


class FixedCommitment(Base):
    __tablename__ = "fixed_commitments"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    location: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    recurring: Mapped[Optional[str]] = mapped_column(String, nullable=True)


class SchedulePlan(Base):
    __tablename__ = "schedule_plans"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    date: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String, default="ACTIVE")
    blocks: Mapped[list["ScheduleBlock"]] = relationship(back_populates="plan", cascade="all, delete")


class ScheduleProposal(Base):
    __tablename__ = "schedule_proposals"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    date: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String, default="PROPOSED")
    proposed_blocks: Mapped[str] = mapped_column(Text)
    unscheduled_tasks: Mapped[str] = mapped_column(Text, default="[]")
    unscheduled_goals: Mapped[str] = mapped_column(Text, default="[]")
    unscheduled_study_sessions: Mapped[str] = mapped_column(Text, default="[]")
    explanation: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ScheduleBlock(Base):
    __tablename__ = "schedule_blocks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    plan_id: Mapped[str] = mapped_column(ForeignKey("schedule_plans.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(String)
    start_at: Mapped[datetime] = mapped_column(DateTime)
    end_at: Mapped[datetime] = mapped_column(DateTime)
    type: Mapped[str] = mapped_column(String, default="TASK")
    status: Mapped[str] = mapped_column(String, default="PLANNED")
    plan: Mapped["SchedulePlan"] = relationship(back_populates="blocks")


class ScheduleChangeProposal(Base):
    __tablename__ = "schedule_change_proposals"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("schedule_plans.id", ondelete="CASCADE"), index=True)
    reason: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="PENDING")
    base_blocks: Mapped[str] = mapped_column(Text)
    proposed_blocks: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class Goal(Base):
    __tablename__ = "goals"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    target_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    category: Mapped[str] = mapped_column(String, default="OTHER")
    milestone_based: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String, default="ACTIVE")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    completion_status: Mapped[str] = mapped_column(String, default="ACTIVE")
    milestones: Mapped[list["GoalMilestone"]] = relationship(back_populates="goal", cascade="all, delete")


class GoalMilestone(Base):
    __tablename__ = "goal_milestones"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    goal_id: Mapped[str] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    due_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    progress_value: Mapped[int] = mapped_column(Integer, default=0)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    goal: Mapped["Goal"] = relationship(back_populates="milestones")


class Habit(Base):
    __tablename__ = "habits"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    frequency: Mapped[str] = mapped_column(String, default="DAILY")
    target_count: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class HabitRecord(Base):
    __tablename__ = "habit_records"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    habit_id: Mapped[str] = mapped_column(ForeignKey("habits.id", ondelete="CASCADE"), index=True)
    date: Mapped[datetime] = mapped_column(DateTime)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)


class MoodEntry(Base):
    __tablename__ = "mood_entries"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    mood: Mapped[int] = mapped_column(Integer)
    energy: Mapped[int] = mapped_column(Integer)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class FocusSession(Base):
    __tablename__ = "focus_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    minutes: Mapped[int] = mapped_column(Integer)
    task_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String, default="RUNNING")
    actual_minutes: Mapped[int] = mapped_column(Integer, default=0)
    interrupted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    target_end_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    paused_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    paused_remaining_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Exam(Base):
    __tablename__ = "exams"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String)
    exam_date: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    syllabus_source: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stream: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    syllabus_retrieval_status: Mapped[str] = mapped_column(String, default="MANUAL")
    syllabus_retrieved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    syllabus_version: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    subjects: Mapped[list["ExamSubject"]] = relationship(back_populates="exam", cascade="all, delete")


class ExamSubject(Base):
    __tablename__ = "exam_subjects"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    exam_id: Mapped[str] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    exam: Mapped["Exam"] = relationship(back_populates="subjects")
    topics: Mapped[list["ExamTopic"]] = relationship(back_populates="subject", cascade="all, delete")


class ExamTopic(Base):
    __tablename__ = "exam_topics"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    subject_id: Mapped[str] = mapped_column(ForeignKey("exam_subjects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    unit: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    parent_topic_id: Mapped[Optional[str]] = mapped_column(ForeignKey("exam_topics.id", ondelete="SET NULL"), nullable=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String, default="NOT_STARTED")
    revision_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    subject: Mapped["ExamSubject"] = relationship(back_populates="topics")


class ExamStudySession(Base):
    __tablename__ = "exam_study_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    exam_id: Mapped[str] = mapped_column(ForeignKey("exams.id", ondelete="CASCADE"), index=True)
    topic_id: Mapped[str] = mapped_column(ForeignKey("exam_topics.id", ondelete="CASCADE"), index=True)
    scheduled_date: Mapped[datetime] = mapped_column(DateTime)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    session_type: Mapped[str] = mapped_column(String, default="STUDY")
    status: Mapped[str] = mapped_column(String, default="PLANNED")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class AIConversation(Base):
    __tablename__ = "ai_conversations"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String, default="Planner Assistant")


class AIMessage(Base):
    __tablename__ = "ai_messages"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("ai_conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class PointTransaction(Base):
    __tablename__ = "point_transactions"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String)
    points: Mapped[int] = mapped_column(Integer)
    reference_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class DailyStreak(Base):
    __tablename__ = "daily_streaks"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    date: Mapped[datetime] = mapped_column(DateTime)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    target: Mapped[int] = mapped_column(Integer, default=1)
    activity_count: Mapped[int] = mapped_column(Integer, default=0)


class Achievement(Base):
    __tablename__ = "achievements"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    code: Mapped[str] = mapped_column(String, unique=True)
    title: Mapped[str] = mapped_column(String)
    description: Mapped[str] = mapped_column(String)


class UserAchievement(Base):
    __tablename__ = "user_achievements"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    achievement_id: Mapped[str] = mapped_column(ForeignKey("achievements.id", ondelete="CASCADE"))
    earned_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String)
    message: Mapped[str] = mapped_column(Text)
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    category: Mapped[str] = mapped_column(String, default="REMINDER")
    reference_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    reference_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    link: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    icon: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    action: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    dedupe_key: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: secrets.token_hex(12))
    user_id: Mapped[Optional[str]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String)
    resource: Mapped[str] = mapped_column(String)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))


Base.metadata.create_all(engine)


def ensure_sqlite_columns():
    if not settings.database_url.startswith("sqlite"):
        return
    migrations = {
        "user_profiles": [
            ("user_type", "VARCHAR"), ("qualification", "VARCHAR"), ("course", "VARCHAR"),
            ("college_name", "VARCHAR"), ("academic_year", "VARCHAR"), ("working_days", "TEXT"),
            ("institution_start", "VARCHAR"), ("institution_end", "VARCHAR"),
            ("available_hours", "VARCHAR"), ("preferred_time", "VARCHAR"),
            ("daily_task_target", "INTEGER"),
            ("job_title", "VARCHAR"), ("company_name", "VARCHAR"), ("timer_preferences", "TEXT"),
            ("quiet_hours_start", "VARCHAR"), ("quiet_hours_end", "VARCHAR"),
            ("additional_roles", "TEXT"), ("custom_role_name", "VARCHAR"),
            ("responsibilities", "TEXT"), ("role_details", "TEXT"), ("daily_routines", "TEXT"),
            ("interests", "TEXT"), ("exam_preparation_enabled", "BOOLEAN"),
            ("reminders_enabled", "BOOLEAN"),
            ("notification_cleared_at", "DATETIME"),
        ],
        "tasks": [("cleared_at", "DATETIME")],
        "goals": [
            ("completion_status", "VARCHAR"), ("category", "VARCHAR"), ("milestone_based", "BOOLEAN"),
        ],
        "goal_milestones": [
            ("description", "TEXT"),
        ],
        "focus_sessions": [
            ("status", "VARCHAR"), ("actual_minutes", "INTEGER"), ("interrupted_at", "DATETIME"),
            ("target_end_at", "DATETIME"), ("paused_at", "DATETIME"), ("paused_remaining_seconds", "INTEGER"),
        ],
        "exams": [
            ("year", "INTEGER"), ("stream", "VARCHAR"), ("syllabus_retrieval_status", "VARCHAR"),
            ("syllabus_retrieved_at", "DATETIME"), ("syllabus_version", "VARCHAR"),
        ],
        "exam_subjects": [("order_index", "INTEGER")],
        "exam_topics": [
            ("parent_topic_id", "VARCHAR"),
            ("order_index", "INTEGER"),
        ],
        "notifications": [
            ("dedupe_key", "VARCHAR"),
            ("category", "VARCHAR"),
            ("reference_type", "VARCHAR"),
            ("reference_id", "VARCHAR"),
            ("link", "VARCHAR"),
            ("icon", "VARCHAR"),
            ("action", "VARCHAR"),
        ],
        "schedule_proposals": [
            ("unscheduled_tasks", "TEXT"),
            ("unscheduled_goals", "TEXT"),
            ("unscheduled_study_sessions", "TEXT"),
        ],
    }
    with engine.begin() as connection:
        for table, columns in migrations.items():
            existing = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})")}
            for column, column_type in columns:
                if column not in existing:
                    connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
        connection.exec_driver_sql("DROP INDEX IF EXISTS idx_notifications_dedupe_key")
        connection.exec_driver_sql(
            "UPDATE notifications SET category = 'REMINDER' WHERE category IS NULL"
        )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_user_dedupe_key "
            "ON notifications (user_id, dedupe_key)"
        )


ensure_sqlite_columns()


def migrate_legacy_roles():
    with SessionLocal() as db:
        profiles = db.scalars(select(UserProfile)).all()
        for profile in profiles:
            primary = normalize_saved_role(profile.user_type)
            additional = []
            try:
                raw_additional = json.loads(profile.additional_roles or "[]")
            except json.JSONDecodeError:
                raw_additional = []
            if isinstance(raw_additional, list):
                for role in raw_additional:
                    normalized = normalize_saved_role(role) if isinstance(role, str) else "OTHER"
                    if normalized != primary and normalized not in additional:
                        additional.append(normalized)
            profile.user_type = primary
            profile.additional_roles = json.dumps(additional)
            profile.custom_role_name = None

            try:
                role_details = json.loads(profile.role_details or "{}")
            except json.JSONDecodeError:
                role_details = {}
            if isinstance(role_details, dict):
                migrated_details = {}
                for role, details in role_details.items():
                    target = normalize_saved_role(role)
                    if isinstance(details, dict):
                        migrated_details.setdefault(target, {}).update(details)
                profile.role_details = json.dumps(migrated_details)

            try:
                routines = json.loads(profile.daily_routines or "[]")
            except json.JSONDecodeError:
                routines = []
            if isinstance(routines, list):
                for routine in routines:
                    if isinstance(routine, dict) and routine.get("role"):
                        routine["role"] = normalize_saved_role(routine["role"])
                profile.daily_routines = json.dumps(routines)
        db.commit()


migrate_legacy_roles()


def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


security = HTTPBearer(auto_error=False)
app = FastAPI(title="Liflow API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.cors_origin, "https://liflowai.vercel.app"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


@app.middleware("http")
async def prometheus_request_metrics(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)

    started_at = perf_counter()
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        endpoint = getattr(route, "path", "unmatched")
        record_http_request(
            request.method,
            endpoint,
            status_code,
            perf_counter() - started_at,
        )


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(request: Request):
    expected_token = settings.prometheus_metrics_token
    if not expected_token:
        raise HTTPException(status_code=503, detail="Metrics endpoint is not configured")

    scheme, separator, supplied_token = request.headers.get("authorization", "").partition(" ")
    if (
        not separator
        or scheme.lower() != "bearer"
        or not secrets.compare_digest(supplied_token, expected_token)
    ):
        raise HTTPException(
            status_code=401,
            detail="Metrics authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    body, content_type = render_metrics()
    return Response(content=body, media_type=content_type)


class ScheduleRoutineInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    startTime: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    endTime: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[str] = Field(min_length=1, max_length=7)
    category: str = Field(default="PERSONAL", min_length=1, max_length=60)
    role: Optional[str] = None

    @field_validator("days")
    @classmethod
    def validate_days(cls, value: list[str]) -> list[str]:
        if any(day not in WEEKDAYS for day in value):
            raise ValueError("Choose valid days of the week")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def validate_time_range(self):
        if self.endTime <= self.startTime:
            raise ValueError("Routine end time must be after its start time")
        return self


class AuthInput(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    ageRange: Optional[str] = None
    primaryRole: Optional[str] = None
    userType: Optional[str] = None
    additionalRoles: list[str] = Field(default_factory=list, max_length=8)
    responsibilities: Optional[str] = Field(default=None, max_length=4000)
    roleDetails: dict[str, dict[str, str]] = Field(default_factory=dict)
    dailyRoutines: Optional[list[ScheduleRoutineInput]] = None
    wakeTime: Optional[str] = None
    sleepTime: Optional[str] = None
    breakPreference: Optional[str] = None
    goals: Optional[str] = Field(default=None, max_length=4000)
    interests: list[str] = Field(default_factory=list, max_length=20)
    planningStyle: Optional[str] = None
    timeZone: Optional[str] = None
    quietHoursStart: Optional[str] = None
    quietHoursEnd: Optional[str] = None
    restDays: list[str] = Field(default_factory=list)
    examPreparationEnabled: Optional[bool] = None
    remindersEnabled: bool = True
    qualification: Optional[str] = None
    course: Optional[str] = None
    collegeName: Optional[str] = None
    academicYear: Optional[str] = None
    workingDays: Optional[list[str]] = None
    institutionStart: Optional[str] = None
    institutionEnd: Optional[str] = None
    availableHours: Optional[str] = None
    preferredTime: Optional[str] = None
    dailyTaskTarget: Optional[int] = Field(default=None, ge=1, le=20)
    jobTitle: Optional[str] = None
    companyName: Optional[str] = None


class RegistrationInput(AuthInput):
    name: str = Field(min_length=1, max_length=100)
    primaryRole: Optional[str] = None

    @model_validator(mode="after")
    def require_primary_role(self):
        if not self.primaryRole and not self.userType:
            raise ValueError("Choose a primary role")
        return self


class ProfileUpdate(BaseModel):
    ageRange: Optional[str] = None
    occupation: Optional[str] = None
    wakeTime: Optional[str] = None
    sleepTime: Optional[str] = None
    workHours: Optional[str] = None
    preferredHours: Optional[str] = None
    breakPreference: Optional[str] = None
    restDays: Optional[str] = None
    goals: Optional[str] = None
    interests: Optional[list[str]] = Field(default=None, max_length=20)
    planningStyle: Optional[str] = None
    timeZone: Optional[str] = None
    language: Optional[str] = None
    primaryRole: Optional[str] = None
    userType: Optional[str] = None
    additionalRoles: Optional[list[str]] = Field(default=None, max_length=8)
    responsibilities: Optional[str] = Field(default=None, max_length=4000)
    roleDetails: Optional[dict[str, dict[str, str]]] = None
    dailyRoutines: Optional[list[ScheduleRoutineInput]] = None
    qualification: Optional[str] = None
    course: Optional[str] = None
    collegeName: Optional[str] = None
    academicYear: Optional[str] = None
    workingDays: Optional[list[str]] = None
    institutionStart: Optional[str] = None
    institutionEnd: Optional[str] = None
    availableHours: Optional[str] = None
    preferredTime: Optional[str] = None
    dailyTaskTarget: Optional[int] = Field(default=None, ge=1, le=20)
    quietHoursStart: Optional[str] = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    quietHoursEnd: Optional[str] = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    jobTitle: Optional[str] = None
    companyName: Optional[str] = None
    timerPreferences: Optional[dict] = None
    examPreparationEnabled: Optional[bool] = None
    remindersEnabled: Optional[bool] = None


class MeUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    profile: Optional[ProfileUpdate] = None


class TaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    startDate: Optional[datetime] = None
    deadline: Optional[datetime] = None
    estimatedMinutes: Optional[int] = Field(default=None, gt=0, le=1440)
    actualMinutes: Optional[int] = Field(default=None, ge=0)
    completed: Optional[bool] = None
    recurrence: Optional[str] = None
    tags: Optional[list[str]] = None
    notes: Optional[str] = None


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    startDate: Optional[datetime] = None
    deadline: Optional[datetime] = None
    estimatedMinutes: Optional[int] = Field(default=None, gt=0, le=1440)
    actualMinutes: Optional[int] = Field(default=None, ge=0)
    completed: Optional[bool] = None
    recurrence: Optional[str] = None
    tags: Optional[list[str]] = None
    notes: Optional[str] = None


class SubtaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class SubtaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1)
    completed: Optional[bool] = None


class CommitmentInput(BaseModel):
    title: str = Field(min_length=1)
    startAt: datetime
    endAt: datetime
    location: Optional[str] = None
    recurring: Optional[str] = None


class CommitmentUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1)
    startAt: Optional[datetime] = None
    endAt: Optional[datetime] = None
    location: Optional[str] = None
    recurring: Optional[str] = None


class GoalInput(BaseModel):
    title: str = Field(min_length=1)
    description: Optional[str] = None
    targetDate: Optional[datetime] = None
    progress: Optional[int] = Field(default=None, ge=0, le=100)
    category: Optional[str] = None
    milestoneBased: Optional[bool] = None


class GoalUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1)
    description: Optional[str] = None
    targetDate: Optional[datetime] = None
    progress: Optional[int] = Field(default=None, ge=0, le=100)
    completionStatus: Optional[str] = None
    category: Optional[str] = None
    milestoneBased: Optional[bool] = None


class MilestoneInput(BaseModel):
    title: str = Field(min_length=1)
    description: Optional[str] = None
    progressValue: int = Field(default=0, ge=0, le=100)
    dueDate: Optional[datetime] = None


class MilestoneUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1)
    description: Optional[str] = None
    progressValue: Optional[int] = Field(default=None, ge=0, le=100)
    completed: Optional[bool] = None
    dueDate: Optional[datetime] = None


class HabitInput(BaseModel):
    title: str = Field(min_length=1)
    frequency: Optional[str] = "DAILY"
    targetCount: Optional[int] = Field(default=1, gt=0)


class HabitRecordInput(BaseModel):
    date: Optional[datetime] = None
    completed: Optional[bool] = True


class MoodInput(BaseModel):
    mood: int = Field(ge=1, le=5)
    energy: int = Field(ge=1, le=5)
    note: Optional[str] = None


class FocusInput(BaseModel):
    minutes: int = Field(default=25, gt=0, le=1439)
    taskId: Optional[str] = None
    sessionType: Optional[str] = "FOCUS"


class FocusStopInput(BaseModel):
    status: str = "COMPLETED"
    elapsedMinutes: Optional[int] = Field(default=None, ge=0)


class ExamInput(BaseModel):
    name: str = Field(min_length=1)
    examDate: Optional[datetime] = None
    syllabusSource: Optional[str] = None
    year: Optional[int] = None
    stream: Optional[str] = None


class StudyPlanInput(BaseModel):
    minutesPerDay: int = Field(ge=15, le=1440)
    sessionMinutes: int = Field(default=45, ge=15, le=180)


class StudySessionUpdate(BaseModel):
    completed: bool


class ExamSubjectInput(BaseModel):
    name: str = Field(min_length=1)
    orderIndex: Optional[int] = Field(default=None, ge=0)


class ExamSubjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1)
    orderIndex: Optional[int] = Field(default=None, ge=0)


class ExamTopicInput(BaseModel):
    title: str = Field(min_length=1)
    unit: Optional[str] = None
    status: Optional[str] = "NOT_STARTED"
    revisionRequested: Optional[bool] = False
    parentTopicId: Optional[str] = None
    orderIndex: Optional[int] = Field(default=None, ge=0)


class ChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversationId: Optional[str] = None


class DayPlannerRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class GeminiPlannerIntent(BaseModel):
    intent: Literal["CHAT", "CREATE_TASK", "COMPLETE_TASK", "POSTPONE_TASK", "LIST_TASKS", "PLAN_DAY", "PRODUCTIVITY_SUMMARY"]
    reply: str = Field(min_length=1, max_length=1200)
    taskTitle: str = Field(default="", max_length=200)
    dueDate: str = Field(default="", max_length=10)
    targetDate: str = Field(default="", max_length=10)
    busyUntil: str = Field(default="", max_length=5)
    studyMinutes: int = Field(default=0, ge=0, le=720)
    breakMinutes: int = Field(default=10, ge=5, le=60)
    manageable: bool = False


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def sign_access(user_id: str) -> str:
    payload = {"sub": user_id, "exp": datetime.now(timezone.utc) + timedelta(minutes=15)}
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def sign_refresh(user_id: str) -> str:
    payload = {
        "sub": user_id,
        "exp": datetime.now(timezone.utc) + timedelta(days=30),
        "jti": secrets.token_urlsafe(16),
    }
    return jwt.encode(payload, settings.refresh_secret, algorithm="HS256")


def current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(db_session),
) -> User:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret, algorithms=["HS256"])
        user = db.get(User, payload["sub"])
        if user is None:
            raise HTTPException(status_code=401, detail="User not found")
        return user
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")


def iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def validate_role_selection(primary_role: Optional[str], additional_roles: list[str]) -> tuple[str, list[str]]:
    primary = normalize_role(primary_role or "STUDENT")
    if primary is None:
        raise HTTPException(status_code=422, detail="Choose a valid primary role")
    normalized_additional = []
    for role in additional_roles:
        normalized = normalize_role(role)
        if normalized is None:
            raise HTTPException(status_code=422, detail="Choose valid additional roles")
        if normalized != primary and normalized not in normalized_additional:
            normalized_additional.append(normalized)
    if len(normalized_additional) > 8:
        raise HTTPException(status_code=422, detail="Choose no more than eight additional roles")
    return primary, normalized_additional


def validate_role_details(role_details: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    normalized_details: dict[str, dict[str, str]] = {}
    for role, details in role_details.items():
        normalized_role = normalize_role(role)
        if normalized_role is None:
            raise HTTPException(status_code=422, detail="Role details contain an unknown role")
        normalized_details[normalized_role] = {
            key: value.strip()[:1000]
            for key, value in details.items()
            if key and value.strip()
        }
    return normalized_details


def normalized_routines(routines: list[ScheduleRoutineInput]) -> list[dict]:
    if len(routines) > 40:
        raise HTTPException(status_code=422, detail="You can save up to 40 regular routines")
    result = []
    for routine in routines:
        item = routine.model_dump()
        if item["role"] is not None:
            normalized_role = normalize_role(item["role"])
            if normalized_role is None:
                raise HTTPException(status_code=422, detail="A routine has an unknown role")
            item["role"] = normalized_role
        item["title"] = item["title"].strip()
        if not item["title"]:
            raise HTTPException(status_code=422, detail="A routine needs a name")
        result.append(item)
    return result


def profile_roles(profile: Optional[UserProfile]) -> tuple[str, list[str]]:
    if profile is None:
        return "OTHER", []
    primary = normalize_saved_role(profile.user_type)
    try:
        raw_roles = json.loads(profile.additional_roles or "[]")
    except json.JSONDecodeError:
        raw_roles = []
    roles = []
    if isinstance(raw_roles, list):
        for role in raw_roles:
            normalized = normalize_saved_role(role) if isinstance(role, str) else "OTHER"
            if normalized != primary and normalized not in roles:
                roles.append(normalized)
    return primary, roles


def exam_preparation_is_enabled(profile: Optional[UserProfile]) -> bool:
    if profile is None:
        return False
    primary, additional = profile_roles(profile)
    return "STUDENT" in {primary, *additional}


def profile_json(profile: Optional[UserProfile], field_name: str, expected_type, default):
    value = getattr(profile, field_name, None) if profile else None
    try:
        parsed = json.loads(value) if value else default
    except json.JSONDecodeError:
        return default
    return parsed if isinstance(parsed, expected_type) else default


def schedule_block_dict(block: ScheduleBlock) -> dict:
    return {
        "id": block.id,
        "taskId": block.task_id if block.type == "TASK" else None,
        "studySessionId": block.task_id if block.type == "STUDY_SESSION" else None,
        "title": block.title,
        "startAt": iso(block.start_at),
        "endAt": iso(block.end_at),
        "type": block.type,
        "status": block.status,
    }


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def user_timezone(profile: Optional[UserProfile]):
    try:
        return ZoneInfo(profile.time_zone) if profile and profile.time_zone else timezone.utc
    except ZoneInfoNotFoundError:
        return timezone.utc


def streak_totals(streak_rows: list[DailyStreak], now: datetime, user_tz, rest_days: list[str]):
    rest_day_names = set(rest_days)
    completed_dates = {
        aware(row.date).astimezone(user_tz).date()
        for row in streak_rows
        if row.completed and aware(row.date).astimezone(user_tz).strftime("%A") not in rest_day_names
    }

    current = 0
    cursor = now.date()
    if cursor.strftime("%A") not in rest_day_names and cursor not in completed_dates:
        cursor -= timedelta(days=1)
    for _ in range(366):
        if cursor.strftime("%A") in rest_day_names:
            cursor -= timedelta(days=1)
        elif cursor in completed_dates:
            current += 1
            cursor -= timedelta(days=1)
        else:
            break

    longest = 0
    run = 0
    previous = None
    for date_value in sorted(completed_dates):
        if previous is None:
            run = 1
        else:
            next_workday = previous + timedelta(days=1)
            while next_workday < date_value and next_workday.strftime("%A") in rest_day_names:
                next_workday += timedelta(days=1)
            run = run + 1 if next_workday == date_value else 1
        longest = max(longest, run)
        previous = date_value
    return current, longest


def milestone_progress(milestones: list[GoalMilestone]) -> Optional[int]:
    milestone_ids = {milestone.id for milestone in milestones}
    if not milestone_ids:
        return None
    completed_ids = {milestone.id for milestone in milestones if milestone.completed}
    return round(len(completed_ids) * 100 / len(milestone_ids))


def task_dict(task: Task, db: Session) -> dict:
    subtasks = db.scalars(select(Subtask).where(Subtask.task_id == task.id)).all()
    return {
        "id": task.id,
        "title": task.title,
        "description": task.description,
        "category": task.category,
        "priority": task.priority,
        "startDate": iso(task.start_date),
        "deadline": iso(task.deadline),
        "estimatedMinutes": task.estimated_minutes,
        "actualMinutes": task.actual_minutes,
        "completed": task.completed,
        "completedAt": iso(task.completed_at),
        "recurrence": task.recurrence,
        "tags": json.loads(task.tags),
        "notes": task.notes,
        "createdAt": iso(task.created_at),
        "subtasks": [{"id": s.id, "title": s.title, "completed": s.completed} for s in subtasks],
    }


def audit(db: Session, user_id: Optional[str], action: str, resource: str, details: Optional[str] = None, request: Optional[Request] = None):
    db.add(AuditLog(
        user_id=user_id,
        action=action,
        resource=resource,
        details=details,
        ip_address=request.client.host if request and request.client else None,
    ))


def notification_allowed(db: Session, user_id: str) -> bool:
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if profile and profile.reminders_enabled is False:
        return False
    user_tz = user_timezone(profile)
    local_now = datetime.now(user_tz)
    quiet_start = profile_clock_minutes(profile.quiet_hours_start if profile else None, 22 * 60, "quietHoursStart")
    quiet_end = profile_clock_minutes(profile.quiet_hours_end if profile else None, 8 * 60, "quietHoursEnd")
    current_minutes = local_now.hour * 60 + local_now.minute
    if quiet_start < quiet_end:
        return not quiet_start <= current_minutes < quiet_end
    if quiet_start > quiet_end:
        return not (current_minutes >= quiet_start or current_minutes < quiet_end)
    return True


def create_notification(
    db: Session,
    user_id: str,
    title: str,
    message: str,
    category: str,
    dedupe_key: str,
    reference_type: Optional[str] = None,
    reference_id: Optional[str] = None,
    link: Optional[str] = None,
    icon: Optional[str] = None,
    action: Optional[str] = None,
    scheduled: bool = False,
) -> Optional[Notification]:
    if not notification_allowed(db, user_id):
        return None
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if scheduled and profile and profile.notification_cleared_at:
        return None
    existing = db.scalar(select(Notification).where(
        Notification.user_id == user_id,
        Notification.dedupe_key == dedupe_key,
    ))
    if existing:
        return existing
    item = Notification(
        user_id=user_id,
        title=title,
        message=message,
        category=category,
        reference_type=reference_type,
        reference_id=reference_id,
        link=link,
        icon=icon,
        action=action,
        dedupe_key=dedupe_key,
    )
    db.add(item)
    db.flush()
    return item


def notification_dict(item: Notification) -> dict:
    return {
        "id": item.id,
        "title": item.title,
        "message": item.message,
        "category": item.category,
        "referenceType": item.reference_type,
        "referenceId": item.reference_id,
        "link": item.link,
        "icon": item.icon,
        "action": item.action,
        "read": item.read,
        "createdAt": iso(item.created_at),
    }


@app.get("/api/docs")
def api_docs():
    return app.openapi()


@app.post("/api/auth/register", status_code=201)
def register(input: RegistrationInput, request: Request, db: Session = Depends(db_session)):
    email = input.email.strip().lower()
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=422, detail="A valid email address is required")
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    if not input.name:
        raise HTTPException(status_code=422, detail="Name is required")
    primary_role, additional_roles = validate_role_selection(
        input.primaryRole or input.userType,
        input.additionalRoles,
    )
    role_details = validate_role_details(input.roleDetails)
    daily_routines = normalized_routines(input.dailyRoutines or [])
    user = User(email=email, name=input.name.strip(), password_hash=hash_password(input.password))
    db.add(user)
    db.flush()
    db.add(UserProfile(
        user_id=user.id,
        age_range=input.ageRange,
        wake_time=input.wakeTime,
        sleep_time=input.sleepTime,
        break_preference=input.breakPreference,
        goals=input.goals.strip() if input.goals else None,
        interests=json.dumps(list(dict.fromkeys(value.strip() for value in input.interests if value.strip()))),
        planning_style=input.planningStyle,
        time_zone=input.timeZone or "UTC",
        quiet_hours_start=input.quietHoursStart,
        quiet_hours_end=input.quietHoursEnd,
        rest_days=json.dumps(input.restDays),
        exam_preparation_enabled=None,
        reminders_enabled=input.remindersEnabled,
        user_type=primary_role,
        additional_roles=json.dumps(additional_roles),
        responsibilities=input.responsibilities.strip() if input.responsibilities else None,
        role_details=json.dumps(role_details),
        daily_routines=json.dumps(daily_routines),
        qualification=input.qualification,
        course=input.course,
        college_name=input.collegeName,
        academic_year=input.academicYear,
        working_days=json.dumps(input.workingDays or []),
        institution_start=input.institutionStart,
        institution_end=input.institutionEnd,
        available_hours=input.availableHours,
        preferred_time=input.preferredTime,
        job_title=input.jobTitle,
        company_name=input.companyName,
    ))
    refresh = sign_refresh(user.id)
    db.add(AuthSession(
        user_id=user.id,
        token_hash=hashlib.sha256(refresh.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    audit(db, user.id, "CREATE", "USER", user.id, request)
    db.commit()
    return {
        "accessToken": sign_access(user.id),
        "refreshToken": refresh,
        "user": {"id": user.id, "name": user.name, "email": user.email},
    }


@app.post("/api/auth/login")
def login(input: AuthInput, db: Session = Depends(db_session)):
    email = input.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(input.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    refresh = sign_refresh(user.id)
    db.add(AuthSession(
        user_id=user.id,
        token_hash=hashlib.sha256(refresh.encode()).hexdigest(),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
    ))
    db.commit()
    return {
        "accessToken": sign_access(user.id),
        "refreshToken": refresh,
        "user": {"id": user.id, "name": user.name, "email": user.email},
    }


class RefreshInput(BaseModel):
    refreshToken: str


@app.post("/api/auth/refresh")
def refresh(input: RefreshInput, db: Session = Depends(db_session)):
    try:
        payload = jwt.decode(input.refreshToken, settings.refresh_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Refresh token is invalid")
    token_hash = hashlib.sha256(input.refreshToken.encode()).hexdigest()
    session = db.scalar(select(AuthSession).where(
        AuthSession.token_hash == token_hash,
        AuthSession.user_id == payload["sub"],
        AuthSession.revoked_at.is_(None),
    ))
    if session is None:
        raise HTTPException(status_code=401, detail="Refresh session is invalid or revoked")
    return {"accessToken": sign_access(payload["sub"])}


@app.post("/api/auth/logout", status_code=204)
def logout(user: User = Depends(current_user), db: Session = Depends(db_session)):
    for session in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all():
        session.revoked_at = datetime.now(timezone.utc)
    db.commit()
    return None


@app.get("/api/notifications")
def list_notifications(
    category: Optional[str] = None,
    unread: Optional[bool] = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(current_user),
    db: Session = Depends(db_session),
):
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    user_tz = user_timezone(profile)
    local_now = datetime.now(user_tz)

    if notification_allowed(db, user.id):
        for task in db.scalars(select(Task).where(
            Task.user_id == user.id,
            Task.cleared_at.is_(None),
            Task.completed.is_(False),
        )).all():
            if not task_is_role_relevant(task, profile):
                continue
            if task.deadline:
                due_local = aware(task.deadline).astimezone(user_tz)
                days_until_due = (due_local.date() - local_now.date()).days
                if days_until_due <= 1:
                    if days_until_due < 0:
                        title = "Task overdue"
                        message = f"“{task.title}” is overdue. Update it when you can."
                    elif days_until_due == 0:
                        title = "Task due today"
                        message = f"“{task.title}” is due today."
                    else:
                        title = "Task due tomorrow"
                        message = f"“{task.title}” is due tomorrow."
                    create_notification(
                        db, user.id, title, message, "TASK",
                        f"task:{task.id}:deadline:{due_local.date().isoformat()}",
                        "TASK", task.id, "/tasks", "📝", "Open task", True,
                    )
            if task.start_date:
                start_local = aware(task.start_date).astimezone(user_tz)
                if start_local.date() == local_now.date():
                    create_notification(
                        db, user.id, "Task scheduled for today",
                        f"“{task.title}” is scheduled for today.",
                        "TASK", f"task:{task.id}:scheduled:{start_local.date().isoformat()}",
                        "TASK", task.id, "/tasks", "📅", "Open task", True,
                    )

        if exam_preparation_is_enabled(profile):
            exams = db.scalars(select(Exam).where(
                Exam.user_id == user.id,
                Exam.exam_date.is_not(None),
            )).all()
            for exam in exams:
                if exam.exam_date is None:
                    continue
                exam_local_date = aware(exam.exam_date).astimezone(user_tz).date()
                days_until_exam = (exam_local_date - local_now.date()).days
                if days_until_exam in {0, 1, 7}:
                    label = "today" if days_until_exam == 0 else "tomorrow" if days_until_exam == 1 else "in 7 days"
                    create_notification(
                        db, user.id, "Exam coming up",
                        f"“{exam.name}” is {label}. Check your study plan.",
                        "REMINDER", f"exam:{exam.id}:date:{exam_local_date.isoformat()}:{days_until_exam}",
                        "EXAM", exam.id, "/exams", "📚", "Open exam", True,
                    )

        for milestone in db.scalars(select(GoalMilestone).join(Goal).where(
            Goal.user_id == user.id,
            Goal.status == "ACTIVE",
            GoalMilestone.completed.is_(False),
            GoalMilestone.due_date.is_not(None),
        )).all():
            if milestone.due_date is None:
                continue
            milestone_local_date = aware(milestone.due_date).astimezone(user_tz).date()
            days_until_milestone = (milestone_local_date - local_now.date()).days
            if days_until_milestone in {0, 1}:
                label = "today" if days_until_milestone == 0 else "tomorrow"
                create_notification(
                    db, user.id, "Goal step coming up",
                    f"“{milestone.title}” is due {label}.",
                    "GOAL", f"milestone:{milestone.id}:date:{milestone_local_date.isoformat()}",
                    "MILESTONE", milestone.id, "/goals", "🎯", "Open goal", True,
                )

        for goal in db.scalars(select(Goal).where(
            Goal.user_id == user.id,
            Goal.status == "ACTIVE",
            Goal.target_date.is_not(None),
        )).all():
            if goal.target_date is None:
                continue
            goal_local_date = aware(goal.target_date).astimezone(user_tz).date()
            days_until_goal = (goal_local_date - local_now.date()).days
            if days_until_goal in {0, 1, 7}:
                label = "today" if days_until_goal == 0 else "tomorrow" if days_until_goal == 1 else "in 7 days"
                create_notification(
                    db, user.id, "Goal deadline approaching",
                    f"“{goal.title}” is due {label}.",
                    "GOAL", f"goal:{goal.id}:date:{goal_local_date.isoformat()}:{days_until_goal}",
                    "GOAL", goal.id, "/goals", "🎯", "Open goal", True,
                )

        week_start = local_now.date() - timedelta(days=local_now.weekday())
        completed_count = db.scalar(select(func.count(Task.id)).where(
            Task.user_id == user.id,
            Task.completed.is_(True),
            Task.completed_at >= datetime.combine(week_start, datetime.min.time(), tzinfo=user_tz),
        )) or 0
        focus_minutes = sum((session.actual_minutes for session in db.scalars(select(FocusSession).where(
            FocusSession.user_id == user.id,
            FocusSession.started_at >= datetime.combine(week_start, datetime.min.time(), tzinfo=user_tz),
            FocusSession.status != "RUNNING",
        )).all()), 0)
        create_notification(
            db, user.id, "Weekly productivity summary",
            f"You completed {completed_count} tasks and focused for {focus_minutes} minutes this week.",
            "ACHIEVEMENT", f"weekly:{week_start.isoformat()}",
            "ANALYTICS", None, "/analytics", "📈", "Open analytics", True,
        )

    db.commit()
    statement = select(Notification).where(Notification.user_id == user.id)
    if profile and profile.reminders_enabled is False:
        statement = statement.where(Notification.id == "")
    elif not exam_preparation_is_enabled(profile):
        statement = statement.where(and_(
            or_(Notification.reference_type != "EXAM", Notification.reference_type.is_(None)),
            or_(Notification.dedupe_key.not_like("exam:%"), Notification.dedupe_key.is_(None)),
        ))
    if category:
        category_values = [value.strip().upper() for value in category.split(",") if value.strip()]
        if category_values:
            statement = statement.where(Notification.category.in_(category_values))
    if unread is True:
        statement = statement.where(Notification.read.is_(False))
    elif unread is False:
        statement = statement.where(Notification.read.is_(True))
    total_statement = select(func.count(Notification.id)).where(Notification.user_id == user.id)
    if profile and profile.reminders_enabled is False:
        total_statement = total_statement.where(Notification.id == "")
    elif not exam_preparation_is_enabled(profile):
        total_statement = total_statement.where(and_(
            or_(Notification.reference_type != "EXAM", Notification.reference_type.is_(None)),
            or_(Notification.dedupe_key.not_like("exam:%"), Notification.dedupe_key.is_(None)),
        ))
    if category:
        category_values = [value.strip().upper() for value in category.split(",") if value.strip()]
        if category_values:
            total_statement = total_statement.where(Notification.category.in_(category_values))
    if unread is True:
        total_statement = total_statement.where(Notification.read.is_(False))
    elif unread is False:
        total_statement = total_statement.where(Notification.read.is_(True))
    total = db.scalar(total_statement) or 0
    unread_statement = select(func.count(Notification.id)).where(
        Notification.user_id == user.id,
        Notification.read.is_(False),
    )
    if profile and profile.reminders_enabled is False:
        unread_statement = unread_statement.where(Notification.id == "")
    elif not exam_preparation_is_enabled(profile):
        unread_statement = unread_statement.where(and_(
            or_(Notification.reference_type != "EXAM", Notification.reference_type.is_(None)),
            or_(Notification.dedupe_key.not_like("exam:%"), Notification.dedupe_key.is_(None)),
        ))
    unread_count = db.scalar(unread_statement) or 0
    items = db.scalars(statement.order_by(Notification.created_at.desc()).offset(offset).limit(limit)).all()
    return {
        "items": [notification_dict(item) for item in items],
        "total": total,
        "unreadCount": unread_count,
    }


@app.patch("/api/notifications/read-all")
def mark_notifications_read(user: User = Depends(current_user), db: Session = Depends(db_session)):
    count = 0
    for item in db.scalars(select(Notification).where(
        Notification.user_id == user.id,
        Notification.read.is_(False),
    )).all():
        item.read = True
        count += 1
    db.commit()
    return {"updated": count}


@app.patch("/api/notifications/{notification_id}")
def mark_notification_read(notification_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    item = db.scalar(select(Notification).where(Notification.id == notification_id, Notification.user_id == user.id))
    if item is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    item.read = True
    db.commit()
    db.refresh(item)
    return {"id": item.id, "read": True}


@app.delete("/api/notifications/{notification_id}", status_code=204)
def delete_notification(notification_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    item = db.scalar(select(Notification).where(
        Notification.id == notification_id,
        Notification.user_id == user.id,
    ))
    if item is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    db.delete(item)
    db.commit()


@app.delete("/api/notifications", status_code=200)
def clear_notifications(user: User = Depends(current_user), db: Session = Depends(db_session)):
    items = db.scalars(select(Notification).where(Notification.user_id == user.id)).all()
    count = len(items)
    for item in items:
        db.delete(item)
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile:
        profile.notification_cleared_at = datetime.now(timezone.utc)
    db.commit()
    return {"cleared": count}


@app.get("/api/me")
def me(user: User = Depends(current_user), db: Session = Depends(db_session)):
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    primary_role, additional_roles = profile_roles(profile)
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "profile": {
            "ageRange": profile.age_range if profile else None,
            "occupation": profile.occupation if profile else None,
            "wakeTime": profile.wake_time if profile else None,
            "sleepTime": profile.sleep_time if profile else None,
            "workHours": profile.work_hours if profile else None,
            "preferredHours": profile.preferred_hours if profile else None,
            "breakPreference": profile.break_preference if profile else None,
            "restDays": profile.rest_days if profile else None,
            "goals": profile.goals if profile else None,
            "planningStyle": profile.planning_style if profile else None,
            "timeZone": profile.time_zone if profile else "UTC",
            "language": profile.language if profile else "en",
            "userType": "COLLEGE_STUDENT" if primary_role == "STUDENT" else (profile.user_type if profile else None),
            "primaryRole": primary_role,
            "additionalRoles": additional_roles,
            "responsibilities": profile.responsibilities if profile else None,
            "roleDetails": profile_json(profile, "role_details", dict, {}),
            "dailyRoutines": profile_json(profile, "daily_routines", list, []),
            "qualification": profile.qualification if profile else None,
            "course": profile.course if profile else None,
            "collegeName": profile.college_name if profile else None,
            "academicYear": profile.academic_year if profile else None,
            "workingDays": profile_json(profile, "working_days", list, []),
            "institutionStart": profile.institution_start if profile else None,
            "institutionEnd": profile.institution_end if profile else None,
            "availableHours": profile.available_hours if profile else None,
            "preferredTime": profile.preferred_time if profile else None,
            "dailyTaskTarget": profile.daily_task_target or 3 if profile else 3,
            "quietHoursStart": profile.quiet_hours_start if profile else None,
            "quietHoursEnd": profile.quiet_hours_end if profile else None,
            "interests": profile_json(profile, "interests", list, []),
            "examPreparationEnabled": None,
            "examPreparationVisible": exam_preparation_is_enabled(profile),
            "remindersEnabled": profile.reminders_enabled is not False if profile else True,
            "jobTitle": profile.job_title if profile else None,
            "companyName": profile.company_name if profile else None,
            "timerPreferences": json.loads(profile.timer_preferences) if profile and profile.timer_preferences else None,
        } if profile else None,
    }


@app.patch("/api/me")
def update_me(input: MeUpdate, request: Request, user: User = Depends(current_user), db: Session = Depends(db_session)):
    if input.name is not None:
        user.name = input.name
    if input.profile is not None:
        profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
        if profile is None:
            profile = UserProfile(user_id=user.id)
            db.add(profile)
        field_map = {
            "ageRange": "age_range", "occupation": "occupation", "wakeTime": "wake_time",
            "sleepTime": "sleep_time", "workHours": "work_hours", "preferredHours": "preferred_hours",
            "breakPreference": "break_preference", "restDays": "rest_days", "goals": "goals",
            "planningStyle": "planning_style", "timeZone": "time_zone", "language": "language",
            "qualification": "qualification", "course": "course",
            "collegeName": "college_name", "academicYear": "academic_year",
            "institutionStart": "institution_start", "institutionEnd": "institution_end",
            "availableHours": "available_hours", "preferredTime": "preferred_time",
            "dailyTaskTarget": "daily_task_target",
            "quietHoursStart": "quiet_hours_start", "quietHoursEnd": "quiet_hours_end",
            "jobTitle": "job_title", "companyName": "company_name",
        }
        for source, target in field_map.items():
            value = getattr(input.profile, source)
            if value is not None:
                setattr(profile, target, value)
        if input.profile.workingDays is not None:
            profile.working_days = json.dumps(input.profile.workingDays)
        if input.profile.timerPreferences is not None:
            profile.timer_preferences = json.dumps(input.profile.timerPreferences)
        if input.profile.interests is not None:
            profile.interests = json.dumps(list(dict.fromkeys(
                value.strip() for value in input.profile.interests if value.strip()
            )))
        if input.profile.remindersEnabled is not None:
            profile.reminders_enabled = input.profile.remindersEnabled
        if input.profile.primaryRole is not None or input.profile.userType is not None or input.profile.additionalRoles is not None:
            current_primary, current_additional = profile_roles(profile)
            primary_role, additional_roles = validate_role_selection(
                input.profile.primaryRole or input.profile.userType or current_primary,
                input.profile.additionalRoles if input.profile.additionalRoles is not None else current_additional,
            )
            profile.user_type = primary_role
            profile.additional_roles = json.dumps(additional_roles)
        if input.profile.roleDetails is not None:
            profile.role_details = json.dumps(validate_role_details(input.profile.roleDetails))
        if input.profile.dailyRoutines is not None:
            profile.daily_routines = json.dumps(normalized_routines(input.profile.dailyRoutines))
    audit(db, user.id, "UPDATE", "USER_PROFILE", user.id, request)
    db.commit()
    db.refresh(user)
    return me(user=user, db=db)


@app.get("/api/tasks")
def list_tasks(completed: Optional[bool] = None, search: Optional[str] = None, user: User = Depends(current_user), db: Session = Depends(db_session)):
    statement = select(Task).where(Task.user_id == user.id)
    statement = statement.where(Task.cleared_at.is_(None))
    if completed is not None:
        statement = statement.where(Task.completed == completed)
    if search:
        pattern = f"%{search}%"
        statement = statement.where(or_(Task.title.ilike(pattern), Task.description.ilike(pattern)))
    statement = statement.order_by(Task.completed.asc(), Task.deadline.asc(), Task.created_at.desc())
    return [task_dict(task, db) for task in db.scalars(statement).all()]


@app.post("/api/tasks", status_code=201)
def create_task(input: TaskInput, request: Request, user: User = Depends(current_user), db: Session = Depends(db_session)):
    task = Task(
        user_id=user.id,
        title=input.title,
        description=input.description,
        category=input.category or "OTHER",
        priority=input.priority or "MEDIUM",
        start_date=input.startDate,
        deadline=input.deadline,
        estimated_minutes=input.estimatedMinutes or 30,
        actual_minutes=input.actualMinutes or 0,
        completed=input.completed or False,
        recurrence=input.recurrence,
        tags=json.dumps(input.tags or []),
        notes=input.notes,
    )
    db.add(task)
    db.flush()
    db.add(TaskHistory(task_id=task.id, action="CREATED"))
    audit(db, user.id, "CREATE", "TASK", task.id, request)
    db.commit()
    db.refresh(task)
    return task_dict(task, db)


@app.patch("/api/tasks/{task_id}")
def update_task(task_id: str, input: TaskUpdate, request: Request, user: User = Depends(current_user), db: Session = Depends(db_session)):
    task = db.scalar(select(Task).where(Task.id == task_id, Task.user_id == user.id))
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    was_completed = task.completed
    previous_deadline = task.deadline
    changed = input.model_dump(exclude_unset=True)
    for key, value in changed.items():
        if key in {"startDate", "deadline"}:
            setattr(task, "start_date" if key == "startDate" else "deadline", value)
        elif key == "estimatedMinutes":
            task.estimated_minutes = value
        elif key == "actualMinutes":
            task.actual_minutes = value
        elif key == "tags":
            task.tags = json.dumps(value)
        else:
            setattr(task, key, value)
    if input.completed is True and not was_completed:
        task.completed_at = datetime.now(timezone.utc)
        existing_award = db.scalar(select(PointTransaction).where(
            PointTransaction.user_id == user.id,
            PointTransaction.reference_id == task.id,
        ))
        if existing_award is None:
            points = 20 if task.priority == "HIGH" or task.priority == "URGENT" else 10
            db.add(PointTransaction(
                user_id=user.id,
                action="TASK_COMPLETED",
                points=points,
                reference_id=task.id,
            ))
        profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
        user_tz = user_timezone(profile)
        local_today = datetime.now(user_tz).replace(hour=0, minute=0, second=0, microsecond=0)
        streak_day = local_today.astimezone(timezone.utc).replace(tzinfo=None)
        streak = db.scalar(select(DailyStreak).where(DailyStreak.user_id == user.id, DailyStreak.date == streak_day))
        streak_was_completed = bool(streak and streak.completed)
        if streak is None:
            streak = DailyStreak(user_id=user.id, date=streak_day, target=profile.daily_task_target or 3)
            db.add(streak)
        elif profile:
            streak.target = profile.daily_task_target or 3
        streak.activity_count = (streak.activity_count or 0) + 1
        streak.completed = streak.activity_count >= (streak.target or 3)
        if streak.completed and not streak_was_completed:
            create_notification(
                db, user.id, "Daily target achieved",
                f"🎉 You reached your daily target of {streak.target or 3} tasks.",
                "ACHIEVEMENT", f"daily-target:{streak_day.date().isoformat()}",
                "JOURNEY", None, "/journey", "🏆", "Open achievements",
            )
    elif input.completed is False:
        task.completed_at = None
    if "deadline" in input.model_fields_set and task.deadline and task.deadline != previous_deadline:
        create_notification(
            db, user.id, "Task deadline updated",
            f"“{task.title}” was rescheduled for {aware(task.deadline).astimezone(user_timezone(db.scalar(select(UserProfile).where(UserProfile.user_id == user.id)))).date().isoformat()}.",
            "TASK", f"task:{task.id}:rescheduled:{task.deadline.isoformat()}",
            "TASK", task.id, "/tasks", "📅", "Open task",
        )
    db.add(TaskHistory(task_id=task.id, action="COMPLETED" if input.completed is True else "UPDATED"))
    audit(db, user.id, "UPDATE", "TASK", task.id, request)
    db.commit()
    db.refresh(task)
    return task_dict(task, db)


@app.delete("/api/tasks/{task_id}", status_code=204)
def delete_task(task_id: str, request: Request, user: User = Depends(current_user), db: Session = Depends(db_session)):
    task = db.scalar(select(Task).where(Task.id == task_id, Task.user_id == user.id))
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    audit(db, user.id, "DELETE", "TASK", task.id, request)
    db.delete(task)
    db.commit()
    return None


@app.delete("/api/tasks", status_code=200)
def clear_tasks(request: Request, user: User = Depends(current_user), db: Session = Depends(db_session)):
    tasks = db.scalars(select(Task).where(Task.user_id == user.id, Task.cleared_at.is_(None))).all()
    cleared = len(tasks)
    now = datetime.now(timezone.utc)
    for task in tasks:
        task.cleared_at = now
        db.add(TaskHistory(task_id=task.id, action="CLEARED", details="Removed from active task list"))
    audit(db, user.id, "CLEAR", "TASKS", str(cleared), request)
    db.commit()
    return {"cleared": cleared}


@app.post("/api/tasks/{task_id}/subtasks", status_code=201)
def create_subtask(task_id: str, input: SubtaskInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    task = db.scalar(select(Task).where(Task.id == task_id, Task.user_id == user.id))
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    subtask = Subtask(task_id=task.id, title=input.title)
    db.add(subtask)
    db.commit()
    db.refresh(subtask)
    return {"id": subtask.id, "title": subtask.title, "completed": subtask.completed}


@app.patch("/api/subtasks/{subtask_id}")
def update_subtask(subtask_id: str, input: SubtaskUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    subtask = db.scalar(select(Subtask).join(Task).where(Subtask.id == subtask_id, Task.user_id == user.id))
    if subtask is None:
        raise HTTPException(status_code=404, detail="Subtask not found")
    if input.title is not None:
        subtask.title = input.title
    if input.completed is not None:
        subtask.completed = input.completed
    db.commit()
    db.refresh(subtask)
    return {"id": subtask.id, "title": subtask.title, "completed": subtask.completed}


@app.get("/api/commitments")
def list_commitments(user: User = Depends(current_user), db: Session = Depends(db_session)):
    commitments = db.scalars(select(FixedCommitment).where(FixedCommitment.user_id == user.id).order_by(FixedCommitment.start_at)).all()
    return [{
        "id": c.id, "title": c.title, "startAt": iso(c.start_at), "endAt": iso(c.end_at),
        "location": c.location, "recurring": c.recurring,
    } for c in commitments]


@app.post("/api/commitments", status_code=201)
def create_commitment(input: CommitmentInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    if input.endAt <= input.startAt:
        raise HTTPException(status_code=422, detail="Commitment end time must be after start time")
    commitment = FixedCommitment(
        user_id=user.id, title=input.title, start_at=input.startAt,
        end_at=input.endAt, location=input.location, recurring=input.recurring,
    )
    db.add(commitment)
    db.commit()
    db.refresh(commitment)
    return {"id": commitment.id, "title": commitment.title, "startAt": iso(commitment.start_at), "endAt": iso(commitment.end_at)}


@app.patch("/api/commitments/{commitment_id}")
def update_commitment(commitment_id: str, input: CommitmentUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    commitment = db.scalar(select(FixedCommitment).where(
        FixedCommitment.id == commitment_id,
        FixedCommitment.user_id == user.id,
    ))
    if commitment is None:
        raise HTTPException(status_code=404, detail="Commitment not found")
    if input.title is not None:
        commitment.title = input.title
    if input.startAt is not None:
        commitment.start_at = input.startAt
    if input.endAt is not None:
        commitment.end_at = input.endAt
    if input.location is not None:
        commitment.location = input.location
    if input.recurring is not None:
        commitment.recurring = input.recurring
    if commitment.end_at <= commitment.start_at:
        raise HTTPException(status_code=422, detail="Commitment end time must be after start time")
    db.commit()
    db.refresh(commitment)
    return {"id": commitment.id, "title": commitment.title, "startAt": iso(commitment.start_at), "endAt": iso(commitment.end_at)}


@app.delete("/api/commitments/{commitment_id}", status_code=204)
def delete_commitment(commitment_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    commitment = db.scalar(select(FixedCommitment).where(
        FixedCommitment.id == commitment_id,
        FixedCommitment.user_id == user.id,
    ))
    if commitment is None:
        raise HTTPException(status_code=404, detail="Commitment not found")
    db.delete(commitment)
    db.commit()


ROLE_TASK_CATEGORIES = {
    "STUDENT": {"ACADEMIC", "EDUCATION", "STUDY"},
    "WORKING_PROFESSIONAL": {"PROFESSIONAL", "WORK"},
    "HOMEMAKER": {"HOUSEHOLD", "FAMILY"},
    "OTHER": {"PERSONAL", "HEALTH", "FITNESS", "LEISURE", "HOBBIES", "BUSINESS", "FINANCE"},
}


def task_is_role_relevant(task: Task, profile: Optional[UserProfile]) -> bool:
    category = (task.category or "OTHER").strip().upper()
    if profile is None:
        return True
    primary_role, additional_roles = profile_roles(profile)
    relevant = set()
    for role in [primary_role, *additional_roles]:
        relevant.update(ROLE_TASK_CATEGORIES.get(role, set()))
    return category in relevant or category == "OTHER" or not relevant


def score_task(task: Task, profile: Optional[UserProfile] = None, postponement_count: int = 0) -> float:
    priority = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "URGENT": 4}.get(task.priority, 2)
    deadline_score = 0
    if task.deadline:
        deadline = task.deadline
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        days = max(0, (deadline - datetime.now(timezone.utc)).total_seconds() / 86400)
        deadline_score = max(0, 500 - int(days) * 20)
    category = (task.category or "OTHER").strip().upper()
    preferred_categories = set()
    if profile:
        primary_role, additional_roles = profile_roles(profile)
        for role in [primary_role, *additional_roles]:
            preferred_categories.update(ROLE_TASK_CATEGORIES.get(role, set()))
    role_relevance = 35 if category in preferred_categories else 0
    return priority * 100 + deadline_score + role_relevance + min(postponement_count, 5) * 15 - task.estimated_minutes / 20


def profile_clock_minutes(value: Optional[str], fallback: int, field_name: str) -> int:
    if not value:
        return fallback
    try:
        hour_text, minute_text = value.split(":", maxsplit=1)
        hour, minute = int(hour_text), int(minute_text)
        if 0 <= hour < 24 and 0 <= minute < 60:
            return hour * 60 + minute
    except ValueError:
        pass
    logger.warning("Ignoring invalid profile %s value", field_name)
    return fallback


@app.get("/api/planner/{date}")
def get_planner(
    date: str,
    refresh: bool = False,
    task_ids: Optional[str] = None,
    busy_until: Optional[str] = None,
    break_minutes: int = 10,
    manageable: bool = False,
    persist: bool = True,
    user: User = Depends(current_user),
    db: Session = Depends(db_session),
):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    break_minutes = max(5, min(break_minutes, 60))
    day_start = selected.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = selected.replace(hour=23, minute=59, second=59, microsecond=999999)
    task_statement = select(Task).where(
        Task.user_id == user.id,
        Task.cleared_at.is_(None),
        Task.completed.is_(False),
    )
    if task_ids:
        try:
            selected_task_ids = json.loads(task_ids)
            if isinstance(selected_task_ids, list):
                task_statement = task_statement.where(Task.id.in_(selected_task_ids))
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Invalid task selection")
    tasks = db.scalars(task_statement).all()
    study_sessions = db.execute(select(ExamStudySession, ExamTopic.title).join(
        ExamTopic, ExamTopic.id == ExamStudySession.topic_id,
    ).where(
        ExamStudySession.user_id == user.id,
        ExamStudySession.scheduled_date >= day_start,
        ExamStudySession.scheduled_date <= day_end,
        ExamStudySession.status.in_(("PLANNED", "COMPLETED")),
    ).order_by(ExamStudySession.scheduled_date, ExamStudySession.created_at)).all()
    commitments = db.scalars(select(FixedCommitment).where(
        FixedCommitment.user_id == user.id,
        FixedCommitment.start_at >= day_start,
        FixedCommitment.start_at <= day_end,
    ).order_by(FixedCommitment.start_at)).all()
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if not exam_preparation_is_enabled(profile):
        study_sessions = []
    primary_role, additional_roles = profile_roles(profile)
    if profile and profile.institution_start and profile.institution_end:
        working_days = json.loads(profile.working_days) if profile.working_days else []
        if not working_days or selected.strftime("%A") in working_days:
            start_hour, start_minute = map(int, profile.institution_start.split(":"))
            end_hour, end_minute = map(int, profile.institution_end.split(":"))
            institution_title = {
                "STUDENT": "College hours",
                "WORKING_PROFESSIONAL": "Work hours",
                "HOMEMAKER": "Household routine",
                "OTHER": "Regular commitment",
            }.get(primary_role, "Regular commitment")
            synthetic = FixedCommitment(
                user_id=user.id,
                title=institution_title,
                start_at=day_start.replace(hour=start_hour, minute=start_minute),
                end_at=day_start.replace(hour=end_hour, minute=end_minute),
            )
            commitments = [*commitments, synthetic]
    routine_slots = {
        (aware(item.start_at), aware(item.end_at), item.title.casefold())
        for item in commitments
    }
    active_roles = {primary_role, *additional_roles}
    for routine in profile_json(profile, "daily_routines", list, []):
        if not isinstance(routine, dict):
            continue
        routine_days = routine.get("days")
        if not isinstance(routine_days, list) or selected.strftime("%A") not in routine_days:
            continue
        routine_role_value = routine.get("role")
        if routine_role_value:
            if not isinstance(routine_role_value, str):
                continue
            routine_role = normalize_role(routine_role_value)
            if routine_role is None or routine_role not in active_roles:
                continue
        start_value, end_value, title = routine.get("startTime"), routine.get("endTime"), routine.get("title")
        if not isinstance(start_value, str) or not isinstance(end_value, str) or not isinstance(title, str):
            continue
        start_minutes = profile_clock_minutes(start_value, -1, "routineStartTime")
        end_minutes = profile_clock_minutes(end_value, -1, "routineEndTime")
        if start_minutes < 0 or end_minutes <= start_minutes:
            logger.warning("Ignoring invalid saved routine time")
            continue
        start_at = day_start + timedelta(minutes=start_minutes)
        end_at = day_start + timedelta(minutes=end_minutes)
        slot = (start_at, end_at, title.casefold())
        if slot in routine_slots:
            continue
        routine_slots.add(slot)
        commitments.append(FixedCommitment(
            user_id=user.id,
            title=title,
            start_at=start_at,
            end_at=end_at,
        ))

    existing_plan = db.scalar(select(SchedulePlan).where(
        SchedulePlan.user_id == user.id,
        SchedulePlan.date == day_start,
    ))
    pending_proposal = None
    if existing_plan:
        pending_proposal = db.scalar(select(ScheduleChangeProposal).where(
            ScheduleChangeProposal.user_id == user.id,
            ScheduleChangeProposal.plan_id == existing_plan.id,
            ScheduleChangeProposal.status == "PENDING",
        ).order_by(ScheduleChangeProposal.created_at.desc()))
    if persist and existing_plan and not refresh and (
        existing_plan.status in {"ADAPTED", "CONFIRMED"} or pending_proposal
    ):
        stored_blocks = db.scalars(select(ScheduleBlock).where(
            ScheduleBlock.plan_id == existing_plan.id,
        ).order_by(ScheduleBlock.start_at)).all()
        active_task_ids = {task.id for task in tasks}
        stored_blocks = [
            block for block in stored_blocks
            if block.type != "TASK" or block.task_id in active_task_ids
        ]
        if not exam_preparation_is_enabled(profile):
            stored_blocks = [block for block in stored_blocks if block.type != "STUDY_SESSION"]
        stored_task_ids = {block.task_id for block in stored_blocks if block.type == "TASK"}
        stored_study_session_ids = {
            block.task_id for block in stored_blocks if block.type == "STUDY_SESSION"
        }
        unscheduled_tasks = [{
            "taskId": task.id,
            "title": task.title,
            "reason": "This task is not on the saved plan. Plan the day again to add it.",
        } for task in tasks if task.id not in stored_task_ids]
        unscheduled_study_sessions = [{
            "studySessionId": session.id,
            "title": f"Study · {topic_title}",
            "reason": "This session is not on the saved plan. Plan the day again to add it.",
        } for session, topic_title in study_sessions if session.id not in stored_study_session_ids]
        return {
            "id": existing_plan.id,
            "date": iso(existing_plan.date),
            "status": existing_plan.status,
            "blocks": [schedule_block_dict(block) for block in stored_blocks],
            "unscheduledTasks": unscheduled_tasks,
            "unscheduledStudySessions": unscheduled_study_sessions,
            "unscheduledGoals": [],
            "pendingProposal": {
                "id": pending_proposal.id,
                "reason": pending_proposal.reason,
                "status": pending_proposal.status,
                "blocks": json.loads(pending_proposal.proposed_blocks),
            } if pending_proposal else None,
        }


    wake_minutes = profile_clock_minutes(profile.wake_time if profile else None, 9 * 60, "wakeTime")
    sleep_minutes = profile_clock_minutes(profile.sleep_time if profile else None, 18 * 60, "sleepTime")
    if sleep_minutes <= wake_minutes:
        sleep_minutes += 24 * 60
    preferred_time = (profile.preferred_time or "Morning").strip().lower() if profile else "morning"
    preferred_starts = {
        "morning": 9 * 60,
        "afternoon": 13 * 60,
        "evening": 17 * 60,
        "night": 20 * 60,
    }
    preferred_start = max(wake_minutes, preferred_starts.get(preferred_time, wake_minutes))
    if busy_until:
        busy_until_minutes = profile_clock_minutes(busy_until, -1, "busyUntil")
        if busy_until_minutes >= 0:
            preferred_start = max(preferred_start, busy_until_minutes)
    if preferred_start >= sleep_minutes:
        preferred_start = wake_minutes
    work_windows = [(preferred_start, sleep_minutes)]
    if preferred_start > wake_minutes:
        work_windows.append((wake_minutes, preferred_start))

    available_task_minutes = None
    if profile and profile.available_hours not in (None, ""):
        try:
            hours = float(profile.available_hours)
            if not 0 <= hours <= 24:
                raise ValueError("outside supported range")
            available_task_minutes = int(hours * 60)
        except ValueError:
            logger.warning("Ignoring invalid profile availableHours value")
    if manageable and available_task_minutes is not None:
        available_task_minutes = min(available_task_minutes, 180)
    elif manageable and available_task_minutes is None:
        available_task_minutes = 180

    blocks: list[dict] = [{
        "taskId": None,
        "title": c.title,
        "startAt": aware(c.start_at),
        "endAt": aware(c.end_at),
        "type": "COMMITMENT",
    } for c in commitments]
    occupied = [(aware(c.start_at), aware(c.end_at)) for c in commitments]
    study_blocks = []
    unscheduled_study_sessions = []
    scheduled_study_minutes = 0
    for session, topic_title in study_sessions:
        duration = session.duration_minutes
        selected_slot = None
        for window_start, window_end in work_windows:
            cursor = day_start + timedelta(minutes=window_start)
            window_end_at = day_start + timedelta(minutes=window_end)
            while cursor + timedelta(minutes=duration) <= window_end_at:
                end = cursor + timedelta(minutes=duration)
                conflict = next((item for item in occupied if cursor < item[1] and end > item[0]), None)
                if conflict is None:
                    selected_slot = (cursor, end)
                    break
                cursor = max(cursor + timedelta(minutes=1), conflict[1])
            if selected_slot:
                break
        title = f"Study · {topic_title}"
        if selected_slot is None:
            unscheduled_study_sessions.append({
                "studySessionId": session.id,
                "title": title,
                "reason": "There is no open time long enough between your day’s commitments.",
            })
            continue
        start_at, end_at = selected_slot
        study_blocks.append({
            "taskId": None,
            "studySessionId": session.id,
            "title": title,
            "startAt": start_at,
            "endAt": end_at,
            "type": "STUDY_SESSION",
            "status": session.status,
        })
        occupied.append((start_at, end_at + timedelta(minutes=10)))
        scheduled_study_minutes += duration
    blocks.extend(study_blocks)
    goal_milestones = db.execute(select(
        GoalMilestone,
        Goal.title,
    ).join(Goal, Goal.id == GoalMilestone.goal_id).where(
        Goal.user_id == user.id,
        Goal.status == "ACTIVE",
        GoalMilestone.completed.is_(False),
        GoalMilestone.due_date >= day_start,
        GoalMilestone.due_date <= day_end,
    ).order_by(GoalMilestone.due_date)).all()
    goal_blocks = []
    unscheduled_goals = []
    for milestone, goal_title in goal_milestones:
        duration = 30
        selected_slot = None
        for window_start, window_end in work_windows:
            cursor = day_start + timedelta(minutes=window_start)
            window_end_at = day_start + timedelta(minutes=window_end)
            while cursor + timedelta(minutes=duration) <= window_end_at:
                end = cursor + timedelta(minutes=duration)
                conflict = next((item for item in occupied if cursor < item[1] and end > item[0]), None)
                if conflict is None:
                    selected_slot = (cursor, end)
                    break
                cursor = max(cursor + timedelta(minutes=1), conflict[1])
            if selected_slot:
                break
        if selected_slot is None:
            unscheduled_goals.append({
                "milestoneId": milestone.id,
                "title": milestone.title,
                "reason": "There is no open time for this goal step.",
            })
            continue
        start_at, end_at = selected_slot
        goal_blocks.append({
            "taskId": None,
            "title": f"Goal · {goal_title}: {milestone.title}",
            "startAt": start_at,
            "endAt": end_at,
            "type": "GOAL",
        })
        occupied.append((start_at, end_at))
    blocks.extend(goal_blocks)
    unscheduled_tasks = []
    scheduled_task_minutes = 0
    if available_task_minutes is not None:
        available_task_minutes = max(0, available_task_minutes - scheduled_study_minutes)
    postponement_counts = {
        task_id: count
        for task_id, count in db.execute(select(
            TaskHistory.task_id,
            func.count(TaskHistory.id),
        ).where(
            TaskHistory.task_id.in_([task.id for task in tasks]),
            TaskHistory.action == "POSTPONED",
        ).group_by(TaskHistory.task_id)).all()
    }
    for task in sorted(tasks, key=lambda item: score_task(
        item,
        profile,
        postponement_counts.get(item.id, 0),
    ), reverse=True):
        task_deadline = aware(task.deadline) if task.deadline else None
        if task_deadline and task_deadline < day_start:
            unscheduled_tasks.append({
                "taskId": task.id,
                "title": task.title,
                "reason": "Its due date has passed. Review or change the due date before planning it.",
            })
            continue
        remaining_minutes = task.estimated_minutes or 30
        session_number = 0
        while remaining_minutes > 0:
            duration = min(90, remaining_minutes)
            if available_task_minutes is not None and scheduled_task_minutes + duration > available_task_minutes:
                unscheduled_tasks.append({
                    "taskId": task.id,
                    "title": task.title,
                    "reason": "It does not fit within the free hours set in your profile.",
                })
                break
            selected_slot = None
            for window_start, window_end in work_windows:
                cursor = day_start + timedelta(minutes=window_start)
                window_end_at = day_start + timedelta(minutes=window_end)
                while cursor + timedelta(minutes=duration) <= window_end_at:
                    end = cursor + timedelta(minutes=duration)
                    conflict = next((item for item in occupied if cursor < item[1] and end > item[0]), None)
                    if conflict is None:
                        selected_slot = (cursor, end)
                        break
                    cursor = max(cursor + timedelta(minutes=1), conflict[1])
                if selected_slot:
                    break
            if selected_slot is None:
                unscheduled_tasks.append({
                    "taskId": task.id,
                    "title": task.title,
                    "reason": "There is no open time long enough between your day’s commitments.",
                })
                break
            start_at, end_at = selected_slot
            session_number += 1
            blocks.append({
                "taskId": task.id,
                "title": task.title if session_number == 1 else f"{task.title} · session {session_number}",
                "startAt": start_at,
                "endAt": end_at,
                "type": "TASK",
            })
            occupied.append((start_at, end_at))
            scheduled_task_minutes += duration
            remaining_minutes -= duration
            break_end = end_at + timedelta(minutes=break_minutes)
            blocks.append({
                "taskId": None,
                "title": "Break",
                "startAt": end_at,
                "endAt": break_end,
                "type": "BREAK",
            })
            occupied.append((end_at, break_end))
    blocks.sort(key=lambda block: block["startAt"])
    if not persist:
        return {
            "id": "proposal-preview",
            "date": iso(day_start),
            "status": "PROPOSED",
            "blocks": blocks,
            "unscheduledTasks": unscheduled_tasks,
            "unscheduledStudySessions": unscheduled_study_sessions,
            "unscheduledGoals": unscheduled_goals,
            "pendingProposal": None,
        }
    plan = existing_plan
    if plan:
        for pending in db.scalars(select(ScheduleChangeProposal).where(
            ScheduleChangeProposal.user_id == user.id,
            ScheduleChangeProposal.plan_id == plan.id,
            ScheduleChangeProposal.status == "PENDING",
        )).all():
            pending.status = "SUPERSEDED"
    if plan is None:
        plan = SchedulePlan(user_id=user.id, date=day_start)
        db.add(plan)
        db.flush()
    else:
        for old in db.scalars(select(ScheduleBlock).where(ScheduleBlock.plan_id == plan.id)).all():
            db.delete(old)
        db.flush()
    for block in blocks:
        db.add(ScheduleBlock(
            plan_id=plan.id,
            task_id=block.get("studySessionId") or block["taskId"],
            title=block["title"],
            start_at=block["startAt"],
            end_at=block["endAt"],
            type=block["type"],
            status=block.get("status", "PLANNED"),
        ))
    if persist:
        create_notification(
            db, user.id, "Daily plan generated",
            f"Your plan for {selected.date().isoformat()} is ready.",
            "PLANNER", f"plan:{plan.id}:generated:{selected.date().isoformat()}",
            "PLAN", plan.id, f"/planner?date={selected.date().isoformat()}", "📅", "Open planner",
        )
        for unscheduled in unscheduled_tasks:
            create_notification(
                db, user.id, "A task has no scheduled time",
                f"“{unscheduled['title']}” could not be placed in this plan. {unscheduled['reason']}",
                "PLANNER", f"plan:{plan.id}:unscheduled:{unscheduled['taskId']}",
                "TASK", unscheduled["taskId"], f"/planner?date={selected.date().isoformat()}", "⚠️", "Open planner",
            )
    plan.status = "ACTIVE"
    db.commit()
    db.refresh(plan)
    saved = db.scalars(select(ScheduleBlock).where(ScheduleBlock.plan_id == plan.id).order_by(ScheduleBlock.start_at)).all()
    pending_proposal = db.scalar(select(ScheduleChangeProposal).where(
        ScheduleChangeProposal.user_id == user.id,
        ScheduleChangeProposal.plan_id == plan.id,
        ScheduleChangeProposal.status == "PENDING",
    ).order_by(ScheduleChangeProposal.created_at.desc()))
    return {
        "id": plan.id,
        "date": iso(plan.date),
        "status": plan.status,
        "blocks": [schedule_block_dict(block) for block in saved],
        "unscheduledTasks": unscheduled_tasks,
        "unscheduledStudySessions": unscheduled_study_sessions,
        "unscheduledGoals": unscheduled_goals,
        "pendingProposal": {
            "id": pending_proposal.id,
            "reason": pending_proposal.reason,
            "status": pending_proposal.status,
            "blocks": json.loads(pending_proposal.proposed_blocks),
        } if pending_proposal else None,
    }


@app.get("/api/weekly/{start}")
def get_weekly(start: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    try:
        week_start = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid week start date")
    tasks = db.scalars(select(Task).where(
        Task.user_id == user.id,
        Task.cleared_at.is_(None),
        Task.completed.is_(False),
    ).order_by(Task.deadline.asc(), Task.priority.desc())).all()
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    user_tz = user_timezone(profile)
    day_task_ids: list[list[str]] = [[] for _ in range(7)]
    day_loads = [0] * 7
    for index, task in enumerate(tasks):
        target_index = index % 7
        if task.deadline:
            deadline_day = aware(task.deadline).astimezone(user_tz).date()
            offset = (deadline_day - week_start.date()).days
            if 0 <= offset < 7:
                target_index = offset
        else:
            target_index = min(range(7), key=lambda day: day_loads[day])
        day_task_ids[target_index].append(task.id)
        day_loads[target_index] += task.estimated_minutes or 30
    result = []
    for offset in range(7):
        day = week_start + timedelta(days=offset)
        existing = db.scalar(select(SchedulePlan).where(
            SchedulePlan.user_id == user.id,
            SchedulePlan.date == day.replace(hour=0, minute=0, second=0, microsecond=0),
        ))
        if existing and existing.status == "CONFIRMED":
            plan = get_planner(day.date().isoformat(), user=user, db=db)
        else:
            plan = get_planner(
                day.date().isoformat(),
                refresh=True,
                task_ids=json.dumps(day_task_ids[offset]),
                user=user,
                db=db,
            )
        result.append({"date": day.date().isoformat(), "plan": plan})
    return result


@app.get("/api/calendar")
def get_calendar(
    start: str,
    end: str,
    user: User = Depends(current_user),
    db: Session = Depends(db_session),
):
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        end_date = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid calendar date range")
    plans = db.scalars(select(SchedulePlan).where(
        SchedulePlan.user_id == user.id,
        SchedulePlan.date >= start_date,
        SchedulePlan.date <= end_date,
        SchedulePlan.status == "CONFIRMED",
    ).order_by(SchedulePlan.date)).all()
    result = []
    for plan in plans:
        blocks = db.scalars(select(ScheduleBlock).where(
            ScheduleBlock.plan_id == plan.id,
        ).order_by(ScheduleBlock.start_at)).all()
        result.append({
            "date": plan.date.date().isoformat(),
            "blocks": [schedule_block_dict(block) for block in blocks],
        })
    return result


def proposal_block_dict(block: dict, index: int) -> dict:
    return {
        "id": block.get("id") or f"preview-{index}",
        "taskId": block.get("taskId"),
        "studySessionId": block.get("studySessionId"),
        "title": block.get("title", ""),
        "startAt": iso(block["startAt"]) if isinstance(block["startAt"], datetime) else block["startAt"],
        "endAt": iso(block["endAt"]) if isinstance(block["endAt"], datetime) else block["endAt"],
        "type": block.get("type", "TASK"),
        "status": block.get("status", "PLANNED"),
    }


def proposal_dict(proposal: ScheduleProposal, blocks: list[dict]) -> dict:
    return {
        "id": proposal.id,
        "date": iso(proposal.date),
        "status": proposal.status,
        "explanation": proposal.explanation,
        "blocks": blocks,
        "unscheduledTasks": json.loads(proposal.unscheduled_tasks or "[]"),
        "unscheduledGoals": json.loads(proposal.unscheduled_goals or "[]"),
        "unscheduledStudySessions": json.loads(proposal.unscheduled_study_sessions or "[]"),
        "createdAt": iso(proposal.created_at),
        "confirmedAt": iso(proposal.confirmed_at),
    }


def validate_proposal_blocks(blocks: list[dict], user: User, db: Session) -> None:
    intervals = []
    task_ids = set()
    for block in blocks:
        block_type = block.get("type")
        if block_type not in {"TASK", "COMMITMENT", "STUDY_SESSION", "BREAK", "GOAL"}:
            raise HTTPException(status_code=422, detail="The proposal contains an unsupported activity")
        try:
            start_at = datetime.fromisoformat(block["startAt"]).replace(tzinfo=None)
            end_at = datetime.fromisoformat(block["endAt"]).replace(tzinfo=None)
        except (KeyError, ValueError):
            raise HTTPException(status_code=422, detail="A proposal activity has an invalid time")
        if end_at <= start_at:
            raise HTTPException(status_code=422, detail="A proposal activity ends before it starts")
        if block_type == "TASK":
            task_id = block.get("taskId")
            if not task_id:
                raise HTTPException(status_code=422, detail="A task activity is missing its task")
            if task_id in task_ids:
                continue
            task_ids.add(task_id)
            task = db.scalar(select(Task).where(
                Task.id == task_id,
                Task.user_id == user.id,
                Task.cleared_at.is_(None),
                Task.completed.is_(False),
            ))
            if task is None:
                raise HTTPException(status_code=422, detail="A proposal references an inactive task")
        if block_type in {"TASK", "STUDY_SESSION", "GOAL", "COMMITMENT"}:
            intervals.append((block_type, start_at, end_at))
    for index, (left_type, left_start, left_end) in enumerate(intervals):
        for right_type, right_start, right_end in intervals[index + 1:]:
            if left_type == right_type == "COMMITMENT":
                continue
            if left_start < right_end and left_end > right_start:
                raise HTTPException(status_code=409, detail="The proposal contains overlapping activities")


def generate_day_proposal(date: str, user: User, db: Session) -> ScheduleProposal:
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    preview = get_planner(date, refresh=True, persist=False, user=user, db=db)
    blocks = [proposal_block_dict(block, index) for index, block in enumerate(preview["blocks"])]
    validate_proposal_blocks(blocks, user, db)
    existing = db.scalar(select(ScheduleProposal).where(
        ScheduleProposal.user_id == user.id,
        ScheduleProposal.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
        ScheduleProposal.status == "PROPOSED",
    ).order_by(ScheduleProposal.created_at.desc()))
    if existing is None:
        existing = ScheduleProposal(
            user_id=user.id,
            date=selected.replace(hour=0, minute=0, second=0, microsecond=0),
            status="PROPOSED",
        )
        db.add(existing)
    existing.proposed_blocks = json.dumps(blocks)
    existing.explanation = (
        "I prioritized deadlines and important tasks, kept fixed commitments clear, "
        "and added reasonable breaks. Review the proposal before confirming it."
    )
    existing.unscheduled_tasks = json.dumps(preview["unscheduledTasks"])
    existing.unscheduled_goals = json.dumps(preview["unscheduledGoals"])
    existing.unscheduled_study_sessions = json.dumps(preview["unscheduledStudySessions"])
    existing.status = "PROPOSED"
    existing.confirmed_at = None
    db.commit()
    db.refresh(existing)
    return existing


@app.get("/api/day-planner/{date}")
def get_day_planner(date: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    proposal = db.scalar(select(ScheduleProposal).where(
        ScheduleProposal.user_id == user.id,
        ScheduleProposal.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
    ).order_by(ScheduleProposal.created_at.desc()))
    if proposal is None:
        proposal = generate_day_proposal(date, user, db)
    return proposal_dict(proposal, json.loads(proposal.proposed_blocks))


@app.post("/api/day-planner/{date}/proposal")
def regenerate_day_proposal(date: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    proposal = generate_day_proposal(date, user, db)
    return proposal_dict(proposal, json.loads(proposal.proposed_blocks))


@app.patch("/api/day-planner/{date}/blocks/{block_id}")
def edit_day_proposal_block(
    date: str,
    block_id: str,
    input: dict,
    user: User = Depends(current_user),
    db: Session = Depends(db_session),
):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    proposal = db.scalar(select(ScheduleProposal).where(
        ScheduleProposal.user_id == user.id,
        ScheduleProposal.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
        ScheduleProposal.status == "PROPOSED",
    ).order_by(ScheduleProposal.created_at.desc()))
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    blocks = json.loads(proposal.proposed_blocks)
    block = next((item for item in blocks if item["id"] == block_id), None)
    if block is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    if input.get("remove") is True:
        blocks = [item for item in blocks if item["id"] != block_id]
    else:
        if input.get("title") is not None:
            block["title"] = input["title"]
        if input.get("startAt") is not None:
            block["startAt"] = input["startAt"]
        if input.get("endAt") is not None:
            block["endAt"] = input["endAt"]
        if input.get("durationMinutes") is not None:
            start = datetime.fromisoformat(block["startAt"])
            block["endAt"] = (start + timedelta(minutes=input["durationMinutes"])).isoformat()
    validate_proposal_blocks(blocks, user, db)
    proposal.proposed_blocks = json.dumps(blocks)
    db.commit()
    db.refresh(proposal)
    return proposal_dict(proposal, blocks)


@app.post("/api/day-planner/{date}/confirm")
def confirm_day_proposal(date: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    proposal = db.scalar(select(ScheduleProposal).where(
        ScheduleProposal.user_id == user.id,
        ScheduleProposal.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
        ScheduleProposal.status == "PROPOSED",
    ).order_by(ScheduleProposal.created_at.desc()))
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    blocks = json.loads(proposal.proposed_blocks)
    validate_proposal_blocks(blocks, user, db)
    plan = db.scalar(select(SchedulePlan).where(
        SchedulePlan.user_id == user.id,
        SchedulePlan.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
    ))
    if plan is None:
        plan = SchedulePlan(
            user_id=user.id,
            date=selected.replace(hour=0, minute=0, second=0, microsecond=0),
        )
        db.add(plan)
        db.flush()
    else:
        for old in db.scalars(select(ScheduleBlock).where(ScheduleBlock.plan_id == plan.id)).all():
            db.delete(old)
        db.flush()
    for block in blocks:
        db.add(ScheduleBlock(
            id=block["id"] if block["id"].startswith("preview-") is False else None,
            plan_id=plan.id,
            task_id=block.get("studySessionId") if block["type"] == "STUDY_SESSION" else block.get("taskId"),
            title=block["title"],
            start_at=datetime.fromisoformat(block["startAt"]).replace(tzinfo=None),
            end_at=datetime.fromisoformat(block["endAt"]).replace(tzinfo=None),
            type=block["type"],
            status=block.get("status", "PLANNED"),
        ))
    plan.status = "CONFIRMED"
    proposal.status = "CONFIRMED"
    proposal.confirmed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(plan)
    return {"status": "CONFIRMED", "planId": plan.id, "proposalId": proposal.id}


@app.post("/api/day-planner/{date}/request")
def request_day_proposal_change(
    date: str,
    input: DayPlannerRequest,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(db_session),
):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    proposal = db.scalar(select(ScheduleProposal).where(
        ScheduleProposal.user_id == user.id,
        ScheduleProposal.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
        ScheduleProposal.status == "PROPOSED",
    ).order_by(ScheduleProposal.created_at.desc()))
    if proposal is None:
        proposal = generate_day_proposal(date, user, db)
    blocks = json.loads(proposal.proposed_blocks)
    lower = input.message.lower()
    explanation = "I updated the proposal based on your request."
    if "keep evening free" in lower or "evening free" in lower:
        blocks = [
            block for block in blocks
            if block["type"] == "COMMITMENT"
            or datetime.fromisoformat(block["startAt"]).hour < 17
        ]
        explanation = "I kept activities after 5 PM out of the proposal."
    elif "more breaks" in lower or "more break" in lower:
        enriched = []
        for block in blocks:
            enriched.append(block)
            if block["type"] == "TASK":
                start = datetime.fromisoformat(block["endAt"])
                enriched.append({
                    "id": f"break-{block['id']}",
                    "taskId": None,
                    "title": "Break",
                    "startAt": start.isoformat(),
                    "endAt": (start + timedelta(minutes=15)).isoformat(),
                    "type": "BREAK",
                    "status": "PLANNED",
                })
        blocks = enriched
        explanation = "I added extra 15-minute breaks after task sessions."
    elif "meeting" in lower:
        time_match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", lower)
        hour = int(time_match.group(1)) if time_match else 15
        minute = int(time_match.group(2) or "0") if time_match else 0
        meridiem = time_match.group(3) if time_match else "pm"
        if meridiem == "pm" and hour < 12:
            hour += 12
        start = selected.replace(hour=hour, minute=minute)
        commitment = FixedCommitment(
            user_id=user.id,
            title="Meeting",
            start_at=start,
            end_at=start + timedelta(hours=1),
        )
        db.add(commitment)
        db.flush()
        blocks.append({
            "id": commitment.id,
            "taskId": None,
            "title": "Meeting",
            "startAt": iso(start),
            "endAt": iso(start + timedelta(hours=1)),
            "type": "COMMITMENT",
            "status": "PLANNED",
        })
        explanation = "I added your meeting and kept the rest of the proposal clear."
    elif "study" in lower:
        duration_match = re.search(r"(\d+(?:\.\d+)?)\s*(hour|hr)", lower)
        minutes = int(float(duration_match.group(1)) * 60) if duration_match else 60
        created = create_task(
            TaskInput(title="Study session", category="ACADEMIC", estimatedMinutes=minutes),
            request,
            user,
            db,
        )
        proposal = generate_day_proposal(date, user, db)
        blocks = json.loads(proposal.proposed_blocks)
        explanation = f"I added a {minutes}-minute study task and rebuilt the proposal."
    else:
        explanation = "I regenerated the proposal with the latest tasks and profile."
    validate_proposal_blocks(blocks, user, db)
    proposal.proposed_blocks = json.dumps(blocks)
    proposal.explanation = explanation
    proposal.status = "PROPOSED"
    db.commit()
    db.refresh(proposal)
    return proposal_dict(proposal, blocks)


class AdaptInput(BaseModel):
    taskId: str = Field(min_length=1)
    newStartAt: datetime
    reason: str = Field(default="Move this task to a different time", min_length=1, max_length=250)


@app.post("/api/planner/{date}/adapt", status_code=201)
def adapt_planner(date: str, input: AdaptInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    day_start = selected.replace(hour=0, minute=0, second=0, microsecond=0).replace(tzinfo=None)
    plan = db.scalar(select(SchedulePlan).where(
        SchedulePlan.user_id == user.id,
        SchedulePlan.date == selected.replace(hour=0, minute=0, second=0, microsecond=0),
    ))
    if plan is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    current_blocks = db.scalars(select(ScheduleBlock).where(
        ScheduleBlock.plan_id == plan.id,
    ).order_by(ScheduleBlock.start_at)).all()
    moving_block = next((block for block in current_blocks if block.task_id == input.taskId and block.type == "TASK"), None)
    if moving_block is None:
        raise HTTPException(status_code=404, detail="Task is not on this day’s plan")
    task = db.scalar(select(Task).where(
        Task.id == input.taskId,
        Task.user_id == user.id,
        Task.cleared_at.is_(None),
        Task.completed.is_(False),
    ))
    if task is None:
        raise HTTPException(status_code=409, detail="This task is no longer active")

    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    wake_minutes = profile_clock_minutes(profile.wake_time if profile else None, 9 * 60, "wakeTime")
    sleep_minutes = profile_clock_minutes(profile.sleep_time if profile else None, 18 * 60, "sleepTime")
    if sleep_minutes <= wake_minutes:
        sleep_minutes += 24 * 60
    requested_start = input.newStartAt.astimezone(timezone.utc).replace(tzinfo=None) if input.newStartAt.tzinfo else input.newStartAt
    if requested_start.date() != day_start.date():
        raise HTTPException(status_code=422, detail="Choose a time on the same day as this plan")
    duration = aware(moving_block.end_at).replace(tzinfo=None) - aware(moving_block.start_at).replace(tzinfo=None)
    window_start = day_start + timedelta(minutes=wake_minutes)
    window_end = day_start + timedelta(minutes=sleep_minutes)
    candidate = max(requested_start, window_start)
    occupied = []
    for block in current_blocks:
        if block.id == moving_block.id:
            continue
        start_at = aware(block.start_at).replace(tzinfo=None)
        end_at = aware(block.end_at).replace(tzinfo=None)
        rest = timedelta(minutes=10) if block.type in {"TASK", "STUDY_SESSION"} else timedelta()
        occupied.append((start_at - rest, end_at + rest))
    while candidate + duration <= window_end:
        candidate_end = candidate + duration
        conflict = next((interval for interval in occupied if candidate < interval[1] and candidate_end > interval[0]), None)
        if conflict is None:
            break
        candidate = max(candidate + timedelta(minutes=1), conflict[1])
    else:
        raise HTTPException(status_code=409, detail="There is no open time for this task after the time you chose")
    if candidate + duration > window_end:
        raise HTTPException(status_code=409, detail="There is no open time for this task after the time you chose")
    if candidate == aware(moving_block.start_at).replace(tzinfo=None):
        raise HTTPException(status_code=409, detail="This task is already planned at that time")

    base_blocks = [schedule_block_dict(block) for block in current_blocks]
    proposed_blocks = [dict(block) for block in base_blocks]
    proposed_moving_block = next(block for block in proposed_blocks if block["id"] == moving_block.id)
    proposed_moving_block["startAt"] = candidate.isoformat()
    proposed_moving_block["endAt"] = (candidate + duration).isoformat()
    original_end = aware(moving_block.end_at).replace(tzinfo=None)
    moving_break = next((
        block for block in proposed_blocks
        if block["type"] == "BREAK"
        and datetime.fromisoformat(block["startAt"]).replace(tzinfo=None) == original_end
    ), None)
    if moving_break:
        break_start = candidate + duration
        break_end = break_start + timedelta(minutes=max(5, min(60, int((datetime.fromisoformat(moving_break["endAt"]) - datetime.fromisoformat(moving_break["startAt"])).total_seconds() // 60))))
        moving_break["startAt"] = break_start.isoformat()
        moving_break["endAt"] = break_end.isoformat()
    for old_proposal in db.scalars(select(ScheduleChangeProposal).where(
        ScheduleChangeProposal.user_id == user.id,
        ScheduleChangeProposal.plan_id == plan.id,
        ScheduleChangeProposal.status == "PENDING",
    )).all():
        old_proposal.status = "SUPERSEDED"
    proposal = ScheduleChangeProposal(
        user_id=user.id,
        plan_id=plan.id,
        reason=input.reason,
        status="PENDING",
        base_blocks=json.dumps(base_blocks),
        proposed_blocks=json.dumps(proposed_blocks),
    )
    db.add(proposal)
    db.flush()
    create_notification(
        db, user.id, "Schedule change suggested",
        f"A schedule change is ready to review: {input.reason}",
        "PLANNER", f"proposal:{proposal.id}:suggested",
        "PLAN", plan.id, f"/planner?date={date}", "📅", "Review change",
    )
    db.commit()
    db.refresh(proposal)
    return {
        "id": proposal.id,
        "reason": proposal.reason,
        "status": proposal.status,
        "blocks": proposed_blocks,
    }


@app.post("/api/planner/{date}/proposals/{proposal_id}/accept")
def accept_planner_proposal(date: str, proposal_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    plan = db.scalar(select(SchedulePlan).where(
        SchedulePlan.user_id == user.id,
        SchedulePlan.date == selected,
    ))
    proposal = None
    if plan:
        proposal = db.scalar(select(ScheduleChangeProposal).where(
            ScheduleChangeProposal.id == proposal_id,
            ScheduleChangeProposal.user_id == user.id,
            ScheduleChangeProposal.plan_id == plan.id,
        ))
    if plan is None or proposal is None:
        raise HTTPException(status_code=404, detail="Schedule change not found")
    if proposal.status != "PENDING":
        raise HTTPException(status_code=409, detail="This schedule change is no longer waiting for approval")

    current_blocks = db.scalars(select(ScheduleBlock).where(
        ScheduleBlock.plan_id == plan.id,
    ).order_by(ScheduleBlock.start_at)).all()
    if json.loads(proposal.base_blocks) != [schedule_block_dict(block) for block in current_blocks]:
        proposal.status = "SUPERSEDED"
        db.commit()
        raise HTTPException(status_code=409, detail="The day’s plan changed. Please preview the change again.")

    proposed_blocks = json.loads(proposal.proposed_blocks)
    base_commitments = {block["id"]: block for block in json.loads(proposal.base_blocks) if block["type"] == "COMMITMENT"}
    proposed_commitments = {block["id"]: block for block in proposed_blocks if block["type"] == "COMMITMENT"}
    if base_commitments != proposed_commitments:
        raise HTTPException(status_code=409, detail="A schedule change cannot move your regular schedule")

    scheduled_task_ids = set()
    scheduled_study_session_ids = set()
    intervals = []
    for block in proposed_blocks:
        if block["type"] not in {"TASK", "COMMITMENT", "STUDY_SESSION", "BREAK", "GOAL"}:
            raise HTTPException(status_code=409, detail="The proposed plan contains an unsupported item")
        start_at = datetime.fromisoformat(block["startAt"]).replace(tzinfo=None)
        end_at = datetime.fromisoformat(block["endAt"]).replace(tzinfo=None)
        if end_at <= start_at:
            raise HTTPException(status_code=409, detail="The proposed plan contains an invalid time")
        if block["type"] == "TASK":
            task_id = block.get("taskId")
            if not task_id:
                raise HTTPException(status_code=409, detail="The proposed plan repeats a task")
            active_task = db.scalar(select(Task).where(
                Task.id == task_id,
                Task.user_id == user.id,
                Task.cleared_at.is_(None),
                Task.completed.is_(False),
            ))
            if active_task is None:
                raise HTTPException(status_code=409, detail="A task in this proposal is no longer active")
            scheduled_task_ids.add(task_id)
        if block["type"] == "STUDY_SESSION":
            session_id = block.get("studySessionId")
            if not session_id or session_id in scheduled_study_session_ids:
                raise HTTPException(status_code=409, detail="The proposed plan repeats a study session")
            active_session = db.scalar(select(ExamStudySession).where(
                ExamStudySession.id == session_id,
                ExamStudySession.user_id == user.id,
            ))
            if active_session is None:
                raise HTTPException(status_code=409, detail="A study session in this proposal is no longer available")
            scheduled_study_session_ids.add(session_id)
        intervals.append((block["type"], start_at, end_at))
    for index, (left_type, left_start, left_end) in enumerate(intervals):
        for right_type, right_start, right_end in intervals[index + 1:]:
            if left_type == right_type == "COMMITMENT":
                continue
            if left_start < right_end and left_end > right_start:
                raise HTTPException(status_code=409, detail="The proposed task time conflicts with another item")

    for old_block in current_blocks:
        db.delete(old_block)
    db.flush()
    for block in proposed_blocks:
        db.add(ScheduleBlock(
            id=block["id"],
            plan_id=plan.id,
            task_id=block.get("studySessionId") if block["type"] == "STUDY_SESSION" else block.get("taskId"),
            title=block["title"],
            start_at=datetime.fromisoformat(block["startAt"]).replace(tzinfo=None),
            end_at=datetime.fromisoformat(block["endAt"]).replace(tzinfo=None),
            type=block["type"],
            status=block.get("status", "PLANNED"),
        ))
    proposal.status = "ACCEPTED"
    plan.status = "ADAPTED"
    create_notification(
        db, user.id, "Schedule change applied",
        "Your proposed schedule change was accepted and saved.",
        "PLANNER", f"proposal:{proposal.id}:accepted",
        "PLAN", plan.id, f"/planner?date={date}", "📅", "Open planner",
    )
    db.commit()
    saved_blocks = db.scalars(select(ScheduleBlock).where(
        ScheduleBlock.plan_id == plan.id,
    ).order_by(ScheduleBlock.start_at)).all()
    return {"status": proposal.status, "blocks": [schedule_block_dict(block) for block in saved_blocks]}


@app.post("/api/planner/{date}/proposals/{proposal_id}/reject")
def reject_planner_proposal(date: str, proposal_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    try:
        selected = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    plan = db.scalar(select(SchedulePlan).where(
        SchedulePlan.user_id == user.id,
        SchedulePlan.date == selected,
    ))
    proposal = None
    if plan:
        proposal = db.scalar(select(ScheduleChangeProposal).where(
            ScheduleChangeProposal.id == proposal_id,
            ScheduleChangeProposal.user_id == user.id,
            ScheduleChangeProposal.plan_id == plan.id,
        ))
    if plan is None or proposal is None:
        raise HTTPException(status_code=404, detail="Schedule change not found")
    if proposal.status != "PENDING":
        raise HTTPException(status_code=409, detail="This schedule change is no longer waiting for a response")
    proposal.status = "REJECTED"
    db.commit()
    return {"status": proposal.status}


@app.get("/api/goals")
def list_goals(user: User = Depends(current_user), db: Session = Depends(db_session)):
    goals = db.scalars(select(Goal).where(Goal.user_id == user.id)).all()
    result = []
    for g in goals:
        milestones = db.scalars(select(GoalMilestone).where(GoalMilestone.goal_id == g.id).order_by(GoalMilestone.progress_value)).all()
        calculated = milestone_progress(milestones)
        if calculated is None:
            calculated = g.progress
        result.append({
            "id": g.id, "title": g.title, "description": g.description,
            "targetDate": iso(g.target_date), "status": g.status,
            "category": g.category,
            "milestoneBased": g.milestone_based,
            "progress": calculated, "completionStatus": g.completion_status,
            "milestones": [{"id": m.id, "title": m.title, "progressValue": m.progress_value, "dueDate": iso(m.due_date), "completed": m.completed} for m in milestones],
        })
    return result


@app.post("/api/goals", status_code=201)
def create_goal(input: GoalInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    goal = Goal(
        user_id=user.id,
        title=input.title,
        description=input.description,
        target_date=input.targetDate,
        progress=input.progress or 0,
        category=input.category or "OTHER",
        milestone_based=input.milestoneBased if input.milestoneBased is not None else True,
    )
    db.add(goal)
    db.commit()
    db.refresh(goal)
    return {"id": goal.id, "title": goal.title, "description": goal.description, "progress": goal.progress, "status": goal.status}


@app.patch("/api/goals/{goal_id}")
def update_goal(goal_id: str, input: GoalUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    goal = db.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == user.id))
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    was_completed = goal.completion_status == "COMPLETED"
    if input.title is not None: goal.title = input.title
    if input.description is not None: goal.description = input.description
    if input.targetDate is not None: goal.target_date = input.targetDate
    if input.category is not None: goal.category = input.category
    if input.milestoneBased is not None: goal.milestone_based = input.milestoneBased
    if input.progress is not None: goal.progress = input.progress
    if input.completionStatus is not None:
        goal.completion_status = input.completionStatus
        if input.completionStatus == "COMPLETED":
            goal.progress = 100
    milestones = db.scalars(select(GoalMilestone).where(GoalMilestone.goal_id == goal.id)).all()
    calculated = milestone_progress(milestones)
    if calculated is not None:
        goal.progress = calculated
    if input.completionStatus == "COMPLETED" and not was_completed:
        create_notification(
            db, user.id, "Goal completed",
            f"🎉 “{goal.title}” is complete. Great work!",
            "GOAL", f"goal:{goal.id}:completed",
            "GOAL", goal.id, "/goals", "🏆", "Open goal",
        )
    db.commit()
    db.refresh(goal)
    return {"id": goal.id, "title": goal.title, "description": goal.description, "progress": goal.progress, "completionStatus": goal.completion_status}


@app.delete("/api/goals/{goal_id}", status_code=204)
def delete_goal(goal_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    goal = db.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == user.id))
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    db.delete(goal)
    db.commit()


@app.post("/api/goals/{goal_id}/milestones", status_code=201)
def create_milestone(goal_id: str, input: MilestoneInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    goal = db.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == user.id))
    if goal is None:
        raise HTTPException(status_code=404, detail="Goal not found")
    milestone = GoalMilestone(goal_id=goal.id, title=input.title, description=input.description, progress_value=input.progressValue, due_date=input.dueDate)
    db.add(milestone)
    db.flush()
    milestones = db.scalars(select(GoalMilestone).where(GoalMilestone.goal_id == goal.id)).all()
    goal.progress = milestone_progress(milestones) or 0
    db.commit()
    db.refresh(milestone)
    return {"id": milestone.id, "title": milestone.title, "description": milestone.description, "progressValue": milestone.progress_value, "dueDate": iso(milestone.due_date), "completed": milestone.completed}


@app.patch("/api/milestones/{milestone_id}")
def update_milestone(milestone_id: str, input: MilestoneUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    milestone = db.scalar(select(GoalMilestone).join(Goal).where(GoalMilestone.id == milestone_id, Goal.user_id == user.id))
    if milestone is None:
        raise HTTPException(status_code=404, detail="Milestone not found")
    was_completed = milestone.completed
    if input.title is not None: milestone.title = input.title
    if input.description is not None: milestone.description = input.description
    if input.progressValue is not None: milestone.progress_value = input.progressValue
    if input.completed is not None: milestone.completed = input.completed
    if input.dueDate is not None: milestone.due_date = input.dueDate
    goal = db.scalar(select(Goal).where(Goal.id == milestone.goal_id))
    db.flush()
    milestones = db.scalars(select(GoalMilestone).where(GoalMilestone.goal_id == goal.id)).all()
    goal.progress = milestone_progress(milestones) or 0
    if input.completed is True and not was_completed:
        create_notification(
            db, user.id, "Goal milestone completed",
            f"Great work — “{milestone.title}” is complete.",
            "GOAL", f"milestone:{milestone.id}:completed",
            "MILESTONE", milestone.id, "/goals", "🎯", "Open goal",
        )
    db.commit()
    db.refresh(milestone)
    return {"id": milestone.id, "title": milestone.title, "description": milestone.description, "progressValue": milestone.progress_value, "dueDate": iso(milestone.due_date), "completed": milestone.completed}


@app.delete("/api/milestones/{milestone_id}", status_code=204)
def delete_milestone(milestone_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    milestone = db.scalar(select(GoalMilestone).join(Goal).where(GoalMilestone.id == milestone_id, Goal.user_id == user.id))
    if milestone is None:
        raise HTTPException(status_code=404, detail="Milestone not found")
    goal = db.scalar(select(Goal).where(Goal.id == milestone.goal_id, Goal.user_id == user.id))
    db.delete(milestone)
    db.flush()
    remaining = db.scalars(select(GoalMilestone).where(GoalMilestone.goal_id == goal.id)).all()
    goal.progress = milestone_progress(remaining) or 0
    db.commit()


@app.get("/api/habits")
def list_habits(user: User = Depends(current_user), db: Session = Depends(db_session)):
    habits = db.scalars(select(Habit).where(Habit.user_id == user.id)).all()
    return [{
        "id": h.id, "title": h.title, "frequency": h.frequency, "targetCount": h.target_count,
        "records": [{"id": r.id, "date": iso(r.date), "completed": r.completed} for r in db.scalars(select(HabitRecord).where(HabitRecord.habit_id == h.id)).all()],
    } for h in habits]


@app.post("/api/habits", status_code=201)
def create_habit(input: HabitInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    habit = Habit(user_id=user.id, title=input.title, frequency=input.frequency or "DAILY", target_count=input.targetCount or 1)
    db.add(habit)
    db.commit()
    db.refresh(habit)
    return {"id": habit.id, "title": habit.title, "frequency": habit.frequency, "targetCount": habit.target_count, "records": []}


@app.post("/api/habits/{habit_id}/records")
def record_habit(habit_id: str, input: HabitRecordInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    habit = db.scalar(select(Habit).where(Habit.id == habit_id, Habit.user_id == user.id))
    if habit is None:
        raise HTTPException(status_code=404, detail="Habit not found")
    date = (input.date or datetime.now(timezone.utc)).replace(hour=0, minute=0, second=0, microsecond=0)
    record = db.scalar(select(HabitRecord).where(HabitRecord.habit_id == habit.id, HabitRecord.date == date))
    if record is None:
        record = HabitRecord(habit_id=habit.id, date=date, completed=input.completed if input.completed is not None else True)
        db.add(record)
    else:
        record.completed = input.completed if input.completed is not None else True
    db.commit()
    db.refresh(record)
    return {"id": record.id, "date": iso(record.date), "completed": record.completed}


@app.post("/api/mood", status_code=201)
def record_mood(input: MoodInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    entry = MoodEntry(user_id=user.id, mood=input.mood, energy=input.energy, note=input.note)
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return {"id": entry.id, "mood": entry.mood, "energy": entry.energy, "note": entry.note, "createdAt": iso(entry.created_at)}


def focus_remaining_seconds(session: FocusSession, now: datetime) -> int:
    if session.paused_remaining_seconds is not None:
        return max(0, session.paused_remaining_seconds)
    target_end = aware(session.target_end_at) if session.target_end_at else (
        aware(session.started_at) + timedelta(minutes=session.minutes)
    )
    return max(0, int((target_end - now).total_seconds()))


def complete_expired_focus_session(session: FocusSession, now: datetime, db: Session, user_id: str) -> bool:
    if session.status != "RUNNING" or focus_remaining_seconds(session, now) > 0:
        return False
    target_end = aware(session.target_end_at) if session.target_end_at else (
        aware(session.started_at) + timedelta(minutes=session.minutes)
    )
    session.status = "COMPLETED"
    session.completed = True
    session.actual_minutes = session.minutes
    session.ended_at = min(target_end, now) if session.paused_remaining_seconds is None else now
    session.paused_at = None
    session.paused_remaining_seconds = None
    create_notification(
        db, user_id, "Focus session completed",
        f"Great work — your {session.minutes}-minute focus session is complete.",
        "FOCUS", f"focus:{session.id}:completed",
        "FOCUS", session.id, "/focus", "🧠", "Open focus",
    )
    return True


def focus_session_response(session: FocusSession, now: datetime) -> dict:
    target_end = aware(session.target_end_at) if session.target_end_at else (
        aware(session.started_at) + timedelta(minutes=session.minutes)
    )
    return {
        "id": session.id,
        "minutes": session.minutes,
        "startedAt": iso(session.started_at),
        "targetEndAt": iso(target_end),
        "paused": session.paused_at is not None,
        "pausedRemainingSeconds": focus_remaining_seconds(session, now),
        "status": session.status,
        "actualMinutes": session.actual_minutes,
        "resumed": True,
    }


@app.post("/api/focus", status_code=201)
def create_focus(input: FocusInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    running = db.scalar(select(FocusSession).where(
        FocusSession.user_id == user.id,
        FocusSession.status == "RUNNING",
    ))
    if running:
        now = datetime.now(timezone.utc)
        if not complete_expired_focus_session(running, now, db, user.id):
            return focus_session_response(running, now)
        db.commit()
    now = datetime.now(timezone.utc)
    session = FocusSession(
        user_id=user.id,
        started_at=now,
        minutes=input.minutes,
        task_id=input.taskId,
        completed=False,
        status="RUNNING",
        actual_minutes=0,
        target_end_at=now + timedelta(minutes=input.minutes),
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return focus_session_response(session, now) | {"resumed": False}


@app.get("/api/focus")
def get_running_focus(user: User = Depends(current_user), db: Session = Depends(db_session)):
    running = db.scalar(select(FocusSession).where(
        FocusSession.user_id == user.id,
        FocusSession.status == "RUNNING",
    ))
    if running is None:
        return None
    now = datetime.now(timezone.utc)
    if complete_expired_focus_session(running, now, db, user.id):
        db.commit()
        db.refresh(running)
    return focus_session_response(running, now)


class FocusPauseInput(BaseModel):
    paused: bool


@app.patch("/api/focus/{session_id}")
def update_focus_state(session_id: str, input: FocusPauseInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    session = db.scalar(select(FocusSession).where(FocusSession.id == session_id, FocusSession.user_id == user.id))
    if session is None:
        raise HTTPException(status_code=404, detail="Focus session not found")
    now = datetime.now(timezone.utc)
    if session.status != "RUNNING":
        return focus_session_response(session, now)
    if complete_expired_focus_session(session, now, db, user.id):
        db.commit()
        db.refresh(session)
        return focus_session_response(session, now)
    if input.paused and session.paused_at is None:
        remaining = focus_remaining_seconds(session, now)
        session.paused_at = now
        session.paused_remaining_seconds = remaining
    elif not input.paused and session.paused_at is not None:
        remaining = session.paused_remaining_seconds or 0
        session.target_end_at = now + timedelta(seconds=remaining)
        session.paused_at = None
        session.paused_remaining_seconds = None
    db.commit()
    db.refresh(session)
    return focus_session_response(session, now)


@app.post("/api/focus/{session_id}/stop")
def stop_focus(session_id: str, input: FocusStopInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    session = db.scalar(select(FocusSession).where(FocusSession.id == session_id, FocusSession.user_id == user.id))
    if session is None:
        raise HTTPException(status_code=404, detail="Focus session not found")
    if session.status != "RUNNING":
        return {"id": session.id, "status": session.status, "actualMinutes": session.actual_minutes}
    now = datetime.now(timezone.utc)
    if complete_expired_focus_session(session, now, db, user.id):
        db.commit()
        db.refresh(session)
        return {"id": session.id, "status": session.status, "actualMinutes": session.actual_minutes}
    status_value = input.status if input.status in {"COMPLETED", "STOPPED", "INTERRUPTED"} else "STOPPED"
    if status_value == "COMPLETED":
        raise HTTPException(status_code=409, detail="A focus session can only be completed when its timer reaches zero")
    remaining = focus_remaining_seconds(session, now)
    elapsed = max(0, session.minutes * 60 - remaining) // 60
    session.status = status_value
    session.completed = status_value == "COMPLETED"
    session.actual_minutes = elapsed
    session.ended_at = now
    if status_value == "INTERRUPTED":
        session.interrupted_at = session.ended_at
    create_notification(
        db, user.id, "Focus session ended early",
        f"Your focus session ended with {elapsed} minutes recorded.",
        "FOCUS", f"focus:{session.id}:{status_value.lower()}",
        "FOCUS", session.id, "/focus", "🧠", "Open focus",
    )
    db.flush()
    focus_count = db.scalar(select(func.count(FocusSession.id)).where(
        FocusSession.user_id == user.id,
        FocusSession.status == "COMPLETED",
    )) or 0
    if focus_count in {5, 10, 25, 50}:
        create_notification(
            db, user.id, "Focus milestone reached",
            f"🎉 You’ve completed {focus_count} focus sessions.",
            "ACHIEVEMENT", f"focus-milestone:{focus_count}",
            "FOCUS", session.id, "/journey", "🏆", "Open achievements",
        )
    db.commit()
    db.refresh(session)
    return {"id": session.id, "status": session.status, "actualMinutes": session.actual_minutes}


@app.get("/api/exams")
def list_exams(user: User = Depends(current_user), db: Session = Depends(db_session)):
    exams = db.scalars(select(Exam).where(Exam.user_id == user.id)).all()
    result = []
    for exam in exams:
        subjects = db.scalars(select(ExamSubject).where(ExamSubject.exam_id == exam.id).order_by(ExamSubject.order_index, ExamSubject.name)).all()
        subject_data = []
        total = 0
        completed = 0
        requiring_revision = 0
        for subject in subjects:
            topics = db.scalars(select(ExamTopic).where(ExamTopic.subject_id == subject.id).order_by(ExamTopic.order_index, ExamTopic.title)).all()
            subject_completed = sum(1 for topic in topics if topic.status == "COMPLETED")
            subject_revision = sum(1 for topic in topics if topic.revision_requested)
            subject_total = len(topics)
            subject_data.append({
                "id": subject.id, "name": subject.name, "orderIndex": subject.order_index,
                "progress": round(subject_completed * 100 / subject_total, 1) if subject_total else 0,
                "topics": [{
                    "id": t.id, "title": t.title, "unit": t.unit,
                    "status": t.status, "revisionRequested": t.revision_requested,
                    "parentTopicId": t.parent_topic_id, "orderIndex": t.order_index,
                } for t in topics],
            })
            total += subject_total
            completed += subject_completed
            requiring_revision += subject_revision
        result.append({
            "id": exam.id, "name": exam.name, "year": exam.year,
            "examDate": iso(exam.exam_date), "syllabusSource": exam.syllabus_source,
            "stream": exam.stream, "syllabusRetrievalStatus": exam.syllabus_retrieval_status,
            "syllabusRetrievedAt": iso(exam.syllabus_retrieved_at), "syllabusVersion": exam.syllabus_version,
            "overallProgress": round(completed * 100 / total, 1) if total else 0,
            "completedTopics": completed, "remainingTopics": total - completed,
            "revisionTopics": requiring_revision, "subjects": subject_data,
        })
    return result


def exam_study_plan_data(exam: Exam, user: User, db: Session) -> dict:
    sessions = db.scalars(select(ExamStudySession).where(
        ExamStudySession.user_id == user.id,
        ExamStudySession.exam_id == exam.id,
    ).order_by(ExamStudySession.scheduled_date, ExamStudySession.created_at)).all()
    topics = db.scalars(select(ExamTopic).join(ExamSubject).where(
        ExamSubject.exam_id == exam.id,
    ).order_by(ExamSubject.name, ExamTopic.title)).all()
    topic_by_id = {topic.id: topic for topic in topics}
    represented_topic_ids = {session.topic_id for session in sessions}
    active_topics = [topic for topic in topics if topic.status != "COMPLETED" or topic.revision_requested]
    return {
        "examId": exam.id,
        "examDate": iso(exam.exam_date),
        "sessions": [{
            "id": session.id,
            "topicId": session.topic_id,
            "topicTitle": topic_by_id[session.topic_id].title,
            "scheduledDate": session.scheduled_date.date().isoformat(),
            "durationMinutes": session.duration_minutes,
            "type": session.session_type,
            "status": session.status,
        } for session in sessions if session.topic_id in topic_by_id],
        "unscheduledTopics": [{
            "id": topic.id,
            "title": topic.title,
        } for topic in active_topics if topic.id not in represented_topic_ids],
    }


@app.get("/api/exams/{exam_id}/study-plan")
def get_exam_study_plan(exam_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    exam = db.scalar(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found")
    return exam_study_plan_data(exam, user, db)


@app.post("/api/exams/{exam_id}/study-plan")
def create_exam_study_plan(exam_id: str, input: StudyPlanInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    exam = db.scalar(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found")
    if exam.exam_date is None:
        raise HTTPException(status_code=422, detail="Add an exam date before making a study plan")
    if input.sessionMinutes > input.minutesPerDay:
        raise HTTPException(status_code=422, detail="A study session must fit within your daily study time")
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    user_tz = user_timezone(profile)
    today = datetime.now(user_tz).date()
    exam_day = aware(exam.exam_date).astimezone(user_tz).date()
    if exam_day < today:
        raise HTTPException(status_code=422, detail="The exam date has passed")

    rest_days = []
    if profile and profile.rest_days:
        try:
            parsed_rest_days = json.loads(profile.rest_days)
            rest_days = parsed_rest_days if isinstance(parsed_rest_days, list) else []
        except json.JSONDecodeError:
            rest_days = [day.strip() for day in profile.rest_days.split(",") if day.strip()]
    rest_day_names = {
        day.strip().casefold()
        for day in rest_days
        if isinstance(day, str) and day.strip()
    }
    available_dates = [
        today + timedelta(days=offset)
        for offset in range(max(1, (exam_day - today).days))
        if (today + timedelta(days=offset)).strftime("%A").casefold() not in rest_day_names
    ]
    if not available_dates:
        raise HTTPException(status_code=422, detail="There are no study days available before the exam")

    topics = db.scalars(select(ExamTopic).join(ExamSubject).where(
        ExamSubject.exam_id == exam.id,
    ).order_by(ExamSubject.name, ExamTopic.title)).all()
    active_topics = sorted(
        (topic for topic in topics if topic.status != "COMPLETED" or topic.revision_requested),
        key=lambda topic: (not topic.revision_requested, topic.title.casefold()),
    )
    existing_sessions = db.scalars(select(ExamStudySession).where(
        ExamStudySession.user_id == user.id,
        ExamStudySession.exam_id == exam.id,
    )).all()
    completed_sessions = {
        (session.topic_id, session.session_type)
        for session in existing_sessions
        if session.status == "COMPLETED"
    }
    for session in existing_sessions:
        if session.status == "PLANNED":
            for block in db.scalars(select(ScheduleBlock).where(
                ScheduleBlock.type == "STUDY_SESSION",
                ScheduleBlock.task_id == session.id,
            )).all():
                db.delete(block)
            db.delete(session)
    db.flush()

    sessions_per_day = input.minutesPerDay // input.sessionMinutes
    planned_count = 0
    unscheduled = 0
    for topic in active_topics:
        session_type = "REVISION" if topic.revision_requested else "STUDY"
        if (topic.id, session_type) in completed_sessions:
            continue
        day_index = planned_count // sessions_per_day
        if day_index >= len(available_dates):
            unscheduled += 1
            continue
        db.add(ExamStudySession(
            user_id=user.id,
            exam_id=exam.id,
            topic_id=topic.id,
            scheduled_date=datetime.combine(available_dates[day_index], time.min),
            duration_minutes=input.sessionMinutes,
            session_type=session_type,
            status="PLANNED",
        ))
        planned_count += 1
    db.commit()
    result = exam_study_plan_data(exam, user, db)
    result["minutesPerDay"] = input.minutesPerDay
    result["sessionMinutes"] = input.sessionMinutes
    result["newSessions"] = planned_count
    result["unplannedTopicCount"] = unscheduled
    return result


@app.patch("/api/exam-study-sessions/{session_id}")
def update_exam_study_session(session_id: str, input: StudySessionUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    session = db.scalar(select(ExamStudySession).where(
        ExamStudySession.id == session_id,
        ExamStudySession.user_id == user.id,
    ))
    if session is None:
        raise HTTPException(status_code=404, detail="Study session not found")
    session.status = "COMPLETED" if input.completed else "PLANNED"
    schedule_blocks = db.scalars(select(ScheduleBlock).join(
        SchedulePlan, SchedulePlan.id == ScheduleBlock.plan_id,
    ).where(
        SchedulePlan.user_id == user.id,
        ScheduleBlock.type == "STUDY_SESSION",
        ScheduleBlock.task_id == session.id,
    )).all()
    for block in schedule_blocks:
        block.status = session.status
    db.commit()
    db.refresh(session)
    return {
        "id": session.id,
        "topicId": session.topic_id,
        "scheduledDate": session.scheduled_date.date().isoformat(),
        "durationMinutes": session.duration_minutes,
        "type": session.session_type,
        "status": session.status,
    }


@app.post("/api/exams", status_code=201)
def create_exam(input: ExamInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    exam = Exam(
        user_id=user.id,
        name=input.name,
        exam_date=input.examDate,
        syllabus_source=input.syllabusSource,
        year=input.year,
        stream=input.stream,
        syllabus_retrieval_status="MANUAL" if not input.syllabusSource else "SOURCE_RECORDED",
    )
    db.add(exam)
    db.commit()
    db.refresh(exam)
    return {"id": exam.id, "name": exam.name, "year": exam.year, "examDate": iso(exam.exam_date), "syllabusSource": exam.syllabus_source}


@app.delete("/api/exams/{exam_id}", status_code=204)
def delete_exam(exam_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    exam = db.scalar(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found")
    for session in db.scalars(select(ExamStudySession).where(
        ExamStudySession.exam_id == exam.id,
        ExamStudySession.user_id == user.id,
    )).all():
        for block in db.scalars(select(ScheduleBlock).where(
            ScheduleBlock.type == "STUDY_SESSION",
            ScheduleBlock.task_id == session.id,
        )).all():
            db.delete(block)
        db.delete(session)
    db.delete(exam)
    db.commit()


class GateSyllabusLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active_href: Optional[str] = None
        self.active_text: list[str] = []
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]):
        if tag == "a":
            self.active_href = dict(attrs).get("href")
            self.active_text = []

    def handle_data(self, data: str):
        if self.active_href:
            self.active_text.append(data)

    def handle_endtag(self, tag: str):
        if tag == "a" and self.active_href:
            self.links.append((" ".join(self.active_text).strip(), self.active_href))
            self.active_href = None
            self.active_text = []


GATE_SYLLABUS_PAGE = "https://gate2026.iitg.ac.in/exam-papers-and-syllabus.html"
GATE_BASE_URL = "https://gate2026.iitg.ac.in/"
GATE_PDF_PREFIX = "/doc/GATE2026_Syllabus/"


def fetch_official_content(url: str, max_bytes: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Liflow/1.0"})
    with urllib.request.urlopen(request, timeout=12) as response:
        content = response.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError("Official syllabus source is larger than the supported download size")
    return content


def extract_official_pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted or len(reader.pages) > 40:
        raise ValueError("Official syllabus PDF is not supported")
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if len(text) > 200_000:
        raise ValueError("Official syllabus text is larger than the supported size")
    return text


def split_syllabus_topics(text: str, label: str = "") -> list[str]:
    cleaned = re.sub(r"\s+", " ", text).strip(" \t\r\n.;:")
    if not cleaned:
        return []
    fragments = re.split(r"(?<=[.!?])\s+", cleaned)
    topics = []
    for fragment in fragments:
        fragment = fragment.strip(" \t\r\n.;:")
        if not fragment:
            continue
        title = f"{label}: {fragment}" if label else fragment
        if len(title) > 200:
            title = title[:197].rsplit(" ", maxsplit=1)[0] + "..."
        topics.append(title)
    return topics


def parse_gate_syllabus(text: str) -> list[dict]:
    section_matches = list(re.finditer(r"(?m)^Section\s+\d+\s*:\s*([^\n]+)", text))
    if section_matches:
        sections = []
        topic_marker = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Za-z0-9& ,()/+\-]{1,48}):\s*")
        for index, match in enumerate(section_matches):
            end = section_matches[index + 1].start() if index + 1 < len(section_matches) else len(text)
            content = text[match.end():end].strip()
            markers = list(topic_marker.finditer(content))
            topics = []
            if markers:
                topics.extend(split_syllabus_topics(content[:markers[0].start()]))
                for marker_index, marker in enumerate(markers):
                    fragment_end = markers[marker_index + 1].start() if marker_index + 1 < len(markers) else len(content)
                    topics.extend(split_syllabus_topics(content[marker.end():fragment_end], marker.group(1).strip()))
            else:
                topics.extend(split_syllabus_topics(content))
            sections.append({"name": match.group(1).strip(), "topics": list(dict.fromkeys(topics))})
        return [section for section in sections if section["topics"]]

    aptitude_headings = list(re.finditer(
        r"(?m)^\s*(Verbal Aptitude|Quantitative Aptitude|Analytical Aptitude|Spatial Aptitude)\s*$",
        text,
    ))
    if aptitude_headings:
        topics = []
        for index, match in enumerate(aptitude_headings):
            end = aptitude_headings[index + 1].start() if index + 1 < len(aptitude_headings) else len(text)
            content = text[match.end():end]
            markers = list(re.finditer(r"(?<![A-Za-z0-9])([A-Z][A-Za-z0-9& ,()/+\-]{1,48}):\s*", content))
            if markers:
                topics.extend(split_syllabus_topics(content[:markers[0].start()], match.group(1)))
                for marker_index, marker in enumerate(markers):
                    fragment_end = markers[marker_index + 1].start() if marker_index + 1 < len(markers) else len(content)
                    label = f"{match.group(1)} — {marker.group(1).strip()}"
                    topics.extend(split_syllabus_topics(content[marker.end():fragment_end], label))
            else:
                topics.extend(split_syllabus_topics(content, match.group(1)))
        return [{"name": "General Aptitude", "topics": list(dict.fromkeys(topics))}] if topics else []
    return []


def gate_paper_pdf_url(stream: str, page_content: bytes) -> Optional[str]:
    parser = GateSyllabusLinkParser()
    parser.feed(page_content.decode("utf-8", errors="replace"))
    query = re.sub(r"[^a-z0-9]+", " ", stream.casefold()).strip()
    candidates = set()
    for label, href in parser.links:
        url = urljoin(GATE_SYLLABUS_PAGE, href)
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "gate2026.iitg.ac.in":
            continue
        if not parsed.path.startswith(GATE_PDF_PREFIX) or not parsed.path.lower().endswith(".pdf"):
            continue
        normalized_label = re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip()
        if query and (query == normalized_label or query in normalized_label):
            candidates.add(url)
    return next(iter(candidates)) if len(candidates) == 1 else None


def add_gate_syllabus(exam: Exam, db: Session) -> dict:
    if exam.year != 2026:
        exam.syllabus_retrieval_status = "UNSUPPORTED_YEAR"
        db.commit()
        return {
            "status": exam.syllabus_retrieval_status,
            "source": GATE_SYLLABUS_PAGE,
            "message": "Automatic syllabus import is only available for GATE 2026 right now.",
        }
    if not exam.stream or not exam.stream.strip():
        exam.syllabus_retrieval_status = "PAPER_REQUIRED"
        db.commit()
        return {
            "status": exam.syllabus_retrieval_status,
            "source": GATE_SYLLABUS_PAGE,
            "message": "Add the GATE paper name or code to find its official syllabus.",
        }
    try:
        page_content = fetch_official_content(GATE_SYLLABUS_PAGE, 2_000_000)
        paper_url = gate_paper_pdf_url(exam.stream, page_content)
        if paper_url is None:
            exam.syllabus_retrieval_status = "PAPER_NOT_FOUND"
            exam.syllabus_source = GATE_SYLLABUS_PAGE
            exam.syllabus_retrieved_at = datetime.now(timezone.utc)
            db.commit()
            return {
                "status": exam.syllabus_retrieval_status,
                "source": GATE_SYLLABUS_PAGE,
                "message": "We couldn’t find a matching paper in the official GATE syllabus list.",
            }
        general_aptitude_url = urljoin(GATE_BASE_URL, "doc/GATE2026_Syllabus/GA_2026_Syllabus.pdf")
        paper_content = fetch_official_content(paper_url, 3_000_000)
        aptitude_content = fetch_official_content(general_aptitude_url, 3_000_000)
        parsed_sections = parse_gate_syllabus(extract_official_pdf_text(paper_content))
        aptitude_sections = parse_gate_syllabus(extract_official_pdf_text(aptitude_content))
        sections = [*aptitude_sections, *parsed_sections]
        if not parsed_sections or not aptitude_sections:
            raise ValueError("Official syllabus text could not be organized into topics")
    except (urllib.error.URLError, TimeoutError, OSError, PdfReadError, ValueError):
        exam.syllabus_retrieval_status = "RETRIEVAL_FAILED"
        exam.syllabus_source = GATE_SYLLABUS_PAGE
        exam.syllabus_retrieved_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "status": exam.syllabus_retrieval_status,
            "source": GATE_SYLLABUS_PAGE,
            "message": "The official syllabus is temporarily unavailable. Please try again later.",
        }

    subjects_added = 0
    topics_added = 0
    existing_subjects = db.scalars(select(ExamSubject).where(ExamSubject.exam_id == exam.id)).all()
    subject_by_name = {subject.name.casefold(): subject for subject in existing_subjects}
    for section in sections:
        name = section["name"]
        subject = subject_by_name.get(name.casefold())
        if subject is None:
            subject = ExamSubject(exam_id=exam.id, name=name)
            db.add(subject)
            db.flush()
            subject_by_name[name.casefold()] = subject
            subjects_added += 1
        existing_topics = {
            topic.title.casefold()
            for topic in db.scalars(select(ExamTopic).where(ExamTopic.subject_id == subject.id)).all()
        }
        for title in section["topics"]:
            if title.casefold() in existing_topics:
                continue
            db.add(ExamTopic(subject_id=subject.id, title=title, status="NOT_STARTED"))
            existing_topics.add(title.casefold())
            topics_added += 1

    digest = hashlib.sha256(paper_content + aptitude_content).hexdigest()
    exam.syllabus_source = GATE_SYLLABUS_PAGE
    exam.syllabus_retrieval_status = "EXTRACTED"
    exam.syllabus_retrieved_at = datetime.now(timezone.utc)
    exam.syllabus_version = digest[:16]
    db.commit()
    return {
        "status": exam.syllabus_retrieval_status,
        "source": GATE_SYLLABUS_PAGE,
        "paperSource": paper_url,
        "generalAptitudeSource": general_aptitude_url,
        "retrievedAt": iso(exam.syllabus_retrieved_at),
        "version": exam.syllabus_version,
        "subjectsAdded": subjects_added,
        "topicsAdded": topics_added,
        "message": f"Added {topics_added} syllabus topics from the official GATE 2026 PDFs.",
    }


@app.post("/api/exams/{exam_id}/retrieve-syllabus")
def retrieve_official_syllabus(exam_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    exam = db.scalar(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found")
    name = exam.name.upper()
    if "GATE" in name:
        return add_gate_syllabus(exam, db)
    source_map = {
        "CAT": "https://iimcat.ac.in/",
        "UPSC": "https://upsc.gov.in/examinations/notifications",
        "GRE": "https://www.ets.org/gre/test-takers/general-test/prepare.html",
    }
    url = next((value for key, value in source_map.items() if key in name), None)
    if not url:
        exam.syllabus_retrieval_status = "UNSUPPORTED"
        db.commit()
        return {
            "status": "UNSUPPORTED",
            "source": None,
            "message": "We don’t have a verified official source configured for this exam.",
        }
    try:
        content = fetch_official_content(url, 2_000_000)
        digest = hashlib.sha256(content).hexdigest()
        exam.syllabus_source = url
        exam.syllabus_retrieval_status = "OFFICIAL_SOURCE_REACHED"
        exam.syllabus_retrieved_at = datetime.now(timezone.utc)
        exam.syllabus_version = digest[:16]
        db.commit()
        return {
            "status": exam.syllabus_retrieval_status,
            "source": url,
            "retrievedAt": iso(exam.syllabus_retrieved_at),
            "version": exam.syllabus_version,
            "message": "We reached the official page, but automatic syllabus import is not supported for this exam yet.",
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        exam.syllabus_retrieval_status = "RETRIEVAL_FAILED"
        exam.syllabus_source = url
        exam.syllabus_retrieved_at = datetime.now(timezone.utc)
        db.commit()
        return {
            "status": "RETRIEVAL_FAILED",
            "source": url,
            "retrievedAt": iso(exam.syllabus_retrieved_at),
            "message": "The official syllabus is temporarily unavailable. Please try again later.",
        }


@app.post("/api/exams/{exam_id}/subjects", status_code=201)
def create_exam_subject(exam_id: str, input: ExamSubjectInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    exam = db.scalar(select(Exam).where(Exam.id == exam_id, Exam.user_id == user.id))
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found")
    count = len(db.scalars(select(ExamSubject).where(ExamSubject.exam_id == exam.id)).all())
    subject = ExamSubject(exam_id=exam.id, name=input.name, order_index=input.orderIndex if input.orderIndex is not None else count)
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return {"id": subject.id, "name": subject.name, "orderIndex": subject.order_index, "progress": 0, "topics": []}


@app.patch("/api/exams/subjects/{subject_id}")
def update_exam_subject(subject_id: str, input: ExamSubjectUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    subject = db.scalar(select(ExamSubject).join(Exam).where(ExamSubject.id == subject_id, Exam.user_id == user.id))
    if subject is None:
        raise HTTPException(status_code=404, detail="Subject not found")
    if input.name is not None:
        subject.name = input.name
    if input.orderIndex is not None:
        subject.order_index = input.orderIndex
    db.commit()
    db.refresh(subject)
    return {"id": subject.id, "name": subject.name, "orderIndex": subject.order_index}


@app.delete("/api/exams/subjects/{subject_id}", status_code=204)
def delete_exam_subject(subject_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    subject = db.scalar(select(ExamSubject).join(Exam).where(ExamSubject.id == subject_id, Exam.user_id == user.id))
    if subject is None:
        raise HTTPException(status_code=404, detail="Subject not found")
    db.delete(subject)
    db.commit()


@app.post("/api/exams/subjects/{subject_id}/topics", status_code=201)
def create_exam_topic(subject_id: str, input: ExamTopicInput, user: User = Depends(current_user), db: Session = Depends(db_session)):
    subject = db.scalar(select(ExamSubject).join(Exam).where(ExamSubject.id == subject_id, Exam.user_id == user.id))
    if subject is None:
        raise HTTPException(status_code=404, detail="Subject not found")
    if input.status not in {"NOT_STARTED", "IN_PROGRESS", "COMPLETED", "REVISION_REQUIRED"}:
        raise HTTPException(status_code=422, detail="Invalid topic status")
    if input.parentTopicId:
        parent = db.scalar(select(ExamTopic).where(ExamTopic.id == input.parentTopicId, ExamTopic.subject_id == subject.id))
        if parent is None:
            raise HTTPException(status_code=422, detail="The parent topic does not belong to this subject")
    count = len(db.scalars(select(ExamTopic).where(ExamTopic.subject_id == subject.id)).all())
    topic = ExamTopic(
        subject_id=subject.id,
        title=input.title,
        unit=input.unit,
        status=input.status or "NOT_STARTED",
        revision_requested=input.revisionRequested or False,
        parent_topic_id=input.parentTopicId,
        order_index=input.orderIndex if input.orderIndex is not None else count,
    )
    db.add(topic)
    db.commit()
    db.refresh(topic)
    return {
        "id": topic.id, "title": topic.title, "unit": topic.unit,
        "status": topic.status, "revisionRequested": topic.revision_requested,
        "parentTopicId": topic.parent_topic_id, "orderIndex": topic.order_index,
    }


class ExamTopicUpdate(BaseModel):
    status: Optional[str] = None
    revisionRequested: Optional[bool] = None
    title: Optional[str] = None
    unit: Optional[str] = None
    parentTopicId: Optional[str] = None
    orderIndex: Optional[int] = Field(default=None, ge=0)


@app.patch("/api/exams/topics/{topic_id}")
def update_exam_topic(topic_id: str, input: ExamTopicUpdate, user: User = Depends(current_user), db: Session = Depends(db_session)):
    topic = db.scalar(select(ExamTopic).join(ExamSubject).join(Exam).where(ExamTopic.id == topic_id, Exam.user_id == user.id))
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found")
    if input.status is not None:
        if input.status not in {"NOT_STARTED", "IN_PROGRESS", "COMPLETED", "REVISION_REQUIRED"}:
            raise HTTPException(status_code=422, detail="Invalid topic status")
        topic.status = input.status
    if input.revisionRequested is not None:
        topic.revision_requested = input.revisionRequested
    if input.title is not None:
        topic.title = input.title
    if input.unit is not None:
        topic.unit = input.unit
    if "parentTopicId" in input.model_fields_set:
        if input.parentTopicId:
            parent = db.scalar(select(ExamTopic).where(
                ExamTopic.id == input.parentTopicId,
                ExamTopic.subject_id == topic.subject_id,
            ))
            if parent is None or parent.id == topic.id:
                raise HTTPException(status_code=422, detail="Choose a valid parent topic")
        topic.parent_topic_id = input.parentTopicId
    if input.orderIndex is not None:
        topic.order_index = input.orderIndex
    db.commit()
    db.refresh(topic)
    return {
        "id": topic.id, "title": topic.title, "unit": topic.unit,
        "status": topic.status, "revisionRequested": topic.revision_requested,
        "parentTopicId": topic.parent_topic_id, "orderIndex": topic.order_index,
    }


@app.delete("/api/exams/topics/{topic_id}", status_code=204)
def delete_exam_topic(topic_id: str, user: User = Depends(current_user), db: Session = Depends(db_session)):
    topic = db.scalar(select(ExamTopic).join(ExamSubject).join(Exam).where(ExamTopic.id == topic_id, Exam.user_id == user.id))
    if topic is None:
        raise HTTPException(status_code=404, detail="Topic not found")
    for child in db.scalars(select(ExamTopic).where(ExamTopic.parent_topic_id == topic.id)).all():
        child.parent_topic_id = None
    db.delete(topic)
    db.commit()


def request_gemini_intent(
    message_history: list[AIMessage],
    local_today: date,
    profile: Optional[UserProfile] = None,
):
    if not settings.gemini_api_key:
        return None, "api_key_missing"
    if not re.fullmatch(r"[A-Za-z0-9._-]+", settings.gemini_model):
        logger.warning("Gemini request skipped because GEMINI_MODEL is invalid")
        return None, "invalid_configuration"

    intent_names = [
        "CHAT", "CREATE_TASK", "COMPLETE_TASK", "POSTPONE_TASK",
        "LIST_TASKS", "PLAN_DAY", "PRODUCTIVITY_SUMMARY",
    ]
    primary_role, additional_roles = profile_roles(profile)
    role_names = [
        ROLE_LABELS[role]
        for role in [primary_role, *additional_roles]
    ]
    profile_context = (
        f"The user's selected roles are: {', '.join(role_names)}. "
        f"Their preferred productive time is {profile.preferred_time or 'not set'} and "
        f"their available time is {profile.available_hours or 'not set'} hours per day. "
        f"Exam preparation is {'enabled' if exam_preparation_is_enabled(profile) else 'not enabled'}."
        if profile else "The user's role and schedule preferences have not been set."
    )
    request_body = {
        "systemInstruction": {
            "parts": [{
                "text": (
                    "You are a planner assistant intent parser. Today in the user's timezone is "
                    f"{local_today.isoformat()}. Classify the user's request into exactly one supported intent. "
                    f"{profile_context} Use all selected roles as one combined lifestyle; do not assume one role "
                    "replaces the others, and do not invent personal habits or history. "
                    "Do not suggest exam preparation unless it is enabled or the user explicitly asks about an exam. "
                    "Only choose an action intent when the user explicitly asked for it. Never claim an action "
                    "has already happened. For CREATE_TASK, extract a concise title and an ISO due date only if "
                    "the user gave an unambiguous date; a task may be created without a due date. For "
                    "COMPLETE_TASK and POSTPONE_TASK, extract the task title. POSTPONE_TASK requires an "
                    "unambiguous future ISO due date. If required information is missing or ambiguous, choose "
                    "CHAT and ask one short question. For PLAN_DAY, extract targetDate if the user names a day, "
                    "busyUntil in HH:MM if they say they are busy until a time, studyMinutes if they request a "
                    "study duration, breakMinutes if they ask for more breaks, and manageable=true if they ask "
                    "to make the day more manageable. For CHAT, provide a brief friendly answer. Return only "
                    "the requested JSON object."
                )
            }]
        },
        "contents": [
            {
                "role": "user" if item.role == "USER" else "model",
                "parts": [{"text": item.content}],
            }
            for item in message_history
        ],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 512,
            "responseMimeType": "application/json",
            "responseJsonSchema": {
                "type": "object",
                "properties": {
                    "intent": {"type": "string", "enum": intent_names},
                    "reply": {"type": "string"},
                    "taskTitle": {"type": "string"},
                    "dueDate": {"type": "string"},
                    "targetDate": {"type": "string"},
                    "busyUntil": {"type": "string"},
                    "studyMinutes": {"type": "integer"},
                    "breakMinutes": {"type": "integer"},
                    "manageable": {"type": "boolean"},
                },
                "required": ["intent", "reply", "taskTitle", "dueDate", "targetDate", "busyUntil", "studyMinutes", "breakMinutes", "manageable"],
            },
        },
    }
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent",
        data=json.dumps(request_body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": settings.gemini_api_key,
        },
        method="POST",
    )
    started_at = perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=settings.gemini_timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        record_llm_result(settings.gemini_model, "failure", perf_counter() - started_at)
        logger.warning("Gemini request returned HTTP %s", error.code)
        return None, "provider_unavailable"
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        record_llm_result(settings.gemini_model, "failure", perf_counter() - started_at)
        logger.warning("Gemini returned an invalid response body: %s", type(error).__name__)
        return None, "invalid_response"
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        record_llm_result(settings.gemini_model, "failure", perf_counter() - started_at)
        logger.warning("Gemini request failed: %s", type(error).__name__)
        return None, "provider_unavailable"
    usage = payload.get("usageMetadata") if isinstance(payload, dict) else None
    input_tokens = usage.get("promptTokenCount") if isinstance(usage, dict) else None
    output_tokens = usage.get("candidatesTokenCount") if isinstance(usage, dict) else None
    if not isinstance(input_tokens, int) or isinstance(input_tokens, bool) or input_tokens < 0:
        input_tokens = None
    if not isinstance(output_tokens, int) or isinstance(output_tokens, bool) or output_tokens < 0:
        output_tokens = None
    try:
        parts = payload["candidates"][0]["content"]["parts"]
        response_text = "".join(part["text"] for part in parts if isinstance(part.get("text"), str))
        intent = GeminiPlannerIntent.model_validate_json(response_text)
    except (KeyError, IndexError, TypeError, ValidationError, json.JSONDecodeError) as error:
        record_llm_result(
            settings.gemini_model,
            "failure",
            perf_counter() - started_at,
            input_tokens,
            output_tokens,
        )
        logger.warning("Gemini response was unusable: %s", type(error).__name__)
        return None, "invalid_response"
    record_llm_result(
        settings.gemini_model,
        "success",
        perf_counter() - started_at,
        input_tokens,
        output_tokens,
    )
    return intent, None


def match_active_tasks(user: User, db: Session, requested_title: str):
    normalized = re.sub(r"[^\w]+", " ", requested_title.casefold()).strip()
    if not normalized:
        return []
    active_tasks = db.scalars(select(Task).where(
        Task.user_id == user.id,
        Task.cleared_at.is_(None),
        Task.completed.is_(False),
    )).all()
    exact = [
        task for task in active_tasks
        if re.sub(r"[^\w]+", " ", task.title.casefold()).strip() == normalized
    ]
    if exact:
        return exact
    return [
        task for task in active_tasks
        if normalized in re.sub(r"[^\w]+", " ", task.title.casefold()).strip()
        or re.sub(r"[^\w]+", " ", task.title.casefold()).strip() in normalized
    ]


def local_deadline(day_text: str, profile: Optional[UserProfile]):
    try:
        target_day = date.fromisoformat(day_text)
    except ValueError:
        return None
    return datetime.combine(target_day, time(23, 59), tzinfo=user_timezone(profile)).astimezone(timezone.utc)


def execute_gemini_intent(
    intent: GeminiPlannerIntent,
    request: Request,
    user: User,
    db: Session,
    profile: Optional[UserProfile],
):
    if intent.intent == "CHAT":
        return intent.reply, None
    if intent.intent == "CREATE_TASK":
        title = intent.taskTitle.strip()
        if not title:
            return "What should I call this task?", None
        deadline = local_deadline(intent.dueDate, profile) if intent.dueDate else None
        if intent.dueDate and deadline is None:
            return "I couldn’t read that due date. What date should I use?", None
        created = create_task(TaskInput(title=title, deadline=deadline), request, user, db)
        due_text = f" due {date.fromisoformat(intent.dueDate).strftime('%b')} {date.fromisoformat(intent.dueDate).day}" if intent.dueDate else ""
        return f"✅ Added “{created['title']}”{due_text}.", {"type": "TASK_CREATED", "taskId": created["id"]}
    if intent.intent in {"COMPLETE_TASK", "POSTPONE_TASK"}:
        matches = match_active_tasks(user, db, intent.taskTitle)
        if len(matches) > 1:
            options = ", ".join(f"“{task.title}”" for task in matches[:3])
            return f"I found more than one matching task: {options}. Which one do you mean?", None
        if not matches:
            return "I couldn’t find an active task with that name.", None
        task = matches[0]
        if intent.intent == "COMPLETE_TASK":
            update_task(task.id, TaskUpdate(completed=True), request, user, db)
            return f"✅ Marked “{task.title}” as finished.", {"type": "TASK_COMPLETED", "taskId": task.id}
        deadline = local_deadline(intent.dueDate, profile)
        if deadline is None:
            return "What date should I move that task to?", None
        if date.fromisoformat(intent.dueDate) <= datetime.now(user_timezone(profile)).date():
            return "Please choose a future date for that task.", None
        previous_deadline = iso(task.deadline)
        task.deadline = deadline
        db.add(TaskHistory(
            task_id=task.id,
            action="POSTPONED",
            details=f"Deadline changed from {previous_deadline or 'none'} to {iso(deadline)}",
        ))
        audit(db, user.id, "POSTPONE", "TASK", task.id, request)
        db.commit()
        return f"📅 Moved “{task.title}” to {date.fromisoformat(intent.dueDate).strftime('%b')} {date.fromisoformat(intent.dueDate).day}.", {
            "type": "TASK_POSTPONED",
            "taskId": task.id,
        }
    if intent.intent == "LIST_TASKS":
        tasks = db.scalars(select(Task).where(
            Task.user_id == user.id,
            Task.completed.is_(False),
            Task.cleared_at.is_(None),
        ).order_by(Task.deadline.asc(), Task.created_at.asc()).limit(8)).all()
        if not tasks:
            return "You’re all clear — there are no tasks to do right now. 🌱", None
        return "Here are your tasks to do:\n" + "\n".join(f"• {task.title}" for task in tasks), None
    if intent.intent == "PLAN_DAY":
        target = intent.targetDate or datetime.now(user_timezone(profile)).date().isoformat()
        created_study_task = None
        if intent.studyMinutes:
            created_study_task = create_task(
                TaskInput(
                    title="Study session",
                    category="ACADEMIC",
                    estimatedMinutes=intent.studyMinutes,
                ),
                request,
                user,
                db,
            )
        plan = get_planner(
            target,
            refresh=True,
            busy_until=intent.busyUntil or None,
            break_minutes=intent.breakMinutes,
            manageable=intent.manageable,
            user=user,
            db=db,
        )
        count = len(plan["blocks"])
        return f"📅 I updated today’s plan with {count} scheduled activities. Open Daily Plan to review the times.", {
            "type": "PLAN_GENERATED",
            "planId": plan["id"],
            "taskId": created_study_task["id"] if created_study_task else None,
        }
    if intent.intent == "PRODUCTIVITY_SUMMARY":
        summary = analytics(user=user, db=db)
        return (
            f"This week, you finished {summary['completedTasks']} tasks and focused for "
            f"{summary['weekHours']} hours. You’ve completed {summary['sessionCount']} focus sessions."
        ), None
    return "I couldn’t understand that request. Please try saying it another way.", None


def deterministic_chat_reply(
    message: str,
    user: User,
    db: Session,
    request: Request,
    profile: Optional[UserProfile] = None,
):
    lower = message.lower()
    action = None
    create_match = re.search(
        r"\b(?:add|create)\b\s+(?:a\s+|an\s+|the\s+)?(?:task\s+(?:to\s+)?)?(.+?)\b(?:tomorrow|today|by|on|due)\b(.*)",
        lower,
    )
    if create_match:
        title = re.sub(r"^(?:a |an |the )?task (?:to )?", "", create_match.group(1).strip(" ,")).strip()
        deadline = None
        now = datetime.now(timezone.utc)
        if "tomorrow" in lower:
            deadline = (now + timedelta(days=1)).replace(hour=23, minute=59, second=0, microsecond=0)
        elif "today" in lower:
            deadline = now.replace(hour=23, minute=59, second=0, microsecond=0)
        else:
            month_match = re.search(
                r"(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2})(?:,\s*(\d{4}))?",
                lower,
            )
            if month_match:
                month = {
                    "january": 1, "february": 2, "march": 3, "april": 4,
                    "may": 5, "june": 6, "july": 7, "august": 8,
                    "september": 9, "october": 10, "november": 11,
                    "december": 12,
                }[month_match.group(1)]
                year = int(month_match.group(3)) if month_match.group(3) else now.year
                try:
                    deadline = datetime(year, month, int(month_match.group(2)), 23, 59, tzinfo=timezone.utc)
                except ValueError:
                    deadline = None
        if not title:
            return "What should I call this task?", None
        if deadline is None:
            return "What due date should I use for that task?", None
        created = create_task(TaskInput(title=title[:200], deadline=deadline), request, user, db)
        return f"✅ Created “{created['title']}” due {deadline.strftime('%b')} {deadline.day}.", {
            "type": "TASK_CREATED",
            "taskId": created["id"],
        }
    if "complete " in lower or "completed " in lower or ("mark " in lower and "complete" in lower):
        title_hint = re.sub(r"^(?:i\s+)?(?:completed?|complete|mark)\s+(?:my\s+|the\s+|a\s+)?", "", lower).strip(" .")
        matches = match_active_tasks(user, db, title_hint)
        if len(matches) == 1:
            task = matches[0]
            update_task(task.id, TaskUpdate(completed=True), request, user, db)
            return f"✅ Marked “{task.title}” as completed.", {"type": "TASK_COMPLETED", "taskId": task.id}
        if len(matches) > 1:
            return "I found several matching tasks. Please include a little more of the task name.", None
        return "I couldn’t find an active task matching that title.", None
    if "pending task" in lower or "what should i do today" in lower or "show my task" in lower:
        tasks = db.scalars(select(Task).where(
            Task.user_id == user.id,
            Task.completed.is_(False),
            Task.cleared_at.is_(None),
        ).order_by(Task.deadline.asc()).limit(8)).all()
        if tasks:
            return "Here are your tasks to do:\n" + "\n".join(f"• {task.title}" for task in tasks), None
        return "You’re all clear — there are no tasks to do right now. 🌱", None
    if "schedule" in lower or "plan" in lower:
        local_today = datetime.now(user_timezone(profile)).date()
        target_date = local_today
        if "tomorrow" in lower:
            target_date += timedelta(days=1)
        busy_until = None
        busy_match = re.search(r"busy until\s+(?:(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?)", lower)
        if busy_match:
            hour = int(busy_match.group(1))
            minute = int(busy_match.group(2) or "0")
            meridiem = busy_match.group(3)
            if meridiem == "pm" and hour < 12:
                hour += 12
            elif meridiem == "am" and hour == 12:
                hour = 0
            busy_until = f"{hour:02d}:{minute:02d}"
        break_minutes = 15 if "more breaks" in lower or "more break" in lower else 10
        manageable = "overloaded" in lower or "manageable" in lower or "more manageable" in lower
        study_minutes = 0
        study_match = re.search(r"(?:([0-9]+(?:\.[0-9]+)?)\s*(?:hours?|hrs?)|three hours|2 hours|one hour)", lower)
        if study_match:
            if "three" in lower:
                study_minutes = 180
            elif "one" in lower:
                study_minutes = 60
            else:
                study_minutes = int(float(study_match.group(1)) * 60)
        created_study_task = None
        if study_minutes:
            created_study_task = create_task(
                TaskInput(title="Study session", category="ACADEMIC", estimatedMinutes=study_minutes),
                request,
                user,
                db,
            )
        plan = get_planner(
            target_date.isoformat(),
            refresh=True,
            busy_until=busy_until,
            break_minutes=break_minutes,
            manageable=manageable,
            user=user,
            db=db,
        )
        count = len(plan["blocks"])
        return f"📅 I updated the plan for {target_date.strftime('%b')} {target_date.day} with {count} scheduled activities.", {
            "type": "PLAN_GENERATED",
            "planId": plan["id"],
            "taskId": created_study_task["id"] if created_study_task else None,
        }
    if "overwhelmed" in lower or "stressed" in lower:
        return "Try choosing your three most important tasks and leaving time for a real break.", None
    primary_role, additional_roles = profile_roles(profile)
    role_names = [
        ROLE_LABELS[role]
        for role in [primary_role, *additional_roles]
    ]
    return f"Built-in help is on. I can add or finish tasks and help plan your {', '.join(role_names).lower()} responsibilities.", None


@app.post("/api/ai/chat")
def ai_chat(input: ChatInput, request: Request, user: User = Depends(current_user), db: Session = Depends(db_session)):
    conversation = None
    if input.conversationId:
        conversation = db.scalar(select(AIConversation).where(AIConversation.id == input.conversationId, AIConversation.user_id == user.id))
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
    if conversation is None:
        conversation = AIConversation(user_id=user.id)
        db.add(conversation)
        db.flush()
    db.add(AIMessage(conversation_id=conversation.id, role="USER", content=input.message))
    db.flush()
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    recent_messages = db.scalars(
        select(AIMessage)
        .where(AIMessage.conversation_id == conversation.id)
        .order_by(AIMessage.created_at.desc())
        .limit(12)
    ).all()
    intent, fallback_reason = request_gemini_intent(
        list(reversed(recent_messages)),
        datetime.now(user_timezone(profile)).date(),
        profile,
    )
    if intent is not None:
        answer, action = execute_gemini_intent(intent, request, user, db, profile)
    else:
        answer, action = deterministic_chat_reply(input.message, user, db, request, profile)
    db.add(AIMessage(conversation_id=conversation.id, role="ASSISTANT", content=answer))
    db.commit()
    return {
        "conversationId": conversation.id,
        "reply": answer,
        "action": action,
        "fallback": intent is None,
        "fallbackReason": fallback_reason,
        "provider": "gemini" if intent is not None else "builtin",
        "model": settings.gemini_model if intent is not None else None,
    }


@app.get("/api/dashboard")
def dashboard(user: User = Depends(current_user), db: Session = Depends(db_session)):
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    primary_role, additional_roles = profile_roles(profile)
    role_keys = [primary_role, *additional_roles]
    role_names = [
        ROLE_LABELS[role]
        for role in role_keys
    ]
    user_tz = user_timezone(profile)
    now = datetime.now(user_tz)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    rest_days = json.loads(profile.rest_days) if profile and profile.rest_days else []
    tasks = db.scalars(select(Task).where(
        Task.user_id == user.id,
        Task.cleared_at.is_(None),
    ).order_by(Task.completed.asc(), Task.deadline.asc())).all()
    exam_preparation_enabled = exam_preparation_is_enabled(profile)
    upcoming_exams = [
        exam for exam in db.scalars(select(Exam).where(Exam.user_id == user.id)).all()
        if exam.exam_date and aware(exam.exam_date).astimezone(user_tz).date() >= now.date()
    ] if exam_preparation_enabled else []
    upcoming_exams.sort(key=lambda exam: aware(exam.exam_date).astimezone(user_tz))
    plan = db.scalar(select(SchedulePlan).where(SchedulePlan.user_id == user.id, SchedulePlan.date == day_start))
    blocks = db.scalars(select(ScheduleBlock).where(ScheduleBlock.plan_id == plan.id).order_by(ScheduleBlock.start_at)).all() if plan else []
    active_task_ids = {task.id for task in tasks}
    blocks = [
        block for block in blocks
        if (block.type == "STUDY_SESSION" and exam_preparation_enabled)
        or block.task_id is None
        or block.task_id in active_task_ids
    ]
    timeline = []
    for block in blocks:
        timeline.append({"id": block.id, "title": block.title, "startAt": iso(block.start_at), "endAt": iso(block.end_at), "type": block.type, "taskId": block.task_id})
    scheduled_task_ids = set()
    for block in blocks:
        if block.type == "TASK" and block.task_id:
            scheduled_task_ids.add(block.task_id)
    unscheduled_tasks = [
        task_dict(task, db)
        for task in tasks
        if not task.completed and task.id not in scheduled_task_ids
    ]
    timeline.sort(key=lambda item: aware(datetime.fromisoformat(item["startAt"].replace("Z", "+00:00"))))
    goals = db.scalars(select(Goal).where(Goal.user_id == user.id)).all()
    habits = db.scalars(select(Habit).where(Habit.user_id == user.id)).all()
    focus_total = sum((session.actual_minutes for session in db.scalars(select(FocusSession).where(
        FocusSession.user_id == user.id,
        FocusSession.started_at >= day_start,
        FocusSession.started_at <= day_end,
        FocusSession.status != "RUNNING",
    )).all()), 0)
    mood = db.scalar(select(MoodEntry).where(MoodEntry.user_id == user.id).order_by(MoodEntry.created_at.desc()))
    pending = [task_dict(task, db) for task in tasks if not task.completed]
    completed_today = sum(1 for task in tasks if task.completed_at and day_start <= aware(task.completed_at) <= day_end)
    streak_rows = db.scalars(select(DailyStreak).where(DailyStreak.user_id == user.id).order_by(DailyStreak.date.desc())).all()
    current_streak, longest = streak_totals(streak_rows, now, user_tz, rest_days)
    today_row = next((row for row in streak_rows if aware(row.date).astimezone(user_tz).date() == now.date()), None)
    weekly_consistency = sum(
        1 for row in streak_rows
        if row.completed and now.date() - timedelta(days=6) <= aware(row.date).astimezone(user_tz).date() <= now.date()
    )
    milestone = next((value for value in (7, 30, 100) if current_streak < value), 100)
    if current_streak >= 100:
        milestone = current_streak
    motivational = "Every small step counts! 🌱"
    if current_streak >= 30:
        motivational = "Consistency champion — amazing discipline! 🏆"
    elif current_streak >= 7:
        motivational = "Your streak is growing! Keep the momentum! 🔥"
    elif completed_today:
        motivational = "You've completed another task! Amazing work! 🎉"
    points = sum(row.points for row in db.scalars(select(PointTransaction).where(PointTransaction.user_id == user.id)).all())
    role_categories = {
        category
        for role in role_keys
        for category in ROLE_TASK_CATEGORIES.get(role, set())
    }
    role_tasks = [task for task in pending if (task["category"] or "").strip().upper() in role_categories]
    other_tasks = [task for task in pending if (task["category"] or "").strip().upper() not in role_categories]
    important_tasks = [*role_tasks, *other_tasks][:5]
    today_tasks = [task_dict(task, db) for task in tasks if not task.cleared_at and (
        (task.start_date and aware(task.start_date).astimezone(user_tz).date() == now.date())
        or (task.deadline and aware(task.deadline).astimezone(user_tz).date() == now.date())
        or task.id in scheduled_task_ids
    )]
    today_completed = sum(1 for task in today_tasks if task["completed"])
    today_pending = len(today_tasks) - today_completed
    postponement_rows = db.execute(select(
        Task.id,
        Task.title,
        Task.category,
        func.count(TaskHistory.id),
    ).join(TaskHistory, TaskHistory.task_id == Task.id).where(
        Task.user_id == user.id,
        Task.cleared_at.is_(None),
        TaskHistory.action == "POSTPONED",
        TaskHistory.created_at >= now - timedelta(days=90),
    ).group_by(Task.id, Task.title, Task.category).having(
        func.count(TaskHistory.id) >= 2,
    ).order_by(func.count(TaskHistory.id).desc())).all()
    role_recommendations = []
    pending_tasks = [task for task in tasks if not task.completed]
    for role, role_name in zip(role_keys, role_names):
        matching_categories = ROLE_TASK_CATEGORIES.get(role, set())
        activity = {
            "STUDENT": "study",
            "WORKING_PROFESSIONAL": "work",
            "HOMEMAKER": "home and family",
            "OTHER": "personal",
        }.get(role, "personal")
        role_task_count = sum(1 for task in pending_tasks if (task.category or "").strip().upper() in matching_categories)
        postponed_for_role = next((
            (title, count) for _, title, category, count in postponement_rows
            if (category or "").strip().upper() in matching_categories
        ), None)
        if postponed_for_role:
            title, move_count = postponed_for_role
            recommendation_title = f"Make {activity} easier"
            message = f"You moved “{title}” {move_count} times in the last 90 days. Try breaking it into a smaller first step."
        elif role == "STUDENT" and upcoming_exams:
            next_exam = upcoming_exams[0]
            days_to_exam = (aware(next_exam.exam_date).astimezone(user_tz).date() - now.date()).days
            recommendation_title = role_name
            message = f"{next_exam.name} is in {days_to_exam} days. You have {role_task_count} open study tasks."
        elif role_task_count:
            recommendation_title = role_name
            message = f"You have {role_task_count} open {activity} tasks in your plan."
        else:
            recommendation_title = role_name
            message = "Add a task or regular routine for this part of your day when you need one."
        role_recommendations.append({"title": recommendation_title, "message": message})
    return {
        "date": iso(now),
        "profileRoles": {
            "primary": primary_role,
            "additional": additional_roles,
            "names": role_names,
        },
        "upcomingExams": [{
            "id": exam.id,
            "name": exam.name,
            "year": exam.year,
            "stream": exam.stream,
            "examDate": iso(exam.exam_date),
        } for exam in upcoming_exams[:3]],
        "tasks": [task_dict(task, db) for task in tasks],
        "schedule": timeline,
        "unscheduledTasks": unscheduled_tasks,
        "dailyOverview": {
            "totalTasks": len(today_tasks),
            "completedTasks": today_completed,
            "pendingTasks": today_pending,
            "progress": round(today_completed * 100 / len(today_tasks), 1) if today_tasks else 0,
        },
        "productivity": {
            "streak": current_streak,
            "points": points,
            "focusMinutes": focus_total,
            "goalProgress": round(sum(g.progress for g in goals) / len(goals), 1) if goals else 0,
        },
        "streak": {
            "current": current_streak,
            "longest": longest,
            "weeklyConsistency": weekly_consistency,
            "todayProgress": today_row.activity_count if today_row else 0,
            "dailyTarget": today_row.target if today_row else 3,
            "nextMilestone": milestone,
            "progressToMilestone": min(100, round(current_streak * 100 / milestone)) if milestone else 100,
            "message": motivational,
        },
        "importantTasks": important_tasks,
        "pendingTasks": len(pending),
        "completedToday": completed_today,
        "goals": [{"id": g.id, "title": g.title, "progress": g.progress, "status": g.status} for g in goals],
        "habits": [{
            "id": h.id,
            "title": h.title,
            "records": [{"id": r.id, "date": iso(r.date), "completed": r.completed} for r in db.scalars(select(HabitRecord).where(HabitRecord.habit_id == h.id)).all()],
        } for h in habits],
        "focusMinutes": focus_total,
        "mood": {"mood": mood.mood, "energy": mood.energy, "note": mood.note} if mood else None,
        "recommendations": role_recommendations or [{
            "title": "Daily review",
            "message": "Review deadlines and mark completed work before planning tomorrow.",
        }],
    }


@app.get("/api/analytics")
def analytics(user: User = Depends(current_user), db: Session = Depends(db_session)):
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = now - timedelta(days=7)
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    completed = sum(1 for task in db.scalars(select(Task).where(
        Task.user_id == user.id,
        Task.completed.is_(True),
        Task.completed_at >= week,
    )).all())
    sessions = db.scalars(select(FocusSession).where(
        FocusSession.user_id == user.id,
        FocusSession.status != "RUNNING",
    ).order_by(FocusSession.started_at.desc())).all()
    today_minutes = sum(s.actual_minutes for s in sessions if aware(s.started_at) >= today)
    week_minutes = sum(s.actual_minutes for s in sessions if aware(s.started_at) >= week)
    month_minutes = sum(s.actual_minutes for s in sessions if aware(s.started_at) >= month)
    counted = [s for s in sessions if s.actual_minutes > 0]
    average = round(sum(s.actual_minutes for s in counted) / len(counted), 1) if counted else 0
    trend = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        day_end = day + timedelta(days=1)
        minutes = sum(s.actual_minutes for s in counted if day <= aware(s.started_at) < day_end)
        trend.append({"date": day.date().isoformat(), "minutes": minutes})
    postponement_rows = db.execute(select(
        TaskHistory.task_id,
        Task.title,
        func.count(TaskHistory.id),
    ).join(Task, Task.id == TaskHistory.task_id).where(
        Task.user_id == user.id,
        TaskHistory.action == "POSTPONED",
        TaskHistory.created_at >= now - timedelta(days=90),
    ).group_by(TaskHistory.task_id, Task.title).having(
        func.count(TaskHistory.id) >= 2,
    ).order_by(func.count(TaskHistory.id).desc())).all()
    return {
        "period": "7d",
        "completedTasks": completed,
        "focusMinutes": week_minutes,
        "todayMinutes": today_minutes,
        "weekHours": round(week_minutes / 60, 2),
        "monthMinutes": month_minutes,
        "sessionCount": len(counted),
        "averageMinutes": average,
        "trend": trend,
        "postponementInsights": [{
            "taskId": task_id,
            "title": title,
            "count": count,
            "message": f"You moved this task {count} times in the last 90 days. Try breaking it into a smaller first step or choosing a date with more time.",
        } for task_id, title, count in postponement_rows],
    }


@app.get("/api/journey")
def productivity_journey(user: User = Depends(current_user), db: Session = Depends(db_session)):
    profile = db.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    user_tz = user_timezone(profile)
    now = datetime.now(user_tz)
    local_day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start = local_day_start.astimezone(timezone.utc)
    day_end = day_start + timedelta(days=1)
    rest_days = json.loads(profile.rest_days) if profile and profile.rest_days else []
    weekday = now.strftime("%A")
    completed_today = db.scalars(select(Task).where(
        Task.user_id == user.id,
        Task.completed.is_(True),
        Task.completed_at >= day_start,
        Task.completed_at < day_end,
    )).all()
    target = profile.daily_task_target or 3 if profile else 3
    streak_rows = db.scalars(select(DailyStreak).where(DailyStreak.user_id == user.id).order_by(DailyStreak.date.desc())).all()
    current, longest = streak_totals(streak_rows, now, user_tz, rest_days)
    points = sum(row.points for row in db.scalars(select(PointTransaction).where(PointTransaction.user_id == user.id)).all())
    badge_catalog = [
        {"code": "FIRST_VICTORY", "title": "First Victory", "emoji": "🥇", "description": "Complete your first task"},
        {"code": "SEVEN_DAY_FIRE", "title": "7-Day Fire", "emoji": "🔥", "description": "Maintain a 7-day streak"},
        {"code": "GOAL_CRUSHER", "title": "Goal Crusher", "emoji": "🎯", "description": "Complete a goal"},
        {"code": "PERFECT_WEEK", "title": "Perfect Week", "emoji": "🌟", "description": "Meet targets all week"},
        {"code": "FOCUS_MASTER", "title": "Focus Master", "emoji": "🧠", "description": "Complete 10 focus sessions"},
        {"code": "EARLY_BIRD", "title": "Early Bird", "emoji": "🌅", "description": "Complete a task before 9 AM"},
        {"code": "CONSISTENCY_CHAMPION", "title": "Consistency Champion", "emoji": "🏆", "description": "Reach a 30-day streak"},
    ]
    earned_codes = set()
    for achievement in db.scalars(select(Achievement)).all():
        if db.scalar(select(UserAchievement).where(UserAchievement.user_id == user.id, UserAchievement.achievement_id == achievement.id)):
            earned_codes.add(achievement.code)
    if completed_today:
        earned_codes.add("FIRST_VICTORY")
    if current >= 7:
        earned_codes.add("SEVEN_DAY_FIRE")
    if current >= 30:
        earned_codes.add("CONSISTENCY_CHAMPION")
    badges = [{**badge, "earned": badge["code"] in earned_codes} for badge in badge_catalog]
    for milestone in [3, 7, 15, 30, 100]:
        if current >= milestone:
            create_notification(
                db, user.id, "Streak milestone reached",
                f"🔥 You maintained a {milestone}-day streak.",
                "ACHIEVEMENT", f"streak-milestone:{milestone}",
                "JOURNEY", None, "/journey", "🔥", "Open achievements",
            )
    for badge in badge_catalog:
        if badge["code"] in earned_codes:
            create_notification(
                db, user.id, "Achievement earned",
                f"{badge['emoji']} You earned {badge['title']}.",
                "ACHIEVEMENT", f"achievement:{badge['code']}",
                "ACHIEVEMENT", badge["code"], "/journey", badge["emoji"], "Open achievements",
            )
    db.commit()
    return {
        "points": points,
        "currentStreak": current,
        "longestStreak": max(current, longest),
        "dailyTarget": target,
        "todayProgress": min(len(completed_today), target),
        "restDay": weekday in rest_days,
        "badges": badges,
        "nextMilestone": next((n for n in [3, 7, 15, 30, 100] if n > current), None),
        "message": "You're making progress! 💪" if current else "One task at a time. You've got this! 🚀",
    }

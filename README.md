# Liflow

A React and FastAPI planner using SQLAlchemy and SQLite for local development.

## Local setup

1. Install dependencies: `npm install`
2. Install Python dependencies: `py -m pip install -r packages/api/requirements.txt`
3. Copy `packages/api/.env.example` to `packages/api/.env`
4. The SQLite database and tables are initialized automatically at startup
5. Start both applications: `npm run dev`
6. Open `http://localhost:5173`

## Services

- Frontend: `http://localhost:5173`
- API: `http://localhost:4000`
- API documentation: `http://localhost:4000/docs`

## Active architecture

The current npm scripts start the React/Vite frontend and the Python/FastAPI service in `packages/api/app.py`. The API uses SQLAlchemy and SQLite by default. `packages/api/src/index.ts` is a legacy Express/Prisma implementation and is not started by the current scripts.

## Role-aware planning

New accounts can choose one primary role and optional additional roles from exactly four choices: Student, Working Professional, Homemaker, and Other. Existing unsupported saved roles are migrated safely to Other while preserving role details and routines. Custom role names are no longer accepted.

Tasks remain one user-owned list for every role. The task form includes education, work, business, household, health, personal, finance, hobbies, family, fitness, and other areas, and accepts a custom area name. Profile routines can be assigned to selected weekdays and roles; the daily planner treats active routines as commitments, schedules tasks around them, and gives extra priority to task areas related to the user's roles. Saved exam-study sessions also appear in Daily and Weekly Plan as linked schedule blocks, ahead of tasks, and their completion state is kept in sync. Changing roles does not split, delete, or reassign existing tasks, goals, or saved commitments.

The core scheduler combines role relevance, deadline urgency, priority, duration, and recorded postponements. It splits long tasks into sessions, adds explicit breaks, schedules active goal milestones, respects wake/sleep/profile availability, and reports unscheduled tasks and reasons. Weekly planning distributes tasks across the seven-day period rather than repeating the same tasks every day. The floating assistant can execute deterministic plan requests even when Gemini is unavailable.

The dedicated Day Planner page is proposal-first. It retrieves real profile/tasks/goals/commitments, prepares a reviewable schedule, accepts natural-language changes, supports individual activity edit/remove actions, and requires confirmation before saving the plan. Confirmed plans synchronize to Dashboard, Daily Plan, Weekly Plan, and Calendar. The old floating chatbot has been removed.

## Registration, focus timer, and exam preferences

Registration asks only for full name, email, password, and primary role. Optional age, routines, goals/interests, availability, break preferences, reminders, and role-specific details are saved later from My Profile. Completed registration opens the personalized dashboard.

The Focus page accepts custom hours and minutes. A focus session is stored server-side with its target timestamp and pause state, so remaining time is calculated from timestamps and survives navigation, refresh, or time away. The backend finalizes expired sessions and calculates actual elapsed time for interrupted sessions.

Exam preparation is enabled automatically when any selected role is Student and hidden by default for other roles. There is no separate visibility setting. Hiding the feature does not delete exam plans, topics, progress, or sessions; it only hides exam-related navigation, reminders, dashboard items, planner blocks, and suggestions where the role applies.

## Notification center and profile design

The notification icon opens a database-backed center with category filters, unread counts, pagination, mark-read, mark-all, delete, clear-all, and relevant page links. Notifications are generated from real task, goal, focus, planner, streak, achievement, and weekly productivity events. Quiet hours and reminder preferences are respected. Browser alerts are optional and are requested only after the user chooses to enable them; email delivery is not configured.

My Profile now uses a polished header with initials, role summary, completion percentage, suggestions, and distinct cards for personal information, roles, routines, goals/interests, planning, and notifications.

## AI assistant

The backend can call Google's Gemini Developer API through `POST /v1beta/models/{model}:generateContent`. Set `GEMINI_API_KEY` in the backend environment to enable it. `GEMINI_MODEL` defaults to `gemini-3.5-flash-lite`, and `GEMINI_TIMEOUT_SECONDS` defaults to 12. Model output is schema-validated before the backend can perform a supported task action. The API key is sent only from the backend; the frontend never receives it.

When Gemini is not configured or cannot return a valid response, the assistant uses its built-in task help and reports that it is doing so. The provider receives the user's current chat, up to 12 messages from that conversation, selected role names, preferred productive time, and available hours for intent parsing and response generation. Free-form profile details and routine titles are not sent as role context. Do not send sensitive information in chat unless you accept that it will be processed by Google when the provider is enabled.

The selected model and endpoint are listed in Google's [model selection documentation](https://ai.google.dev/gemini-api/docs/choosing-a-model) and [GenerateContent API reference](https://ai.google.dev/api/generate-content).

The floating chatbot performs validated task creation and completion actions, maintains a backend conversation, shows loading/error states, and supports browser speech recognition on compatible browsers. It is also configured to use text-to-speech when voice responses are enabled.

The interface is presented as Liflow: an ivory editorial workspace with midnight navigation, warm lavender, terracotta, sage, and gold accents. Weekly and calendar views are backed by existing task, commitment, and planner APIs.

## Database updates

FastAPI uses SQLAlchemy and SQLite. New tables are created at startup. Existing SQLite installations receive additive missing-column migrations for profile types, multiple roles and routines, task clearing, goal completion, focus status, and exam year fields; existing task, goal, and commitment records are not rewritten.

See [FEATURE_CHECKLIST.md](./FEATURE_CHECKLIST.md) for the audited completion status and known gaps. The current automated suite verifies selected API behavior; it does not yet cover every acceptance criterion in the master implementation prompt.

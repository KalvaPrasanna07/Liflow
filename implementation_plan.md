# Implementation Plan and Current State

## Architecture confirmed during audit

- `npm run dev` starts the Vite frontend and `packages/api/app.py` through Uvicorn.
- The active API is Python/FastAPI with SQLAlchemy and SQLite by default.
- `packages/api/src/index.ts` and the Prisma files are a legacy implementation and are not launched by the current npm scripts.
- The existing dashboard and navigation are retained; this plan focuses on completing missing behavior rather than redesigning them.

## Role-aware planner implementation plan

1. Extend the existing user profile additively with a primary role, additional roles, custom role name, role details, responsibilities, and recurring routine records. Keep legacy `userType` values readable and preserve all current tasks and goals.
2. Expand registration and profile editing with role choices and conditional questions; allow multiple roles and role-specific regular routines without changing the existing page design.
3. Use those saved roles and routines in the existing unified daily schedule; keep task and commitment ownership and APIs unchanged, and expose role-aware real-data summaries in the existing dashboard layout.
4. Pass only relevant saved role/profile context to the AI intent parser and tailor built-in help without weakening backend confirmation of actions.
5. Add role-validation, backward-compatibility, schedule, dashboard, and task-preservation tests; update the feature checklist and README to distinguish verified behavior from untested acceptance items.

## Completed in this work unit

- Simplified role support to exactly Student, Working Professional, Homemaker, and Other.
- Added startup migration for unsupported saved roles, role details, and routines; unsupported roles become Other without deleting records.
- Removed custom role names and unsupported role options from registration/profile UI and backend validation.
- Updated dashboard, scheduling, AI role context, and Exam Preparation visibility for the four-role model.
- Replaced the floating chatbot UI with a dedicated Day Planner sidebar page.
- Added proposal-first scheduling: automatic proposal generation, natural-language request changes, individual block editing/removal, regeneration, and confirm/keep-editing actions.
- Added persisted ScheduleProposal records with proposed blocks, unscheduled lists, explanation, confirmation timestamp, and confirmed schedule creation.
- Added dashboard, Daily Plan, Weekly Plan, and calendar synchronization from confirmed schedules.
- Added calendar API for confirmed plan blocks and removed the floating chatbot component.

- Completed the deterministic scheduling engine: profile hours, role routines, commitments, deadlines, priority, postponement history, explicit breaks, task splitting, goal milestones, unscheduled reasons, and available-time limits.
- Added a backend weekly planner that distributes tasks across seven days and prevents duplicate weekly task appearances.
- Added real task completion and schedule preview controls to Daily Plan; completed tasks are removed from active schedule views.
- Added schedule-aware natural-language fallback: "plan my day", "busy until", "overloaded", and "more breaks" now execute backend planning.
- Extended Gemini intent parsing for target date, busy-until time, break preference, and manageable-day requests.
- Fixed Dashboard to display the saved schedule only, avoiding duplicated synthesized task entries.
- Added fixed commitment update/delete APIs and scheduler support for break/goal blocks in proposal acceptance.
- Simplified registration to full name, email, password, and required primary role; additional details are now profile-only.
- Added profile-level daily task targets and break preferences, and made exam-tab visibility role-derived without a manual override.
- Added editable/deletable exam subjects, topics, subtopics, status values, and preferred order persistence.
- Added a server-side Gemini `generateContent` integration with configurable model and timeout.
- Added database-backed notification categories, references, page links, per-user dedupe, pagination, unread count, read-all, delete, and clear-all actions.
- Added real task, goal, focus, planner, daily-target, streak, achievement, and weekly-summary notification events with quiet-hours/preferences respected.
- Added the notification center UI with filters, relevant navigation, browser permission control, and clear-all confirmation.
- Redesigned the Profile page with an avatar header, role summary, completion percentage, suggestions, section icons, Edit controls, and distinct personal/routine/goal/notification cards.
- Added structured intent validation and explicit built-in fallback states.
- Routed supported task create/complete/postpone actions through authenticated, user-scoped backend operations; ambiguous task matches do not execute.
- Added actual task-list, daily-plan, and weekly-productivity responses using existing database-backed services.
- Added provider, fallback, malformed-response, action, and conversation-history tests.
- Made daily scheduling use profile wake/sleep hours, preferred work periods, and the configured daily free-hour limit while avoiding fixed commitments.
- Added clear reasons for tasks that cannot be planned and displayed those reasons in the Daily Plan.
- Added regression tests for free-hour limits, preferred start times, fixed-commitment conflicts, and unscheduled-task reasons.
- Replaced the adapt stub with a persisted same-day move preview, conflict/stale-plan checks, and explicit accept/reject actions; accepted schedules remain saved.
- Added the preview controls to Daily Plan and regression coverage for preview, acceptance, and rejection.
- Added time-zone-aware, deduplicated in-app deadline reminders for tasks, exams, and goal steps, with quiet hours editable in the profile.
- Added isolated API coverage for quiet-hour suppression and repeat reads, plus task/exam/milestone reminders.
- Added user-scoped, 90-day postponement counts and explainable suggestions to the Analytics API and Focus Summary.
- Added regression coverage for repeated postponements, old history exclusion, and cross-user isolation.
- Added GATE 2026 extraction from the official paper list and PDF syllabi, including shared General Aptitude topics; imports are versioned, idempotent, and preserve existing topic progress.
- Confirmed the live official GATE CS and General Aptitude PDFs can be parsed, then covered source selection/import behavior with mocked API tests.
- Added exam-date-aware study sessions from saved topics, respecting the profile timezone and rest days; completed sessions persist when pending sessions are regenerated.
- Added an Exams-page study-plan form, dated session list, completion actions, and clear states for missing dates or topics.
- Added API coverage for study distribution, revision topics, rest days, regeneration without duplicate sessions, completion persistence, and cross-user access.
- Added additive profile storage for a primary role, multiple additional roles, custom role name, responsibilities, role-specific details, and weekday-based routines while preserving legacy `userType` values.
- Expanded registration and profile editing for all nine requested role types, optional role-specific questions, multiple roles, custom task categories, and editable recurring routines.
- Made routines active only on their selected days/roles, added role-relevant task-category priority, and retained one combined task list and daily schedule.
- Added saved exam-study sessions to the shared daily schedule before tasks, persisted their planner blocks, and kept completion state in sync with Exam Preparation; Weekly Plan uses the same schedule data.
- Made the existing dashboard headings and recommendations reflect selected roles, upcoming exams, task categories, and verified 90-day postponement history.
- Added selected role and broad availability context to Gemini; free-form profile details and routine titles remain out of the provider request.
- Added regressions for all primary roles, multiple-role creation/switching, legacy student aliases, routines, custom categories, role-specific dashboard history, and AI context minimization.
- Documented the verified state and remaining acceptance gaps in `FEATURE_CHECKLIST.md`.

The Gemini integration is tested with mocked HTTP responses. No live API request was made, so credentials, quota, and current network access remain unverified.

## Remaining work, in priority order

1. Extend scheduling with weekday-specific free-hour limits and configurable break blocks; task splitting remains unsupported.
2. Extend verified syllabus extraction beyond GATE 2026 where official formats are supported; CAT/UPSC/GRE currently expose official source reachability only.
3. Add scheduled/background reminder delivery and browser notifications; current in-app notices are generated when requested.
4. Expand behavior insights and add an explainable preference loop with user feedback; broaden AI task-update and study-planning actions.
5. Complete authenticated browser walkthroughs, responsive checks, and broader cross-user tests for every role; external calendar OAuth and PWA work still need credentials/targets.

Do not mark a feature complete until its backend behavior, UI integration, persistence, tests, and manual verification are all confirmed. See `FEATURE_CHECKLIST.md` for the itemized audit.

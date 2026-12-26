import { Fragment, useEffect, useRef, useState } from "react";
import type { CSSProperties, ChangeEvent, FormEvent } from "react";
import { NavLink, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  LayoutDashboard, CheckSquare, CalendarDays, CalendarCheck2, Sparkles, Target, Repeat2,
  Timer, BarChart3, GraduationCap, UserRound, Bell, Menu, Plus, X, LogOut, Trophy
} from "lucide-react";

const apiUrl = import.meta.env.PROD
  ? "https://liflow-api-byyo.onrender.com/api"
  : import.meta.env.VITE_API_URL || "/api";
type User = { id: string; name: string; email: string };

let refreshInFlight: Promise<string | null> | null = null;

async function refreshAccessToken() {
  const refreshToken = localStorage.getItem("planner_refresh");
  if (!refreshToken) return null;
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      const response = await fetch(`${apiUrl}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refreshToken })
      });
      if (response.status === 401) return null;
      if (!response.ok) throw new Error("We couldn’t refresh your sign-in. Please try again.");
      const data = await response.json();
      if (typeof data.accessToken !== "string") throw new Error("The sign-in response was incomplete.");
      localStorage.setItem("planner_access", data.accessToken);
      return data.accessToken;
    })().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

async function api(path: string, options: RequestInit = {}) {
  const request = (token: string | null) => fetch(`${apiUrl}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}), ...options.headers }
  });
  let response = await request(localStorage.getItem("planner_access"));
  if (response.status === 401 && path !== "/auth/login" && path !== "/auth/register" && path !== "/auth/refresh" && path !== "/auth/logout") {
    const token = await refreshAccessToken();
    if (token) response = await request(token);
    if (!token || response.status === 401) {
      localStorage.removeItem("planner_access");
      localStorage.removeItem("planner_refresh");
      localStorage.removeItem("planner_user");
      window.dispatchEvent(new Event("planner:unauthorized"));
    }
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({ error: "Request failed" }));
    throw new Error(body.error || "Request failed");
  }
  if (response.status === 204) return null;
  return response.json();
}

function useAuth() {
  const [user, setUser] = useState<User | null>(() => {
    const value = localStorage.getItem("planner_user");
    return value ? JSON.parse(value) : null;
  });
  const logout = () => {
    api("/auth/logout", { method: "POST" }).catch(() => {});
    localStorage.removeItem("planner_access");
    localStorage.removeItem("planner_refresh");
    localStorage.removeItem("planner_user");
    setUser(null);
  };
  return { user, setUser, logout };
}

type NotificationItem = {
  id:string;
  title:string;
  message:string;
  category:string;
  referenceType?:string|null;
  referenceId?:string|null;
  link?:string|null;
  icon?:string|null;
  action?:string|null;
  read:boolean;
  createdAt:string;
};

function NotificationCenter() {
  const [open,setOpen]=useState(false);
  const [filter,setFilter]=useState("ALL");
  const [limit,setLimit]=useState(50);
  const [browserPermission,setBrowserPermission]=useState<NotificationPermission>(()=>typeof Notification==="undefined"?"denied":Notification.permission);
  const shownBrowserIds=useRef(new Set<string>());
  const navigate=useNavigate();
  const qc=useQueryClient();
  const categoryMap:Record<string,string>={
    TASK:"TASK",
    GOALS:"GOAL",
    REMINDERS:"REMINDER,PLANNER,FOCUS",
    ACHIEVEMENTS:"ACHIEVEMENT",
  };
  const queryString=[
    `limit=${limit}`,
    filter==="UNREAD"?"unread=true":"",
    filter==="ALL"||filter==="UNREAD"?"":`category=${categoryMap[filter]}`,
  ].filter(Boolean).join("&");
  const {data,isLoading,error}=useQuery({
    queryKey:["notifications",filter,limit],
    queryFn:()=>api(`/notifications?${queryString}`),
  });
  const markRead=useMutation({mutationFn:(id:string)=>api(`/notifications/${id}`,{method:"PATCH"}),onSuccess:()=>qc.invalidateQueries({queryKey:["notifications"]})});
  const markAll=useMutation({mutationFn:()=>api("/notifications/read-all",{method:"PATCH"}),onSuccess:()=>qc.invalidateQueries({queryKey:["notifications"]})});
  const remove=useMutation({mutationFn:(id:string)=>api(`/notifications/${id}`,{method:"DELETE"}),onSuccess:()=>qc.invalidateQueries({queryKey:["notifications"]})});
  const clearAll=useMutation({mutationFn:()=>api("/notifications",{method:"DELETE"}),onSuccess:()=>qc.invalidateQueries({queryKey:["notifications"]})});
  useEffect(()=>{
    if(browserPermission!=="granted"||!data?.items)return;
    for(const item of data.items as NotificationItem[]){
      if(item.read||shownBrowserIds.current.has(item.id))continue;
      shownBrowserIds.current.add(item.id);
      new Notification(item.title,{body:item.message});
    }
  },[data,browserPermission]);
  async function requestBrowserPermission(){
    if(typeof Notification==="undefined")return;
    const permission=await Notification.requestPermission();
    setBrowserPermission(permission);
  }
  function openNotification(item:NotificationItem){
    if(!item.read)markRead.mutate(item.id);
    setOpen(false);
    if(item.link)navigate(item.link);
  }
  const items=(data?.items||[]) as NotificationItem[];
  const unreadCount=Number(data?.unreadCount||0);
  const filterOptions=[["ALL","All"],["UNREAD","Unread"],["TASK","Tasks"],["GOALS","Goals"],["REMINDERS","Reminders"],["ACHIEVEMENTS","Achievements"]];
  return <div className="notification-center">
    <button className="notification-button" aria-label="Notifications" onClick={()=>setOpen(value=>!value)}><Bell size={19}/>{unreadCount>0&&<span>{unreadCount}</span>}</button>
    {open&&<aside className="notification-panel">
      <div className="notification-panel-header"><div><h2>Notifications 🔔</h2><p>{unreadCount?`${unreadCount} unread update${unreadCount===1?"":"s"}`:"You’re all caught up! 🎉"}</p></div><button className="icon-button" aria-label="Close notifications" onClick={()=>setOpen(false)}><X size={16}/></button></div>
      <div className="notification-filter-row">{filterOptions.map(([value,label])=><button className={filter===value?"active":""} onClick={()=>setFilter(value)} key={value}>{label}</button>)}</div>
      <div className="notification-actions"><button onClick={()=>markAll.mutate()} disabled={markAll.isPending||unreadCount===0}>Mark all read</button><button onClick={()=>{if(window.confirm("Clear all notifications?"))clearAll.mutate();}} disabled={clearAll.isPending}>Clear all</button></div>
      {typeof Notification!== "undefined"&&<div className="browser-notification-setting"><span>{browserPermission==="granted"?"Browser alerts are on":"Browser alerts are optional"}</span>{browserPermission==="default"&&<button onClick={requestBrowserPermission}>Enable browser alerts</button>}</div>}
      {isLoading?<div className="empty">Loading updates…</div>:error?<div className="error-state">We couldn’t load your notifications. Please try again.</div>:items.length?<>
        {items.map(item=><article className={item.read?"notification-row read":"notification-row"} key={item.id}>
          <button className="notification-open" onClick={()=>openNotification(item)}>
            <span className="notification-icon">{item.icon||"🔔"}</span>
            <span><strong>{item.title}</strong><small>{item.category.toLowerCase()}</small><p>{item.message}</p><time>{new Date(item.createdAt).toLocaleString()}</time></span>
          </button>
          <div className="notification-row-actions">{!item.read&&<button onClick={()=>markRead.mutate(item.id)}>Mark read</button>}<button onClick={()=>remove.mutate(item.id)}>Delete</button></div>
        </article>)}
        {data?.total>items.length&&<button className="notification-load-more" onClick={()=>setLimit(value=>value+50)}>Load more</button>}
      </>:<div className="notification-empty"><strong>You’re all caught up! 🎉</strong><p>We’ll let you know when something needs your attention.</p></div>}
    </aside>}
  </div>;
}

const nav = [
  { to: "/", icon: LayoutDashboard, label: "Dashboard" },
  { to: "/tasks", icon: CheckSquare, label: "My Tasks" },
  { to: "/planner", icon: CalendarCheck2, label: "Daily Plan" },
  { to: "/weekly", icon: CalendarDays, label: "Weekly Plan" },
  { to: "/calendar", icon: CalendarDays, label: "Calendar" },
  { to: "/goals", icon: Target, label: "My Goals" },
  { to: "/focus", icon: Timer, label: "Focus Time" },
  { to: "/exams", icon: GraduationCap, label: "Exam Preparation" },
  { to: "/journey", icon: Trophy, label: "My Achievements" },
  { to: "/analytics", icon: BarChart3, label: "Focus Summary" },
  { to: "/profile", icon: UserRound, label: "My Profile" }
];

const roleOptions = [
  { value: "STUDENT", label: "Student 🎓" },
  { value: "WORKING_PROFESSIONAL", label: "Working Professional 💼" },
  { value: "HOMEMAKER", label: "Homemaker 🏡" },
  { value: "OTHER", label: "Other 🌟" }
];

const interestOptions = [
  ["ACADEMIC", "Study and learning"], ["CAREER", "Career"], ["BUSINESS", "Business"],
  ["HEALTH", "Health and fitness"], ["PERSONAL", "Personal growth"],
  ["FINANCIAL", "Money goals"], ["HOBBIES", "Hobbies"],
];

const roleDetailFields: Record<string, Array<{ key: string; label: string; placeholder: string }>> = {
  STUDENT: [
    { key: "qualification", label: "Qualification (optional)", placeholder: "Example: B.Sc." },
    { key: "course", label: "Course or subject (optional)", placeholder: "Example: Computer Science" },
    { key: "collegeName", label: "School or college (optional)", placeholder: "Your school or college" },
    { key: "academicYear", label: "Year or semester (optional)", placeholder: "Example: Year 2, Semester 1" },
    { key: "examinationGoals", label: "Exams or study goals (optional)", placeholder: "Example: Prepare for GATE" }
  ],
  WORKING_PROFESSIONAL: [
    { key: "jobTitle", label: "Job title (optional)", placeholder: "Example: Project manager" },
    { key: "companyName", label: "Company (optional)", placeholder: "Your company" },
    { key: "careerGoals", label: "Career goals (optional)", placeholder: "Example: Prepare for a promotion" }
  ],
  HOMEMAKER: [
    { key: "householdResponsibilities", label: "Regular home responsibilities (optional)", placeholder: "Example: Meal prep and shopping" },
    { key: "householdRoutines", label: "Household routines (optional)", placeholder: "Example: Prepare dinner around 6 pm" },
    { key: "personalGoals", label: "Health or personal goals (optional)", placeholder: "Example: Take a daily walk" }
  ],
  OTHER: [
    { key: "otherResponsibilities", label: "Responsibilities (optional)", placeholder: "What would you like to plan?" },
    { key: "otherGoals", label: "Goals (optional)", placeholder: "What are you working toward?" }
  ]
};

function roleLabel(role: string) {
  return roleOptions.find(option => option.value === role)?.label || role;
}

const weekdays = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"];
type ProfileRoutine = { title: string; startTime: string; endTime: string; days: string[]; category: string; role?: string | null };
type OnboardingDraft = {
  name: string;
  email: string;
  ageRange: string;
  primaryRole: string;
  additionalRoles: string[];
  responsibilities: string;
  roleDetails: Record<string, Record<string, string>>;
  institutionStart: string;
  institutionEnd: string;
  workingDays: string[];
  availableHours: string;
  wakeTime: string;
  sleepTime: string;
  preferredTime: string;
  goals: string;
  interests: string[];
  customInterests: string;
  breakPreference: string;
  planningStyle: string;
  remindersEnabled: boolean;
  quietHoursStart: string;
  quietHoursEnd: string;
  examPreference: "AUTO" | "ON" | "OFF";
};

function parseRoutineDays(value: string) {
  return value.split(",").map(day=>weekdays.find(item=>item.toLowerCase()===day.trim().toLowerCase())).filter((day):day is string=>Boolean(day));
}

export default function App() {
  const auth = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const me = useQuery({ queryKey:["me"], queryFn:()=>api("/me"), enabled:!!auth.user });
  useEffect(() => {
    const onUnauthorized = () => auth.setUser(null);
    window.addEventListener("planner:unauthorized", onUnauthorized);
    return () => window.removeEventListener("planner:unauthorized", onUnauthorized);
  }, [auth.setUser]);
  if (!auth.user) return <SimpleAuthScreen onAuth={auth.setUser} />;
  return (
    <div className="app-shell">
      <aside className={menuOpen ? "sidebar open" : "sidebar"}>
        <button className="close-menu" onClick={() => setMenuOpen(false)} aria-label="Close menu"><X /></button>
        <div className="brand"><img className="brand-logo" src="/liflow-logo-light.svg" alt="Liflow" /></div>
        <nav>
          {nav.filter(({to})=>to!=="/exams"||me.isLoading||me.isError||me.data?.profile?.examPreparationVisible!==false).map(({to,icon:Icon,label})=>(
            <NavLink key={to} to={to} end={to==="/"} onClick={()=>setMenuOpen(false)}><Icon size={17}/><span>{label}</span></NavLink>
          ))}
        </nav>
        <button className="logout" onClick={auth.logout}><LogOut size={18} /> Sign out</button>
      </aside>
      <main>
        <header className="topbar">
          <button className="menu-button" onClick={() => setMenuOpen(true)} aria-label="Open menu"><Menu /></button>
          <div className="topbar-actions"><NotificationCenter /><div className="avatar">{auth.user.name.charAt(0).toUpperCase()}</div></div>
        </header>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/tasks" element={<Tasks />} />
          <Route path="/planner" element={<Planner />} />
          <Route path="/weekly" element={<WeeklyPlanner />} />
          <Route path="/calendar" element={<CalendarView />} />
          <Route path="/goals" element={<Goals />} />
          <Route path="/focus" element={<Focus />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/journey" element={<Journey />} />
          <Route path="/exams" element={<Exams />} />
          <Route path="/profile" element={<Profile />} />
          <Route path="*" element={<Navigate to="/" />} />
        </Routes>
      </main>
    </div>
  );
}

function SimpleAuthScreen({ onAuth }: { onAuth: (user: User) => void }) {
  const [mode,setMode]=useState<"login"|"register">("login");
  const [showPassword,setShowPassword]=useState(false);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);

  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form=new FormData(event.currentTarget);
    const body={
      email:String(form.get("email")||"").trim(),
      password:String(form.get("password")||""),
      ...(mode==="register"?{
        name:String(form.get("name")||"").trim(),
        primaryRole:String(form.get("primaryRole")||""),
      }:{}),
    };
    try {
      const data=await api(`/auth/${mode}`,{method:"POST",body:JSON.stringify(body)});
      localStorage.setItem("planner_access",data.accessToken);
      localStorage.setItem("planner_refresh",data.refreshToken);
      localStorage.setItem("planner_user",JSON.stringify(data.user));
      localStorage.setItem("planner_welcome",data.user.name);
      onAuth(data.user);
    } catch(err) {
      setError(err instanceof Error?err.message:"We couldn’t complete that request. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return <div className="auth-page">
    <section className="auth-brand">
      <div className="brand light"><img className="brand-logo" src="/liflow-logo-light.svg" alt="Liflow" /></div>
      <h1>Plan what matters.<br/>Adapt when life changes.</h1>
      <p>Let Your Life Flow Smoothly.</p>
    </section>
    <section className="auth-card">
      <h2>{mode==="register"?"Create your account":"Welcome back"}</h2>
      <p className="auth-subtitle">{mode==="register"?"Just four details to get started. You can personalize everything later.":"Sign in to continue your plan."}</p>
      <form onSubmit={submit}>
        {mode==="register"&&<label>Full name<input name="name" autoComplete="name" required minLength={1} maxLength={100} placeholder="Alex Morgan"/></label>}
        <label>Email address<input name="email" type="email" autoComplete="email" required placeholder="you@example.com"/></label>
        <label>Password
          <div className="password-control">
            <input name="password" type={showPassword?"text":"password"} autoComplete={mode==="register"?"new-password":"current-password"} required minLength={8} maxLength={128} placeholder="At least 8 characters"/>
            <button type="button" aria-label={showPassword?"Hide password":"Show password"} onClick={()=>setShowPassword(value=>!value)}>{showPassword?"Hide":"Show"}</button>
          </div>
        </label>
        {mode==="register"&&<label>User type / primary role<select name="primaryRole" required defaultValue=""><option value="" disabled>Choose your main role</option>{roleOptions.map(role=><option key={role.value} value={role.value}>{role.label}</option>)}</select></label>}
        {error&&<div className="form-error" role="alert">{error}</div>}
        <button className="primary" disabled={busy}>{busy?"Please wait…":mode==="register"?"Create account":"Sign in"}</button>
      </form>
      <button className="text-button" onClick={()=>{setError("");setShowPassword(false);setMode(mode==="register"?"login":"register")}}>
        {mode==="register"?"Already have an account? Sign in":"New here? Create an account"}
      </button>
    </section>
  </div>;
}

function AuthScreen({ onAuth }: { onAuth: (user: User) => void }) {
  const [mode, setMode] = useState<"login"|"register">(() => {
    try { return sessionStorage.getItem("planner_registration_draft") ? "register" : "login"; }
    catch { return "login"; }
  });
  const [registrationStep, setRegistrationStep] = useState(1);
  const [draft, setDraft] = useState<OnboardingDraft>(() => {
    const defaults: OnboardingDraft = {
      name: "", email: "", ageRange: "", primaryRole: "STUDENT", additionalRoles: [],
      responsibilities: "", roleDetails: {}, institutionStart: "",
      institutionEnd: "", workingDays: [], availableHours: "", wakeTime: "", sleepTime: "",
      preferredTime: "Morning", goals: "", interests: [], customInterests: "",
      breakPreference: "FLEXIBLE", planningStyle: "BALANCED", remindersEnabled: true,
      quietHoursStart: "22:00", quietHoursEnd: "08:00", examPreference: "AUTO",
    };
    try {
      const saved = sessionStorage.getItem("planner_registration_draft");
      return saved ? { ...defaults, ...JSON.parse(saved) } : defaults;
    } catch {
      return defaults;
    }
  });
  const [draftRestored, setDraftRestored] = useState(() => {
    try { return Boolean(sessionStorage.getItem("planner_registration_draft")); }
    catch { return false; }
  });
  const [storageWarning, setStorageWarning] = useState(false);
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const activeRoles = [draft.primaryRole, ...draft.additionalRoles.filter(role => role !== draft.primaryRole)];
  const roleHoursLabel: Record<string, string> = {
    STUDENT: "College or class hours",
    WORKING_PROFESSIONAL: "Work hours",
    HOMEMAKER: "Regular home responsibilities",
    OTHER: "Regular activities",
  };
  useEffect(() => {
    try {
      sessionStorage.setItem("planner_registration_draft", JSON.stringify(draft));
      setStorageWarning(false);
    } catch {
      setStorageWarning(true);
    }
  }, [draft]);

  function updateDraft<K extends keyof OnboardingDraft>(key: K, value: OnboardingDraft[K]) {
    setDraft(current => ({ ...current, [key]: value }));
  }
  function updateRoleDetail(role: string, key: string, value: string) {
    setDraft(current => ({
      ...current,
      roleDetails: { ...current.roleDetails, [role]: { ...(current.roleDetails[role] || {}), [key]: value } },
    }));
  }
  function toggleListValue(key: "additionalRoles" | "workingDays" | "interests", value: string, checked: boolean) {
    setDraft(current => ({
      ...current,
      [key]: checked
        ? [...current[key], value]
        : current[key].filter(item => item !== value),
    }));
  }
  function validateStep() {
    if (registrationStep === 1) {
      if (!draft.name.trim()) return "Enter your name to continue.";
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(draft.email.trim())) return "Enter a valid email address.";
      if (password.length < 8) return "Choose a password with at least 8 characters.";
      if (password !== confirmPassword) return "The passwords don’t match yet.";
    }
    if (registrationStep === 3) {
      const hasStartOrEnd = Boolean(draft.institutionStart || draft.institutionEnd);
      if (hasStartOrEnd && (!draft.institutionStart || !draft.institutionEnd || !draft.workingDays.length)) {
        return "Add both start and end times, then choose the days they apply.";
      }
      if (hasStartOrEnd && draft.institutionEnd <= draft.institutionStart) {
        return "The end time should be later than the start time.";
      }
    }
    return "";
  }
  function continueRegistration() {
    const validationMessage = validateStep();
    if (validationMessage) {
      setError(validationMessage);
      return;
    }
    setError("");
    setRegistrationStep(step => Math.min(6, step + 1));
  }
  function backRegistration() {
    setError("");
    setRegistrationStep(step => Math.max(1, step - 1));
  }
  async function finishRegistration() {
    setBusy(true);
    setError("");
    try {
      const customInterests = draft.customInterests.split(",").map(value => value.trim()).filter(Boolean);
      const data = await api("/auth/register", {
        method: "POST",
        body: JSON.stringify({
          name: draft.name.trim(),
          email: draft.email.trim(),
          password,
          ageRange: draft.ageRange || null,
          primaryRole: draft.primaryRole,
          additionalRoles: draft.additionalRoles.filter(role => role !== draft.primaryRole),
          responsibilities: draft.responsibilities.trim() || null,
          roleDetails: draft.roleDetails,
          qualification: draft.roleDetails.STUDENT?.qualification || null,
          course: draft.roleDetails.STUDENT?.course || null,
          collegeName: draft.roleDetails.STUDENT?.collegeName || null,
          academicYear: draft.roleDetails.STUDENT?.academicYear || null,
          jobTitle: draft.roleDetails.WORKING_PROFESSIONAL?.jobTitle || null,
          companyName: draft.roleDetails.WORKING_PROFESSIONAL?.companyName || null,
          institutionStart: draft.institutionStart || null,
          institutionEnd: draft.institutionEnd || null,
          workingDays: draft.workingDays,
          availableHours: draft.availableHours || null,
          wakeTime: draft.wakeTime || null,
          sleepTime: draft.sleepTime || null,
          preferredTime: draft.preferredTime,
          breakPreference: draft.breakPreference,
          goals: draft.goals.trim() || null,
          interests: [...new Set([...draft.interests, ...customInterests])],
          planningStyle: draft.planningStyle,
          quietHoursStart: draft.quietHoursStart || null,
          quietHoursEnd: draft.quietHoursEnd || null,
          remindersEnabled: draft.remindersEnabled,
          examPreparationEnabled: draft.examPreference === "AUTO" ? null : draft.examPreference === "ON",
          timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
        }),
      });
      localStorage.setItem("planner_access", data.accessToken);
      localStorage.setItem("planner_refresh", data.refreshToken);
      localStorage.setItem("planner_user", JSON.stringify(data.user));
      localStorage.setItem("planner_welcome", data.user.name);
      sessionStorage.removeItem("planner_registration_draft");
      onAuth(data.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to continue");
    } finally {
      setBusy(false);
    }
  }
  async function submitLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    const form = new FormData(event.currentTarget);
    try {
      const data = await api("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: String(form.get("email")), password: String(form.get("password")) }),
      });
      localStorage.setItem("planner_access", data.accessToken);
      localStorage.setItem("planner_refresh", data.refreshToken);
      localStorage.setItem("planner_user", JSON.stringify(data.user));
      onAuth(data.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to sign in");
    } finally {
      setBusy(false);
    }
  }
  const summaryValue = (value: string) => value || "Not set";
  return (
    <div className={mode === "register" ? "auth-page onboarding-page" : "auth-page"}>
      <section className="auth-brand">
        <div className="brand light"><img className="brand-logo" src="/liflow-logo-light.svg" alt="Liflow" /></div>
        <h1>Plan what matters.<br/>Adapt when life changes.</h1>
        <p>Let Your Life Flow Smoothly.</p>
      </section>
      <section className={`auth-card ${mode === "register" ? "onboarding-card" : ""}`}>
        {mode === "login" ? <>
          <h2>Welcome back</h2>
          <form onSubmit={submitLogin}>
            <label>Email<input name="email" type="email" required placeholder="you@example.com" /></label>
            <label>Password<input name="password" type="password" required minLength={8} placeholder="At least 8 characters" /></label>
            {error && <div className="form-error" role="alert">{error}</div>}
            <button className="primary" disabled={busy}>{busy ? "Please wait..." : "Sign in"}</button>
          </form>
          <button className="text-button" onClick={() => { setError(""); setMode("register"); }}>New here? Create an account</button>
        </> : <>
          <div className="onboarding-heading">
            <div><small>STEP {registrationStep} OF 6</small><h2>{["", "Create your account", "Tell us about yourself", "Your daily routine", "Your goals and interests", "Your preferences", "Review and finish"][registrationStep]}</h2></div>
            <span>{registrationStep}/6</span>
          </div>
          <div className="onboarding-progress" aria-label={`Step ${registrationStep} of 6`}><span style={{ width: `${registrationStep / 6 * 100}%` }} /></div>
          {draftRestored && registrationStep === 1 && <div className="draft-note" role="status">Your details were saved in this tab. Please enter your password again to continue.</div>}
          {storageWarning && <div className="draft-note" role="status">We couldn’t save this draft in your browser. Keep this page open while you finish.</div>}
          <div className="onboarding-step" key={registrationStep}>
            {registrationStep === 1 && <>
              <p>Let’s start with the details you’ll use to sign in.</p>
              <label>Full name<input autoComplete="name" value={draft.name} onChange={event=>updateDraft("name",event.target.value)} placeholder="Alex Morgan"/></label>
              <label>Email address<input autoComplete="email" type="email" value={draft.email} onChange={event=>updateDraft("email",event.target.value)} placeholder="you@example.com"/></label>
              <div className="form-grid">
                <label>Password<input autoComplete="new-password" type="password" value={password} onChange={event=>setPassword(event.target.value)} placeholder="At least 8 characters"/></label>
                <label>Confirm password<input autoComplete="new-password" type="password" value={confirmPassword} onChange={event=>setConfirmPassword(event.target.value)} placeholder="Type it again"/></label>
              </div>
            </>}
            {registrationStep === 2 && <>
              <p>Choose the roles that are part of your life. You can pick more than one.</p>
              <label>Age range (optional)<select value={draft.ageRange} onChange={event=>updateDraft("ageRange",event.target.value)}><option value="">Prefer not to say</option><option value="UNDER_18">Under 18</option><option value="18_24">18–24</option><option value="25_34">25–34</option><option value="35_44">35–44</option><option value="45_54">45–54</option><option value="55_PLUS">55 or older</option></select></label>
              <label>Main role<select value={draft.primaryRole} onChange={event=>updateDraft("primaryRole",event.target.value)}>{roleOptions.map(role=><option key={role.value} value={role.value}>{role.label}</option>)}</select></label>
              <fieldset className="role-choice-fieldset"><legend>Other roles (optional)</legend><div className="role-choice-grid">{roleOptions.filter(role=>role.value!==draft.primaryRole).map(role=><label className="onboarding-choice" key={role.value}><input type="checkbox" checked={draft.additionalRoles.includes(role.value)} onChange={event=>toggleListValue("additionalRoles",role.value,event.target.checked)}/>{role.label}</label>)}</div></fieldset>
            </>}
            {registrationStep === 3 && <>
              <p>We’ll only ask about the roles you selected. Leave anything optional blank.</p>
              {activeRoles.map(role=><section className="role-details-group onboarding-role" key={role}><h3>{roleLabel(role)}</h3><div className="form-grid">{(roleDetailFields[role]||[]).map(field=><label key={field.key}>{field.label}<input value={draft.roleDetails[role]?.[field.key]||""} onChange={event=>updateRoleDetail(role,field.key,event.target.value)} placeholder={field.placeholder}/></label>)}</div></section>)}
              <label>{roleHoursLabel[draft.primaryRole]||"Regular hours"} start<input type="time" value={draft.institutionStart} onChange={event=>updateDraft("institutionStart",event.target.value)}/></label>
              <label>{roleHoursLabel[draft.primaryRole]||"Regular hours"} end<input type="time" value={draft.institutionEnd} onChange={event=>updateDraft("institutionEnd",event.target.value)}/></label>
              {(draft.institutionStart||draft.institutionEnd)&&<fieldset className="role-choice-fieldset"><legend>Days these hours apply</legend><div className="role-choice-grid">{weekdays.map(day=><label className="onboarding-choice" key={day}><input type="checkbox" checked={draft.workingDays.includes(day)} onChange={event=>toggleListValue("workingDays",day,event.target.checked)}/>{day}</label>)}</div></fieldset>}
              <div className="form-grid">
                <label>Available time each day (optional)<input type="number" min="1" max="24" value={draft.availableHours} onChange={event=>updateDraft("availableHours",event.target.value)} placeholder="Example: 4 hours"/></label>
                <label>Other responsibilities (optional)<input value={draft.responsibilities} onChange={event=>updateDraft("responsibilities",event.target.value)} placeholder="Anything else to plan around"/></label>
              </div>
            </>}
            {registrationStep === 4 && <>
              <p>Choose a few areas you care about. You can change these later.</p>
              <label>What would you like to achieve? (optional)<textarea rows={3} value={draft.goals} onChange={event=>updateDraft("goals",event.target.value)} placeholder="Example: Finish my course and make time to exercise"/></label>
              <fieldset className="role-choice-fieldset"><legend>What are you interested in?</legend><div className="role-choice-grid">{interestOptions.map(([value,label])=><label className="onboarding-choice" key={value}><input type="checkbox" checked={draft.interests.includes(value)} onChange={event=>toggleListValue("interests",value,event.target.checked)}/>{label}</label>)}</div></fieldset>
              <label>Other interests (optional)<input value={draft.customInterests} onChange={event=>updateDraft("customInterests",event.target.value)} placeholder="Add your own, separated by commas"/></label>
            </>}
            {registrationStep === 5 && <>
              <p>These preferences help us make a plan that fits your day. You can skip any of them.</p>
              <div className="form-grid">
                <label>Wake-up time (optional)<input type="time" value={draft.wakeTime} onChange={event=>updateDraft("wakeTime",event.target.value)}/></label>
                <label>Bedtime (optional)<input type="time" value={draft.sleepTime} onChange={event=>updateDraft("sleepTime",event.target.value)}/></label>
                <label>Most productive time<select value={draft.preferredTime} onChange={event=>updateDraft("preferredTime",event.target.value)}><option>Morning</option><option>Afternoon</option><option>Evening</option><option>Night</option></select></label>
                <label>Breaks<select value={draft.breakPreference} onChange={event=>updateDraft("breakPreference",event.target.value)}><option value="FLEXIBLE">I’ll decide as I go</option><option value="25_5">Short break every 25 minutes</option><option value="50_10">Short break every 50 minutes</option></select></label>
                <label>Daily plan style<select value={draft.planningStyle} onChange={event=>updateDraft("planningStyle",event.target.value)}><option value="BALANCED">Balanced</option><option value="FLEXIBLE">Flexible</option><option value="STRICT">Structured</option></select></label>
                <label>Quiet time starts<input type="time" value={draft.quietHoursStart} onChange={event=>updateDraft("quietHoursStart",event.target.value)}/></label>
                <label>Quiet time ends<input type="time" value={draft.quietHoursEnd} onChange={event=>updateDraft("quietHoursEnd",event.target.value)}/></label>
                <label>Exam preparation<select value={draft.examPreference} onChange={event=>updateDraft("examPreference",event.target.value as OnboardingDraft["examPreference"])}><option value="AUTO">Use my roles to decide</option><option value="ON">Show exam preparation</option><option value="OFF">Hide exam preparation</option></select></label>
              </div>
              <label className="onboarding-choice"><input type="checkbox" checked={draft.remindersEnabled} onChange={event=>updateDraft("remindersEnabled",event.target.checked)}/>Show me helpful reminders</label>
            </>}
            {registrationStep === 6 && <>
              <p>Take a quick look. You can go back and change any part before creating your account.</p>
              {[
                { step: 1, title: "Account", lines: [draft.name, draft.email] },
                { step: 2, title: "About you", lines: [draft.ageRange || "Age not shared", activeRoles.map(roleLabel).join(" + ")] },
                { step: 3, title: "Your routine", lines: [draft.institutionStart && draft.institutionEnd ? `${roleHoursLabel[draft.primaryRole]}: ${draft.institutionStart}–${draft.institutionEnd}` : "Regular hours not set", `${draft.availableHours || "Flexible"} available hours per day`] },
                { step: 4, title: "Goals and interests", lines: [draft.goals || "No goal added yet", [...draft.interests, ...draft.customInterests.split(",").map(value=>value.trim()).filter(Boolean)].join(", ") || "No interests selected"] },
                { step: 5, title: "Preferences", lines: [`Most productive: ${draft.preferredTime}`, `Breaks: ${draft.breakPreference.replace("_","/")}`, `Reminders: ${draft.remindersEnabled?"On":"Off"}`, `Exam preparation: ${draft.examPreference==="AUTO"?"Based on roles":draft.examPreference==="ON"?"On":"Off"}`] },
              ].map(section=><article className="onboarding-summary" key={section.step}><div><strong>{section.title}</strong>{section.lines.map((line,index)=><span key={index}>{line||"Not set"}</span>)}</div><button type="button" className="text-button" onClick={()=>{setError("");setRegistrationStep(section.step)}}>Edit</button></article>)}
            </>}
          </div>
          {error&&<div className="form-error" role="alert">{error}</div>}
          <div className="onboarding-actions">
            {registrationStep>1&&<button type="button" className="secondary" onClick={backRegistration} disabled={busy}>Back</button>}
            {registrationStep<6
              ?<button type="button" className="primary" onClick={continueRegistration}>Continue</button>
              :<button type="button" className="primary" onClick={finishRegistration} disabled={busy}>{busy?"Creating your account…":"Finish and create account"}</button>}
          </div>
          <button className="text-button" onClick={() => { setError(""); setMode("login"); }}>Already have an account? Sign in</button>
        </>}
      </section>
    </div>
  );
}

function PageHeader({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) {
  return <div className="page-header"><div><h1>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>{action}</div>;
}

function Dashboard() {
  const { data, isLoading, error } = useQuery({ queryKey: ["dashboard"], queryFn: () => api("/dashboard") });
  const [welcomeName]=useState(()=>localStorage.getItem("planner_welcome")||"");
  useEffect(()=>{if(welcomeName)localStorage.removeItem("planner_welcome")},[welcomeName]);
  if (isLoading) return <div className="page"><div className="loading">Loading your day...</div></div>;
  if (error) return <div className="page"><div className="error-state">We couldn’t load your day. Please try again.</div></div>;
  const date = new Date(data.date).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  const primaryRole = data.profileRoles?.primary || "OTHER";
  const roleKeys = [primaryRole, ...(data.profileRoles?.additional || [])];
  const isMultiRole = roleKeys.length > 1;
  const roleNames = data.profileRoles?.names || roleKeys.map(roleLabel);
  const planTitles:Record<string,string> = {
    STUDENT:"Classes and study",WORKING_PROFESSIONAL:"Work and meetings",HOMEMAKER:"Home and family",OTHER:"Today’s activities"
  };
  const taskTitles:Record<string,string> = {
    STUDENT:"Assignments and deadlines",WORKING_PROFESSIONAL:"Work priorities",HOMEMAKER:"Home and family tasks",OTHER:"Important tasks"
  };
  const planTitle = isMultiRole ? "Your combined plan" : planTitles[primaryRole];
  const taskTitle = isMultiRole ? "Important tasks across your roles" : taskTitles[primaryRole];
  return (
    <div className="page restored-dashboard">
      <PageHeader title="Good to see you" subtitle={`${date} · ${roleNames.join(" + ")}`} action={<div className="dashboard-heading-actions">
        <div className="dashboard-streak"><span>🔥</span><div><strong>{data.streak.current}-day streak</strong><small>Longest: {data.streak.longest} days · {data.streak.message}</small></div></div>
        <a className="primary-link" href="/tasks"><Plus size={17}/> Add task</a>
      </div>} />
      {welcomeName&&<div className="dashboard-welcome" role="status"><strong>Welcome to Liflow, {welcomeName}! 🌱</strong><span>Your personalized planner is ready. Let’s make today count.</span></div>}
      <div className="metric-grid">
        <Metric title="Pending tasks" value={data.pendingTasks} tone="indigo" />
        <Metric title="Completed today" value={data.completedToday} tone="green" />
        <Metric title="Focus today" value={`${data.focusMinutes}m`} tone="amber" />
        <Metric title="Active goals" value={data.goals.filter((goal: any) => goal.status === "ACTIVE").length} tone="rose" />
      </div>
      <div className="dashboard-grid">
        <section className="panel span-two">
          <div className="panel-heading"><h2>{planTitle}</h2><a href="/planner">Open planner</a></div>
          {data.schedule.length ? data.schedule.map((block: any) => (
            <div className="schedule-row" key={block.id}>
              <span className="time">{new Date(block.startAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
              <strong>{block.title}</strong>
              <span className={`badge ${block.type.toLowerCase()}`}>{block.type}</span>
            </div>
          )) : <Empty text="No schedule yet. Generate it from the Daily Planner." />}
        </section>
        <section className="panel">
          <div className="panel-heading"><h2>{taskTitle}</h2></div>
          {data.importantTasks.length ? data.importantTasks.map((task: any) => (
            <div className="task-mini" key={task.id}>
              <span className={`priority ${task.priority.toLowerCase()}`} />
              <div><strong>{task.title}</strong>{task.deadline && <small>{deadlineEmoji(task.deadline)} Due {new Date(task.deadline).toLocaleDateString()}</small>}</div>
            </div>
          )) : <Empty text="No tasks to do right now." />}
          {data.upcomingExams?.length>0&&<div className="dashboard-exam-reminder"><strong>📚 Next exam: {data.upcomingExams[0].name}</strong><small>{new Date(data.upcomingExams[0].examDate).toLocaleDateString()}</small></div>}
        </section>
        <section className="panel">
          <div className="panel-heading"><h2>AI insight</h2></div>
          {data.recommendations.map((recommendation: any, index: number) => (
            <div className="insight" key={index}>
              <Sparkles size={18} />
              <div><strong>{recommendation.title}</strong><p>{recommendation.message}</p></div>
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}

function Metric({ title, value, tone }: { title: string; value: number|string; tone: string }) {
  return <div className={`metric ${tone}`}><span>{title}</span><strong>{value}</strong></div>;
}

function Empty({ text }: { text: string }) {
  return <div className="empty">{text}</div>;
}

function deadlineEmoji(deadline?: string, completed = false) {
  if (!deadline || completed) return "";
  const date = new Date(deadline);
  if (Number.isNaN(date.getTime())) return "";
  const today = new Date();
  const todayKey = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  const dueKey = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
  const daysUntilDue = Math.round((dueKey - todayKey) / 86400000);
  if (daysUntilDue < 0) return "🔥";
  if (daysUntilDue === 0) return "🚨";
  if (daysUntilDue <= 2) return "😟";
  if (daysUntilDue <= 7) return "⏳";
  return "📅";
}

function taskCategoryEmoji(category?: string) {
  const icons: Record<string, string> = {
    ACADEMIC: "📚", PROFESSIONAL: "💼", PERSONAL: "🌱", HEALTH: "❤️",
    FITNESS: "💪", FAMILY: "👪", LEISURE: "🎨", FINANCIAL: "💰"
  };
  return icons[category || ""] || "📝";
}

function goalEmoji(category?: string, progress = 0) {
  if (progress >= 100) return "🏆";
  const icons: Record<string, string> = {
    ACADEMIC: "📚", CAREER: "🚀", FITNESS: "💪",
    PERSONAL: "🌱", FINANCIAL: "💰"
  };
  return icons[category || ""] || "🎯";
}

function Celebration({ message, detail }: { message: string; detail: string }) {
  return <div className="reward-toast" role="status"><span className="reward-check">✓</span><div><strong>{message}</strong><small>{detail}</small></div><span className="confetti" aria-hidden="true"><i>✦</i><i>•</i><i>✧</i><i>•</i><i>✦</i></span></div>;
}

type Task = { id: string; title: string; description?: string; priority: string; category: string; deadline?: string; startDate?: string; completed: boolean; estimatedMinutes: number; subtasks?: Array<{id:string;title:string;completed:boolean}> };

function Tasks() {
  const queryClient = useQueryClient();
  const [showForm, setShowForm] = useState(false);
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [reward, setReward] = useState<string | null>(null);
  const [editingTaskId,setEditingTaskId]=useState<string|null>(null);
  const [customCategorySelected,setCustomCategorySelected]=useState(false);
  const [customCategory,setCustomCategory]=useState("");
  const { data = [], isLoading, error } = useQuery({ queryKey: ["tasks", filter], queryFn: () => api(`/tasks${filter === "all" ? "" : `?completed=${filter === "completed"}`}`) });
  const save = useMutation({
    mutationFn: (body: any) => api("/tasks", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: () => { queryClient.invalidateQueries({ queryKey: ["tasks"] }); queryClient.invalidateQueries({ queryKey: ["dashboard"] }); setShowForm(false); setCustomCategorySelected(false); setCustomCategory(""); }
  });
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: any }) => api(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
    onSuccess: (task, variables) => {
      queryClient.invalidateQueries({ queryKey: ["tasks"] });
      queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      queryClient.invalidateQueries({ queryKey: ["journey"] });
      if (variables.body.title !== undefined) setEditingTaskId(null);
      if (variables.body.completed === true && task.completed) {
        setReward("✅ Awesome! One more task completed! 🎉");
        window.setTimeout(() => setReward(null), 2600);
      }
    }
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/tasks/${id}`, { method: "DELETE" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tasks"] })
  });
  const clear = useMutation({
    mutationFn: () => api("/tasks", { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey:["tasks"] });
      queryClient.invalidateQueries({ queryKey:["dashboard"] });
      queryClient.invalidateQueries({ queryKey:["planner"] });
      queryClient.invalidateQueries({ queryKey:["weekly"] });
      queryClient.invalidateQueries({ queryKey:["calendar"] });
    }
  });
  const addSubtask = useMutation({
    mutationFn: ({taskId,title}:{taskId:string;title:string})=>api(`/tasks/${taskId}/subtasks`,{method:"POST",body:JSON.stringify({title})}),
    onSuccess:()=>queryClient.invalidateQueries({queryKey:["tasks"]})
  });
  const updateSubtask = useMutation({
    mutationFn:({id,completed}:{id:string;completed:boolean})=>api(`/subtasks/${id}`,{method:"PATCH",body:JSON.stringify({completed})}),
    onSuccess:()=>queryClient.invalidateQueries({queryKey:["tasks"]})
  });
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const category = String(form.get("category"));
    if (category==="CUSTOM"&&!customCategory.trim()) {
      setCustomCategorySelected(true);
      return;
    }
    save.mutate({
      title: String(form.get("title")),
      description: String(form.get("description") || ""),
      category: category==="CUSTOM"?customCategory.trim():category,
      priority: String(form.get("priority")),
      deadline: form.get("deadline") ? `${String(form.get("deadline"))}T23:59:00Z` : undefined,
      estimatedMinutes: Number(form.get("estimated"))
    });
  }
  const tasks = ((data || []) as Task[]).filter(task=>task.title.toLowerCase().includes(search.toLowerCase()));
  const openTasks = tasks.filter(task=>!task.completed);
  const completedTasks = tasks.filter(task=>task.completed);
  const overdue = openTasks.filter(task=>task.deadline&&Date.parse(task.deadline)<Date.now()).length;
  const categoryIcon:Record<string,string>={ACADEMIC:"📚",EDUCATION:"📚",PROFESSIONAL:"💼",WORK:"💼",BUSINESS:"🚀",HOUSEHOLD:"🏠",PERSONAL:"🌱",HEALTH:"❤️",FITNESS:"🏃",FAMILY:"👪",FINANCE:"💰",HOBBIES:"🎨",LEISURE:"🎨"};
  const priorityIcon:Record<string,string>={URGENT:"🔴",HIGH:"🟠",MEDIUM:"🟡",LOW:"🟢"};
  const taskCard=(task:Task)=><div className={`task-row ${task.completed?"task-completed":""}`} key={task.id}>
    <button className={task.completed?"check complete":"check"} onClick={()=>update.mutate({id:task.id,body:{completed:!task.completed}})} aria-label={task.completed?"Mark as to do":"Mark as finished"}>{task.completed?"✓":""}</button>
    <div className="card-icon small">{categoryIcon[task.category]||"📝"}</div>
    {editingTaskId===task.id?<form className="task-edit-form" onSubmit={event=>{event.preventDefault();const title=String(new FormData(event.currentTarget).get("title")||"").trim();if(title)update.mutate({id:task.id,body:{title}})}}><label>Task name<input name="title" defaultValue={task.title} required autoFocus/></label><button className="primary" disabled={update.isPending}>Save</button><button type="button" className="secondary" onClick={()=>setEditingTaskId(null)}>Cancel</button></form>:<div className="task-info"><strong className={task.completed?"completed-text":""}>{task.title}</strong><span>{task.description||"No details"} · {categoryIcon[task.category]||"📝"} {task.category.toLowerCase()}</span>
      <div className="task-list-meta"><span className={`priority-badge ${task.priority.toLowerCase()}`}>{priorityIcon[task.priority]||"⚪"} {task.priority.toLowerCase()}</span>{task.deadline&&<span className={Date.parse(task.deadline)<Date.now()&&!task.completed?"late":""}>{deadlineEmoji(task.deadline,task.completed)} Due {new Date(task.deadline).toLocaleDateString(undefined,{month:"short",day:"numeric"})}</span>}<span>{task.estimatedMinutes} min</span></div>
      {(task.subtasks||[]).length>0&&<div className="task-subtasks">{task.subtasks?.map(sub=><label key={sub.id}><input type="checkbox" checked={sub.completed} onChange={event=>updateSubtask.mutate({id:sub.id,completed:event.target.checked})}/><span className={sub.completed?"completed-text":""}>{sub.title}</span></label>)}</div>}
      {!task.completed&&<form className="task-subtask-add" onSubmit={event=>{event.preventDefault();const form=new FormData(event.currentTarget);const title=String(form.get("subtask")||"").trim();if(title)addSubtask.mutate({taskId:task.id,title});event.currentTarget.reset()}}><input name="subtask" aria-label="Add a small step" placeholder="Add a small step…" /><button aria-label="Add step">+</button></form>}
    </div>}
    <div className="task-row-actions"><button className="icon-button" onClick={()=>setEditingTaskId(task.id)} aria-label={`Edit ${task.title}`}>✏️</button><button className="icon-button" onClick={()=>remove.mutate(task.id)} aria-label={`Delete ${task.title}`}>🗑️</button></div>
  </div>;
  return <div className="page">
    {reward&&<Celebration message={reward} detail="You earned points."/>}
    <PageHeader title="📝 My Tasks" subtitle="Keep track of what you need to do." action={<button className="primary" onClick={()=>setShowForm(value=>!value)}>{showForm?"Close form":"＋ Add a task"}</button>}/>
    {showForm&&<form className="panel task-create-panel" onSubmit={submit}><p>Add a name. You can add a due date and details too.</p><div className="form-grid"><label>Task name<input name="title" required placeholder="Example: Review lecture notes"/></label><label>Due date<input name="deadline" type="date"/></label><label>Area<select name="category" onChange={event=>setCustomCategorySelected(event.target.value==="CUSTOM")}><option value="PERSONAL">🌱 Personal</option><option value="EDUCATION">📚 Education</option><option value="WORK">💼 Work</option><option value="BUSINESS">🚀 Business</option><option value="HOUSEHOLD">🏠 Household</option><option value="HEALTH">❤️ Health</option><option value="FINANCE">💰 Finance</option><option value="HOBBIES">🎨 Hobbies</option><option value="FAMILY">👪 Family</option><option value="FITNESS">🏃 Fitness</option><option value="OTHER">🗂️ Other</option><option value="CUSTOM">＋ Custom area</option></select></label>{customCategorySelected&&<label>Custom area name<input value={customCategory} onChange={event=>setCustomCategory(event.target.value)} required placeholder="Example: Volunteering"/></label>}<label>Priority<select name="priority"><option value="MEDIUM">🟡 Medium</option><option value="LOW">🟢 Low</option><option value="HIGH">🟠 High</option><option value="URGENT">🔴 Urgent</option></select></label><label>Time needed<input name="estimated" type="number" min="5" defaultValue="30"/></label><label>Details<textarea name="description" rows={2} placeholder="Add any useful notes."/></label></div>{save.error&&<div className="form-error" role="alert">We couldn’t save this task. Please check the details and try again.</div>}<button className="primary" disabled={save.isPending}>{save.isPending?"Saving…":"Save task"}</button></form>}
    <div className="task-toolbar"><div className="segmented">{["all","pending","completed"].map(value=><button className={filter===value?"active":""} onClick={()=>setFilter(value)} key={value}>{value==="all"?"All tasks":value==="pending"?"To do":"Finished"}</button>)}</div><input className="task-search" value={search} onChange={event=>setSearch(event.target.value)} placeholder="Search tasks…" aria-label="Search tasks"/><button className="secondary" onClick={()=>{if(window.confirm("Are you sure you want to clear all your tasks?"))clear.mutate()}}>Clear task list</button></div>
    {isLoading?<div className="loading">Loading your tasks…</div>:error?<div className="error-state">We couldn’t load your tasks. Please try again.</div>:<section className="panel task-list">
      {tasks.length?<>
        {openTasks.length>0&&<><h2>To do <span className="badge">{openTasks.length}</span></h2>{openTasks.map(taskCard)}</>}
        {completedTasks.length>0&&<><h2 className="completed-heading">Finished <span className="badge">{completedTasks.length}</span></h2>{completedTasks.map(taskCard)}</>}
        {!openTasks.length&&!completedTasks.length&&<Empty text="No tasks match your search. Try another word."/>}
      </>:<Empty text="No tasks yet. Add one above to get started. 📝"/>}
      {(save.error||update.error||remove.error||clear.error||addSubtask.error||updateSubtask.error)&&<div className="form-error" role="alert">That change didn’t save. Please try again.</div>}
    </section>}
  </div>;
}

function Planner() {
  const [date, setDate] = useState(()=>new URLSearchParams(window.location.search).get("date")||new Date().toISOString().slice(0,10));
  const [moveTaskId, setMoveTaskId] = useState("");
  const [moveStartTime, setMoveStartTime] = useState("10:00");
  const [moveReason, setMoveReason] = useState("");
  const queryClient = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["planner",date], queryFn: () => api(`/planner/${date}`) });
  const {data:tasks=[],error:tasksError}=useQuery({queryKey:["tasks"],queryFn:()=>api("/tasks")});
  const {data:commitments=[],error:commitmentsError}=useQuery({queryKey:["commitments"],queryFn:()=>api("/commitments")});
  const generate = useMutation({ mutationFn: () => api(`/planner/${date}?refresh=true`, { method: "GET" }), onSuccess: (data:any) => queryClient.setQueryData(["planner",date],data) });
  const adapt = useMutation({ mutationFn: (body:any) => api(`/planner/${date}/adapt`, { method:"POST", body:JSON.stringify(body) }), onSuccess: () => queryClient.invalidateQueries({ queryKey:["planner",date] }) });
  const decideProposal = useMutation({ mutationFn: ({id,decision}:any) => api(`/planner/${date}/proposals/${id}/${decision}`, { method:"POST" }), onSuccess: () => {
    queryClient.invalidateQueries({queryKey:["planner"]});
    queryClient.invalidateQueries({queryKey:["dashboard"]});
    queryClient.invalidateQueries({queryKey:["weekly"]});
    queryClient.invalidateQueries({queryKey:["calendar"]});
  }});
  const completeTask=useMutation({
    mutationFn:(taskId:string)=>api(`/tasks/${taskId}`,{method:"PATCH",body:JSON.stringify({completed:true})}),
    onSuccess:()=>{
      queryClient.invalidateQueries({queryKey:["tasks"]});
      queryClient.invalidateQueries({queryKey:["planner",date]});
      queryClient.invalidateQueries({queryKey:["dashboard"]});
      queryClient.invalidateQueries({queryKey:["weekly"]});
    },
  });
  const blocks=data?.blocks||[];
  const taskBlocks=blocks.filter((block:any)=>block.type==="TASK");
  const commitmentBlocks=blocks.filter((block:any)=>block.type==="COMMITMENT");
  const studyBlocks=blocks.filter((block:any)=>block.type==="STUDY_SESSION");
  const unscheduledTasks=data?.unscheduledTasks||[];
  const unscheduledStudySessions=data?.unscheduledStudySessions||[];
  const unscheduledGoals=data?.unscheduledGoals||[];
  const pendingProposal=data?.pendingProposal;
  const proposedBlocks=pendingProposal?.blocks||[];
  const selectedMoveTaskId=taskBlocks.some((block:any)=>block.taskId===moveTaskId)?moveTaskId:taskBlocks[0]?.taskId||"";
  const proposedMove=proposedBlocks.find((block:any)=>block.type==="TASK"&&blocks.some((current:any)=>current.id===block.id&&current.startAt!==block.startAt));
  const selectedDate=new Date(`${date}T12:00:00`);
  function previewMove(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    adapt.mutate({taskId:selectedMoveTaskId,newStartAt:`${date}T${moveStartTime}:00`,reason:moveReason.trim()||"Move this task to a different time"});
  }
  return <div className="page">
    <PageHeader title="⏰ Daily Plan" subtitle={selectedDate.toLocaleDateString(undefined,{weekday:"long",month:"long",day:"numeric",year:"numeric"})} action={<button className="primary" onClick={()=>generate.mutate()} disabled={generate.isPending}><Sparkles size={16}/>{generate.isPending?"Planning…":"Plan my day"}</button>}/>
    <section className="panel planner-controls"><label>Choose a day<input type="date" value={date} onChange={event=>setDate(event.target.value)}/></label><div><strong>{taskBlocks.length}</strong><span> planned tasks</span></div><div><strong>{studyBlocks.length}</strong><span> study sessions</span></div><div><strong>{commitmentBlocks.length}</strong><span> regular schedule items</span></div></section>
    {generate.error&&<div className="form-error" role="alert">We couldn’t make the plan. Please try again.</div>}
    {isLoading?<div className="loading">Loading your plan…</div>:error||tasksError||commitmentsError?<div className="error-state">We couldn’t load your plan. Please try again.</div>:<>
      {blocks.length?<section className="panel timeline">
        {blocks.map((block:any,index:number)=>{
          const task=(tasks as any[]).find(item=>item.id===block.taskId);
          const commitment=(commitments as any[]).find(item=>item.id===block.id);
          const category=block.type==="COMMITMENT"?"🗓️":block.type==="STUDY_SESSION"?"📚":block.type==="BREAK"?"☕":block.type==="GOAL"?"🎯":taskCategoryEmoji(task?.category);
          const urgency=block.type==="TASK"?deadlineEmoji(task?.deadline,task?.completed):"";
          const duration=`${Math.max(1,Math.round((Date.parse(block.endAt)-Date.parse(block.startAt))/60000))} minutes`;
          const next=blocks[index+1];
          const freeMinutes=next?Math.round((Date.parse(next.startAt)-Date.parse(block.endAt))/60000):0;
          const cardType=block.type==="COMMITMENT"?"commitment":block.type==="STUDY_SESSION"?"study-session":block.type==="BREAK"?"break":block.type==="GOAL"?"goal":"";
          const detail=block.type==="COMMITMENT"
            ?commitment?.location||"Regular schedule"
            :block.type==="STUDY_SESSION"
              ?`${duration} · ${block.status==="COMPLETED"?"Finished":"Study session"}`
              :block.type==="BREAK"
                ?`${duration} · Rest and reset`
                :block.type==="GOAL"
                  ?`${duration} · Goal step`
                  :duration;
          return <Fragment key={`${block.id}-${index}`}>
            <article className="timeline-row">
              <span className="time">{new Date(block.startAt).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}<br/>{new Date(block.endAt).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}</span>
              <div className={`timeline-card ${cardType}`}><strong>{category} {urgency} {block.title}</strong><small>{detail}</small>{block.type==="TASK"&&task&&!task.completed&&<button className="timeline-complete" onClick={()=>completeTask.mutate(block.taskId)}>Mark finished</button>}</div>
            </article>
            {next&&freeMinutes>=30&&<article className="timeline-row open-space-row">
              <span className="time">{new Date(block.endAt).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}<br/>{new Date(next.startAt).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}</span>
              <div className="timeline-card open-space"><strong>🌿 Free time</strong><small>{freeMinutes} minutes with no plans</small></div>
            </article>}
          </Fragment>
        })}
      </section>:<section className="panel"><Empty text="Nothing planned for this day yet. Add tasks or regular schedule items, then choose “Plan my day”."/><button className="primary" onClick={()=>generate.mutate()} disabled={generate.isPending}>Plan my day</button></section>}
      {unscheduledTasks.length>0&&<section className="panel unscheduled-planner"><h2>Tasks not yet planned</h2><ul>{unscheduledTasks.map((task:any)=><li key={task.taskId}><strong>{task.title}</strong><span>{task.reason}</span></li>)}</ul></section>}
      {unscheduledStudySessions.length>0&&<section className="panel unscheduled-planner"><h2>Study sessions not yet planned</h2><ul>{unscheduledStudySessions.map((session:any)=><li key={session.studySessionId}><strong>{session.title}</strong><span>{session.reason}</span></li>)}</ul></section>}
      {unscheduledGoals.length>0&&<section className="panel unscheduled-planner"><h2>Goal steps not yet planned</h2><ul>{unscheduledGoals.map((goal:any)=><li key={goal.milestoneId}><strong>{goal.title}</strong><span>{goal.reason}</span></li>)}</ul></section>}
      {taskBlocks.length>0&&<section className="panel schedule-change-panel"><h2>Change a task time</h2><p>Preview a new time before changing your plan.</p>
        {pendingProposal?<div className="schedule-proposal"><strong>{proposedMove?`Move “${proposedMove.title}” to ${new Date(proposedMove.startAt).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}?`:"Review this schedule change"}</strong><small>{pendingProposal.reason}</small><div className="schedule-proposal-actions"><button className="primary" onClick={()=>decideProposal.mutate({id:pendingProposal.id,decision:"accept"})} disabled={decideProposal.isPending}>Use this time</button><button className="secondary" onClick={()=>decideProposal.mutate({id:pendingProposal.id,decision:"reject"})} disabled={decideProposal.isPending}>Keep current plan</button></div></div>
        :<form onSubmit={previewMove} className="schedule-change-form"><label>Task<select value={selectedMoveTaskId} onChange={event=>setMoveTaskId(event.target.value)}>{taskBlocks.map((block:any)=><option key={block.id} value={block.taskId}>{block.title}</option>)}</select></label><label>New start time<input type="time" value={moveStartTime} onChange={event=>setMoveStartTime(event.target.value)} required/></label><label>Why change it? (optional)<input value={moveReason} onChange={event=>setMoveReason(event.target.value)} placeholder="For example, I have a class then"/></label><button className="primary" type="submit" disabled={adapt.isPending}>{adapt.isPending?"Checking time…":"Preview change"}</button></form>}
        {(adapt.error||decideProposal.error)&&<div className="form-error" role="alert">We couldn’t make that change. The time may be full; try another one.</div>}
      </section>}
    </>}
  </div>;
}

function WeeklyPlanner() {
  const [start,setStart]=useState(()=>{const now=new Date();const day=(now.getDay()+6)%7;now.setDate(now.getDate()-day);return now.toISOString().slice(0,10)});
  const dates=Array.from({length:7},(_,index)=>{const date=new Date(`${start}T12:00:00`);date.setDate(date.getDate()+index);return date});
  const queries=useQuery({queryKey:["weekly",start],queryFn:async()=>{
    const plans=await api(`/weekly/${start}`);
    return plans.map((item:any)=>({date:new Date(`${item.date}T12:00:00`),plan:item.plan}));
  }});
  const {data:tasks=[],isLoading:tasksLoading,error:tasksError}=useQuery({queryKey:["tasks"],queryFn:()=>api("/tasks")});
  const {data:me,isLoading:profileLoading,error:profileError}=useQuery({queryKey:["me"],queryFn:()=>api("/me")});
  function shift(days:number){const date=new Date(`${start}T12:00:00`);date.setDate(date.getDate()+days);setStart(date.toISOString().slice(0,10))}
  const workProfile=me?.profile||{};
  const dayStart=workProfile.wakeTime||"07:00", dayEnd=workProfile.sleepTime||"23:00";
  const availableMinutes=(time:string)=>{const [h,m]=time.split(":").map(Number);return h*60+(m||0)};
  const rawAwakeWindow=availableMinutes(dayEnd)-availableMinutes(dayStart);
  const awakeWindow=Math.max(60,rawAwakeWindow>0?rawAwakeWindow:rawAwakeWindow+1440);
  return <div className="page">
    <PageHeader title="📆 Weekly Plan" subtitle={`${new Date(`${start}T12:00:00`).toLocaleDateString(undefined,{month:"short",day:"numeric"})} – ${new Date(`${start}T12:00:00`).toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"})}`} action={<div className="week-navigation"><button className="secondary" onClick={()=>shift(-7)} aria-label="Previous week">←</button><button className="secondary" onClick={()=>shift(7)} aria-label="Next week">→</button></div>}/>
    {queries.isLoading||tasksLoading||profileLoading?<div className="loading">Loading your week…</div>:queries.error||tasksError||profileError?<div className="error-state">We couldn’t load your week. Please try again.</div>:<div className="week-grid">{queries.data?.map(({date,plan}:any)=>{
      const blocks=plan.blocks||[];
      const plannedMinutes=blocks.reduce((sum:number,block:any)=>sum+Math.max(0,(Date.parse(block.endAt)-Date.parse(block.startAt))/60000),0);
      const studyBlocks=blocks.filter((block:any)=>block.type==="STUDY_SESSION");
      const dayTaskMap=new Map<string,any>();
      (tasks as any[]).filter(task=>task.startDate?.slice(0,10)===date.toISOString().slice(0,10)||task.deadline?.slice(0,10)===date.toISOString().slice(0,10)).forEach(task=>dayTaskMap.set(task.id,task));
      blocks.filter((block:any)=>block.taskId).forEach((block:any)=>{const task=(tasks as any[]).find(item=>item.id===block.taskId);if(task)dayTaskMap.set(task.id,task)});
      const dayTasks=Array.from(dayTaskMap.values());
      const complete=dayTasks.filter(task=>task.completed).length+studyBlocks.filter((block:any)=>block.status==="COMPLETED").length;
      const activityCount=dayTasks.length+studyBlocks.length;
      const openTime=Math.max(0,awakeWindow-plannedMinutes);
      const density=Math.min(100,Math.round(plannedMinutes/awakeWindow*100));
      const todayKey=new Date().toISOString().slice(0,10)===date.toISOString().slice(0,10);
      return <section className="week-column" key={date.toISOString()}>
        <header className="week-day"><strong>{date.toLocaleDateString(undefined,{weekday:"short"})} {date.getDate()}</strong><span>{todayKey?"Today":date.toLocaleDateString(undefined,{month:"short"})}</span></header>
        <div className="week-day-stats"><strong>{Math.round(plannedMinutes/60*10)/10}h planned</strong><div className="progress"><span style={{width:`${density}%`}}/></div><small>{Math.round(openTime/60*10)/10}h free · {complete}/{activityCount} done</small></div>
        <div className="week-events">{blocks.length?blocks.map((block:any)=>{
          const task=(tasks as any[]).find(item=>item.id===block.taskId);
          const isDone=Boolean(task?.completed)||block.status==="COMPLETED";
          const marker=block.type==="COMMITMENT"?"🗓️":block.type==="STUDY_SESSION"?"📚":taskCategoryEmoji(task?.category);
          const urgency=block.type==="TASK"?deadlineEmoji(task?.deadline,isDone):"";
          return <article className={`week-block ${block.type==="COMMITMENT"?"commitment":block.type==="STUDY_SESSION"?"study-session":isDone?"done":"planned"}`} key={block.id}><span>{new Date(block.startAt).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}</span><strong>{marker} {urgency} {block.title}</strong></article>
        }):<div className="week-empty">No items planned</div>}</div>
        <a className="week-day-link" href={`/planner?date=${date.toISOString().slice(0,10)}`}>Open day plan</a>
      </section>
    })}</div>}
  </div>
}

function CalendarView() {
  const [month,setMonth]=useState(()=>new Date().toISOString().slice(0,7));
  const [selected,setSelected]=useState(()=>new Date().toISOString().slice(0,10));
  const [view,setView]=useState<"month"|"week"|"day">("month");
  const {data:tasks=[],isLoading:tasksLoading,error:tasksError}=useQuery({queryKey:["tasks"],queryFn:()=>api("/tasks")});
  const {data:commitments=[],isLoading:commitmentsLoading,error:commitmentsError}=useQuery({queryKey:["commitments"],queryFn:()=>api("/commitments")});
  const year=Number(month.slice(0,4)), monthIndex=Number(month.slice(5,7))-1;
  const first=new Date(year,monthIndex,1), days=new Date(year,monthIndex+1,0).getDate();
  const leading=(first.getDay()+6)%7;
  const cells=Array.from({length:leading+days},(_,index)=>index-leading+1);
  const {data:calendarPlans=[],isLoading:calendarLoading,error:calendarError}=useQuery({
    queryKey:["calendar",month],
    queryFn:()=>api(`/calendar?start=${month}-01&end=${month}-${String(days).padStart(2,"0")}`),
  });
  function shiftMonth(delta:number){const date=new Date(year,monthIndex+delta,1);const next=date.toISOString().slice(0,7);setMonth(next);if(view==="month")setSelected(`${next}-01`)}
  function shiftSelection(delta:number){const date=new Date(`${selected}T12:00:00`);date.setDate(date.getDate()+delta);const next=date.toISOString().slice(0,10);setSelected(next);setMonth(next.slice(0,7))}
  const tasksFor=(date:string)=>(tasks as any[]).filter(task=>task.deadline?.slice(0,10)===date||task.startDate?.slice(0,10)===date);
  const commitmentsFor=(date:string)=>(commitments as any[]).filter(item=>item.startAt?.slice(0,10)===date);
  const selectedDate=new Date(`${selected}T12:00:00`);
  const weekStart=new Date(selectedDate);weekStart.setDate(selectedDate.getDate()-((selectedDate.getDay()+6)%7));
  const weekDates=Array.from({length:7},(_,i)=>{const date=new Date(weekStart);date.setDate(weekStart.getDate()+i);return date});
  const eventsFor=(date:string)=>{
    const confirmedPlan=(calendarPlans as any[]).find(item=>item.date===date);
    if(confirmedPlan){
      return confirmedPlan.blocks.map((block:any)=>({
        id:block.id,
        title:block.title,
        time:block.startAt,
        type:block.type==="COMMITMENT"?"commitment":block.type==="BREAK"?"break":block.type==="STUDY_SESSION"?"study":"task",
        meta:block.type==="BREAK"?"Break":block.type==="COMMITMENT"?"Confirmed schedule":"Confirmed plan",
        allDay:false,
      })).sort((a:any,b:any)=>Date.parse(a.time)-Date.parse(b.time));
    }
    return [
      ...commitmentsFor(date).map((item:any)=>({id:item.id,title:item.title,time:item.startAt,type:"commitment",meta:item.location||"Fixed commitment",allDay:false})),
      ...tasksFor(date).map((task:any)=>({id:task.id,title:task.title,time:(task.startDate||task.deadline)!,type:task.completed?"completed":"task",meta:`${task.category} · ${task.completed?"Completed":"Task deadline"}`,allDay:!task.startDate||!task.startDate.includes("T"),emoji:deadlineEmoji(task.deadline,task.completed)})),
    ].sort((a,b)=>Date.parse(a.time)-Date.parse(b.time));
  };
  return <div className="page">
    <PageHeader title="📅 Calendar" subtitle="See tasks and your regular schedule by day, week, or month." action={<div className="calendar-toolbar"><div className="calendar-view-switch">{(["day","week","month"] as const).map(item=><button className={view===item?"active":""} onClick={()=>setView(item)} key={item}>{item[0].toUpperCase()+item.slice(1)}</button>)}</div><div className="calendar-stepper"><button aria-label="Previous period" onClick={()=>view==="month"?shiftMonth(-1):shiftSelection(view==="week"?-7:-1)}>←</button><strong>{view==="month"?new Date(year,monthIndex,1).toLocaleDateString(undefined,{month:"long",year:"numeric"}):selectedDate.toLocaleDateString(undefined,{month:"short",day:"numeric",year:"numeric"})}</strong><button aria-label="Next period" onClick={()=>view==="month"?shiftMonth(1):shiftSelection(view==="week"?7:1)}>→</button></div></div>}/>
    <div className="calendar-legend"><span><i className="key-task"/> Tasks</span><span><i className="key-anchor"/> Regular schedule</span><span><i className="key-done"/> Finished</span></div>
    {tasksLoading||commitmentsLoading||calendarLoading?<div className="loading">Loading calendar…</div>:tasksError||commitmentsError||calendarError?<div className="error-state">We couldn’t load your calendar. Please try again.</div>:view==="month"?<div className="calendar-layout calendar-month-view"><section className="calendar-panel"><div className="calendar-weekdays">{["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(day=><span key={day}>{day}</span>)}</div><div className="calendar-grid">{cells.map((day,index)=>{if(day<1)return <span className="calendar-cell outside" key={`x${index}`}/>;const date=`${month}-${String(day).padStart(2,"0")}`;const dayTasks=tasksFor(date);const dayCommitments=commitmentsFor(date);return <button className={`${selected===date?"calendar-cell selected":"calendar-cell"} ${date===new Date().toISOString().slice(0,10)?"calendar-today":""}`} key={date} onClick={()=>setSelected(date)}><span className="calendar-day-number">{day}</span><span className="calendar-event-pile">{dayCommitments.slice(0,2).map((item:any)=><i key={item.id} className="mini-event anchor">{item.title}</i>)}{dayTasks.slice(0,3).map((task:any)=><i key={task.id} className={`mini-event ${task.completed?"done":"task"}`}>{deadlineEmoji(task.deadline,task.completed)} {task.title}</i>)}{dayTasks.length+dayCommitments.length>5&&<small>+{dayTasks.length+dayCommitments.length-5} more</small>}</span></button>})}</div></section><aside className="calendar-agenda"><span className="eyebrow">SELECTED DAY</span><h2>{selectedDate.toLocaleDateString(undefined,{weekday:"long",month:"long",day:"numeric"})}</h2><DayEvents events={eventsFor(selected)}/></aside></div>
    :view==="week"?<section className="calendar-week-view">{weekDates.map(date=>{const key=`${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;const events=eventsFor(key);return <button className={key===selected?"week-agenda-day selected":"week-agenda-day"} key={key} onClick={()=>{setSelected(key);setView("day")}}><span>{date.toLocaleDateString(undefined,{weekday:"short"})}</span><strong>{date.getDate()}</strong><small>{events.length?`${events.length} ${events.length===1?"event":"events"}`:"Open"}</small><div>{events.slice(0,4).map((event:any)=><i key={event.id} className={`week-event-mark ${event.type}`}/>)}</div></button>})}</section>
    :<section className="calendar-day-view"><div className="day-view-date"><span className="eyebrow">YOUR DAY</span><strong>{String(selectedDate.getDate()).padStart(2,"0")}</strong><span>{selectedDate.toLocaleDateString(undefined,{weekday:"long",month:"long"})}</span><input type="date" value={selected} onChange={(event:ChangeEvent<HTMLInputElement>)=>{setSelected(event.target.value);setMonth(event.target.value.slice(0,7))}}/></div><div className="day-view-agenda"><DayEvents events={eventsFor(selected)}/></div></section>}
  </div>
}

function DayEvents({events}:{events:Array<{id:string;title:string;time:string;type:string;meta:string;allDay:boolean;emoji?:string}>}) {
  return events.length?<div className="calendar-event-list">{events.map(event=><article className={`calendar-event-row ${event.type}`} key={event.id}><time>{event.allDay?"All day":new Date(event.time).toLocaleTimeString([],{hour:"numeric",minute:"2-digit"})}</time><i/><div><strong>{event.emoji?`${event.emoji} `:""}{event.title}</strong><small>{event.meta}</small></div></article>)}</div>:<div className="calendar-breathing-room"><span>☀️</span><strong>No plans for this day.</strong><small>Choose a day to see its tasks and schedule.</small></div>
}

function Assistant() {
  const [message, setMessage] = useState("");
  const [messages, setMessages] = useState<Array<{role:string; text:string}>>([
    { role: "assistant", text: "Hi — I’m your planning assistant. Tell me what changed or where you feel overloaded." }
  ]);
  const mutation = useMutation({
    mutationFn: (text: string) => api("/ai/chat", { method:"POST", body: JSON.stringify({message:text}) }),
    onSuccess: (data) => setMessages(m => [...m, { role:"assistant", text:data.reply }])
  });
  function submit(e: FormEvent) {
    e.preventDefault();
    if (!message.trim()) return;
    setMessages(m => [...m, { role:"user", text:message }]);
    mutation.mutate(message);
    setMessage("");
  }
  return (
    <div className="page">
      <PageHeader title="AI Assistant" subtitle="Suggestions stay validated and your data stays private" />
      <section className="panel chat-panel">
        <div className="chat-messages">{messages.map((m,i)=><div className={`chat-message ${m.role}`} key={i}><span>{m.role === "assistant" ? "DA" : "You"}</span><p>{m.text}</p></div>)}</div>
        <form className="chat-input" onSubmit={submit}><input value={message} onChange={e=>setMessage(e.target.value)} placeholder="Ask about your plan..." /><button className="primary" disabled={mutation.isPending}>Send</button></form>
      </section>
    </div>
  );
}

function Goals() {
  const qc = useQueryClient();
  const [selectedGoalId,setSelectedGoalId]=useState<string|null>(null);
  const [goalComposerOpen,setGoalComposerOpen]=useState(false);
  const [editingGoalId,setEditingGoalId]=useState<string|null>(null);
  const [editingMilestoneId,setEditingMilestoneId]=useState<string|null>(null);
  const [milestoneComposerOpen,setMilestoneComposerOpen]=useState(false);
  const [milestoneReward,setMilestoneReward]=useState(false);
  const { data=[], isLoading, error } = useQuery({ queryKey:["goals"], queryFn:()=>api("/goals") });
  const create = useMutation({ mutationFn:(body:any)=>api("/goals",{method:"POST",body:JSON.stringify(body)}), onSuccess:(created:any)=>{qc.invalidateQueries({queryKey:["goals"]});qc.invalidateQueries({queryKey:["dashboard"]});setSelectedGoalId(created.id);setGoalComposerOpen(false);} });
  const update = useMutation({ mutationFn:(arg:{id:string;body:any;closeEditor?:boolean})=>api(`/goals/${arg.id}`,{method:"PATCH",body:JSON.stringify(arg.body)}), onSuccess:(_,arg)=>{qc.invalidateQueries({queryKey:["goals"]});qc.invalidateQueries({queryKey:["dashboard"]});if(arg.closeEditor)setEditingGoalId(null)} });
  const remove = useMutation({ mutationFn:(id:string)=>api(`/goals/${id}`,{method:"DELETE"}), onSuccess:()=>{qc.invalidateQueries({queryKey:["goals"]});qc.invalidateQueries({queryKey:["dashboard"]});} });
  const milestone = useMutation({
    mutationFn:(arg:{id:string;body:any})=>api(`/goals/${arg.id}/milestones`,{method:"POST",body:JSON.stringify(arg.body)}),
    onSuccess:()=>{qc.invalidateQueries({queryKey:["goals"]});qc.invalidateQueries({queryKey:["dashboard"]});setMilestoneComposerOpen(false);}
  });
  const milestoneUpdate = useMutation({
    mutationFn:(arg:{id:string;body:any})=>api(`/milestones/${arg.id}`,{method:"PATCH",body:JSON.stringify(arg.body)}),
    onSuccess:(_,arg)=>{qc.invalidateQueries({queryKey:["goals"]});qc.invalidateQueries({queryKey:["dashboard"]});if(arg.body.title!==undefined)setEditingMilestoneId(null);if(arg.body.completed){setMilestoneReward(true);window.setTimeout(()=>setMilestoneReward(false),2600)}}
  });
  const milestoneDelete = useMutation({
    mutationFn:(id:string)=>api(`/milestones/${id}`,{method:"DELETE"}),
    onSuccess:()=>{qc.invalidateQueries({queryKey:["goals"]});qc.invalidateQueries({queryKey:["dashboard"]});}
  });
  useEffect(()=>{if(data.length&&!data.some((goal:any)=>goal.id===selectedGoalId))setSelectedGoalId(data[0].id)},[data,selectedGoalId]);
  const activeGoal=data.find((goal:any)=>goal.id===selectedGoalId)||data[0];
  function submit(e:FormEvent<HTMLFormElement>) { e.preventDefault(); const f=new FormData(e.currentTarget); create.mutate({title:String(f.get("title")),description:String(f.get("description")),category:String(f.get("category")),targetDate:f.get("targetDate")?`${String(f.get("targetDate"))}T23:59:00Z`:undefined,milestoneBased:f.get("milestoneBased")==="on"}); e.currentTarget.reset(); }
  function editGoal(g:any){setEditingGoalId(g.id)}
  function editMilestone(m:any){setEditingMilestoneId(m.id)}
  return <div className="page">
    {milestoneReward&&<Celebration message="Amazing! One more step closer! 🎉" detail="Your goal progress is saved."/>}
    <PageHeader title="🎯 My Goals" subtitle="Keep your bigger goals in sight." action={<button className="primary" onClick={()=>setGoalComposerOpen(value=>!value)}>{goalComposerOpen?"Close form":"＋ Add a goal"}</button>}/>
    {goalComposerOpen&&<form className="panel goal-create-form" onSubmit={submit}><h2>Add a goal</h2><p>Choose what you want to work toward. You can add milestones next.</p><div className="form-grid"><label>Goal name<input name="title" required placeholder="Example: Finish my course"/></label><label>Area<select name="category"><option>ACADEMIC</option><option>CAREER</option><option>PERSONAL</option><option>FITNESS</option><option>FINANCIAL</option><option>OTHER</option></select></label><label>Target date<input name="targetDate" type="date"/></label><label className="goal-checkbox"><input name="milestoneBased" type="checkbox" defaultChecked/> Track milestones</label><label className="goal-description-field">Details<textarea name="description" rows={2} placeholder="Why is this goal important to you?"/></label></div><button className="primary">Save goal</button></form>}
    {isLoading?<div className="loading">Loading your goals…</div>:error?<div className="error-state">We couldn’t load your goals. Please try again.</div>:data.length===0?<section className="panel"><Empty text="No goals yet. Add one above and break it into milestones. 🎯"/></section>:<>
      <section className="card-grid goal-card-grid">{data.map((goal:any)=><button type="button" className={`goal-card goal-select ${goal.id===activeGoal?.id?"selected":""}`} key={goal.id} onClick={()=>{setSelectedGoalId(goal.id);setMilestoneComposerOpen(false)}}><span className="card-icon">{goalEmoji(goal.category,goal.progress)}</span><span className="goal-category">{goal.category||"OTHER"}</span><h3>{goal.title}</h3><p>{goal.description||"A goal you’re working toward."}</p><div className="progress"><span style={{width:`${goal.progress}%`}}/></div><small>{goal.progress}% complete{goal.targetDate?` · due ${deadlineEmoji(goal.targetDate)} ${new Date(goal.targetDate).toLocaleDateString(undefined,{month:"short",day:"numeric"})}`:""}</small></button>)}</section>
      {activeGoal&&<section className="panel goal-detail-panel">
        {editingGoalId===activeGoal.id?<form className="goal-edit-form" onSubmit={event=>{event.preventDefault();const f=new FormData(event.currentTarget);update.mutate({id:activeGoal.id,closeEditor:true,body:{title:String(f.get("title")),description:String(f.get("description")||""),category:String(f.get("category")),targetDate:f.get("targetDate")?`${String(f.get("targetDate"))}T23:59:00Z`:undefined,milestoneBased:f.get("milestoneBased")==="on"}})}}><h2>Edit goal</h2><div className="form-grid"><label>Goal name<input name="title" required defaultValue={activeGoal.title}/></label><label>Area<select name="category" defaultValue={activeGoal.category||"OTHER"}><option>ACADEMIC</option><option>CAREER</option><option>PERSONAL</option><option>FITNESS</option><option>FINANCIAL</option><option>OTHER</option></select></label><label>Target date<input name="targetDate" type="date" defaultValue={activeGoal.targetDate?.slice(0,10)||""}/></label><label className="goal-checkbox"><input name="milestoneBased" type="checkbox" defaultChecked={activeGoal.milestoneBased}/> Track milestones</label><label>Details<textarea name="description" rows={2} defaultValue={activeGoal.description||""}/></label></div>{update.error&&<div className="form-error">We couldn’t save that change. Please try again.</div>}<button type="button" className="secondary" onClick={()=>setEditingGoalId(null)}>Cancel</button> <button className="primary" disabled={update.isPending}>{update.isPending?"Saving…":"Save changes"}</button></form>:<>
          <div className="panel-heading"><h2>{goalEmoji(activeGoal.category,activeGoal.progress)} {activeGoal.title}</h2><div className="goal-actions"><button className="secondary" onClick={()=>editGoal(activeGoal)}>Edit</button><button className="secondary" onClick={()=>update.mutate({id:activeGoal.id,body:{completionStatus:activeGoal.progress===100?"COMPLETED":"ACTIVE"}})}>{activeGoal.progress===100?"Reopen goal":"Mark goal done"}</button><button className="danger-button" onClick={()=>{if(window.confirm("Delete this goal and its milestones?"))remove.mutate(activeGoal.id)}}>Delete</button></div></div>
          <p>{activeGoal.description||"Keep moving forward, one small step at a time."}</p><div className="goal-progress-line"><div className="progress"><span style={{width:`${activeGoal.progress}%`}}/></div><strong>{activeGoal.progress}%</strong></div>
          {!activeGoal.milestones?.length&&<label>Goal progress<input className="progress-input" type="range" min="0" max="100" value={activeGoal.progress} onChange={e=>update.mutate({id:activeGoal.id,body:{progress:Number(e.target.value)}})}/></label>}
          <div className="panel-heading small-heading"><div><h3>Milestones</h3><span>{activeGoal.milestones?.filter((m:any)=>m.completed).length||0} / {activeGoal.milestones?.length||0} milestones completed</span></div><button className="secondary" type="button" onClick={()=>setMilestoneComposerOpen(value=>!value)}>{milestoneComposerOpen?"Close form":"＋ Add milestone"}</button></div>
          {milestoneComposerOpen&&<form className="milestone-create-form" onSubmit={event=>{event.preventDefault();const form=new FormData(event.currentTarget);milestone.mutate({id:activeGoal.id,body:{title:String(form.get("title")),description:String(form.get("description")||""),dueDate:form.get("dueDate")?`${String(form.get("dueDate"))}T23:59:00Z`:undefined}})}}>
            <h4>Add a milestone</h4>
            <div className="form-grid">
              <label>Milestone name<input name="title" required placeholder="Example: Complete Java fundamentals"/></label>
              <label>Description (optional)<textarea name="description" rows={3} placeholder="Example: Finish learning the basic Java concepts."/></label>
              <label>Target date<input name="dueDate" type="date"/></label>
            </div>
            {milestone.error&&<div className="form-error" role="alert">We couldn’t add this milestone. Please try again.</div>}
            <div className="milestone-form-actions"><button type="button" className="secondary" onClick={()=>setMilestoneComposerOpen(false)}>Cancel</button><button className="primary" disabled={milestone.isPending}>{milestone.isPending?"Adding…":"Add Milestone"}</button></div>
          </form>}
          {activeGoal.milestones?.length?<div className="milestone-list">{activeGoal.milestones.map((m:any)=>editingMilestoneId===m.id?<form className="milestone-edit-form" key={m.id} onSubmit={event=>{event.preventDefault();const f=new FormData(event.currentTarget);milestoneUpdate.mutate({id:m.id,body:{title:String(f.get("title")),description:String(f.get("description")||""),dueDate:f.get("dueDate")?`${String(f.get("dueDate"))}T23:59:00Z`:undefined}})}}><div className="form-grid"><label>Milestone name<input name="title" defaultValue={m.title} required/></label><label>Target date<input name="dueDate" type="date" defaultValue={m.dueDate?.slice(0,10)||""}/></label><label>Description<input name="description" defaultValue={m.description||""} placeholder="Optional"/></label></div><button type="button" className="secondary" onClick={()=>setEditingMilestoneId(null)}>Cancel</button> <button className="primary" disabled={milestoneUpdate.isPending}>Save milestone</button></form>:<div className="milestone-row milestone-managed" key={m.id}><input type="checkbox" checked={m.completed} onChange={e=>milestoneUpdate.mutate({id:m.id,body:{completed:e.target.checked}})}/><div><strong className={m.completed?"completed-text":""}>{m.completed?"✅ ":""}{m.title}</strong>{m.description&&<small>{m.description}</small>}{m.dueDate&&<small>{deadlineEmoji(m.dueDate)} Target {new Date(m.dueDate).toLocaleDateString()}</small>}</div><button className="icon-button" aria-label={`Edit ${m.title}`} onClick={()=>editMilestone(m)}>Edit</button><button className="icon-button" aria-label={`Delete ${m.title}`} onClick={()=>{if(window.confirm("Delete this milestone?"))milestoneDelete.mutate(m.id)}}>🗑️</button></div>)}</div>:<Empty text="No milestones yet. Add one above to track goal progress. 🌱"/>}
        </>}
        {(create.error||update.error||remove.error||milestoneUpdate.error||milestoneDelete.error)&&<div className="form-error" role="alert">That change didn’t save. Please try again.</div>}
      </section>}
    </>}
  </div>;
}

function Habits() {
  const qc=useQueryClient();
  const {data=[],isLoading,error}=useQuery({queryKey:["habits"],queryFn:()=>api("/habits")});
  const create=useMutation({mutationFn:(body:any)=>api("/habits",{method:"POST",body:JSON.stringify(body)}),onSuccess:()=>qc.invalidateQueries({queryKey:["habits"]})});
  const record=useMutation({mutationFn:(id:string)=>api(`/habits/${id}/records`,{method:"POST",body:JSON.stringify({completed:true})}),onSuccess:()=>qc.invalidateQueries({queryKey:["habits"]})});
  function submit(e:FormEvent<HTMLFormElement>) {e.preventDefault();const f=new FormData(e.currentTarget);create.mutate({title:String(f.get("title"))});e.currentTarget.reset();}
  return <div className="page"><PageHeader title="Habits" subtitle="Build consistency with small daily actions"/>
    <form className="inline-form" onSubmit={submit}><input name="title" required placeholder="New daily habit"/><button className="primary"><Plus size={16}/> Add habit</button></form>
    {isLoading?<div className="loading">Loading habits…</div>:error?<div className="error-state">We couldn’t load your habits. Please try again.</div>:<section className="panel task-list">{data.length?data.map((h:any)=><div className="task-row" key={h.id}><div className="card-icon small"><Repeat2/></div><div className="task-info"><strong>{h.title}</strong><span>{h.frequency} · {h.records.filter((r:any)=>r.completed).length} completions</span></div><button className="primary" onClick={()=>record.mutate(h.id)}>Mark done</button></div>):<Empty text="No habits yet."/>}</section>}
  </div>;
}

function clearStoredFocusSession(){
  ["focus_session_id","focus_target","focus_running","focus_paused","focus_remaining","focus_mode"].forEach(key=>localStorage.removeItem(key));
}

function Focus() {
  const stored = (()=>{try{return JSON.parse(localStorage.getItem("focus_preferences")||"{}")}catch{return {}}})();
  const [minutes,setMinutes]=useState(Math.min(1439,Math.max(1,Number(stored.focus)||25)));
  const [shortBreak,setShortBreak]=useState(stored.shortBreak||5);
  const [longBreak,setLongBreak]=useState(stored.longBreak||15);
  const [sessionsBeforeBreak,setSessionsBeforeBreak]=useState(stored.sessionsBeforeBreak||4);
  const [mode,setMode]=useState<"FOCUS"|"BREAK">(()=>localStorage.getItem("focus_mode")==="BREAK"?"BREAK":"FOCUS");
  const [running,setRunning]=useState(() => Boolean(localStorage.getItem("focus_running") === "true"));
  const [remaining,setRemaining]=useState(()=>Number(localStorage.getItem("focus_remaining"))||minutes*60);
  const [sessionId,setSessionId]=useState<string|null>(() => localStorage.getItem("focus_session_id"));
  const [paused,setPaused]=useState(() => localStorage.getItem("focus_paused") === "true");
  const [message,setMessage]=useState("");
  const [settingsOpen,setSettingsOpen]=useState(false);
  const [needsSave,setNeedsSave]=useState(false);
  const [completionPending,setCompletionPending]=useState(false);
  const [startPending,setStartPending]=useState(false);
  const startInFlight=useRef(false);
  const completionInFlight=useRef(false);
  const qc=useQueryClient();
  const {data:focusStats}=useQuery({queryKey:["analytics"],queryFn:()=>api("/analytics")});
  const durationHours=Math.floor(minutes/60);
  const durationMinutePart=minutes%60;
  const durationControlsDisabled=running||Boolean(sessionId);

  function changeFocusDuration(value:number){
    const next=Math.max(1,Math.min(1439,Math.trunc(value)||1));
    setMinutes(next);
    setRemaining(next*60);
    localStorage.setItem("focus_preferences",JSON.stringify({...stored,focus:next,shortBreak,longBreak,sessionsBeforeBreak}));
  }

  useEffect(() => {
    const restore = async () => {
      if (mode === "BREAK") return;
      try {
        const data = await api("/focus");
        if (!data) {
          setRunning(false);
          setSessionId(null);
          setPaused(false);
          setRemaining(minutes*60);
          clearStoredFocusSession();
          return;
        }
        changeFocusDuration(data.minutes);
        if(data.status==="COMPLETED"){
          setRunning(false);
          setSessionId(null);
          setPaused(false);
          setRemaining(0);
          setMode("FOCUS");
          setMessage("🎉 Great work! Your focus session finished while you were away.");
          clearStoredFocusSession();
          qc.invalidateQueries({queryKey:["analytics"]});
          qc.invalidateQueries({queryKey:["dashboard"]});
          return;
        }
        setSessionId(data.id);
        localStorage.setItem("focus_session_id", data.id);
        if (data.paused) {
          setPaused(true);
          setRunning(true);
          setRemaining(data.pausedRemainingSeconds);
          localStorage.setItem("focus_paused", "true");
          localStorage.setItem("focus_remaining", String(data.pausedRemainingSeconds));
        } else {
          setPaused(false);
          setRunning(true);
          const target = new Date(data.targetEndAt).getTime();
          localStorage.setItem("focus_running", "true");
          localStorage.setItem("focus_target", String(target));
          setRemaining(Math.max(0, Math.ceil((target - Date.now()) / 1000)));
        }
      } catch {
        setRunning(false);
        setMessage("We couldn’t restore your focus session. Please start a new one.");
      }
    };
    restore();
  }, []);

  useEffect(() => {
    if (!running || paused) return;
    const tick = () => {
      const target = Number(localStorage.getItem("focus_target"));
      if (target) {
        const seconds = Math.max(0, Math.ceil((target - Date.now()) / 1000));
        setRemaining(seconds);
        if (seconds === 0) {
          setRunning(false);
          localStorage.removeItem("focus_target");
          if (sessionId && mode==="FOCUS" && !completionInFlight.current) {
            completionInFlight.current=true;
            setCompletionPending(true);
            api(`/focus/${sessionId}/stop`, { method: "POST", body: JSON.stringify({ status: "COMPLETED", elapsedMinutes: minutes }) })
              .then(() => {
                setMessage("🎉 Great work! Your focus session is saved.");
                setNeedsSave(false);
                setSessionId(null);
                setPaused(false);
                setMode("FOCUS");
                clearStoredFocusSession();
                qc.invalidateQueries({queryKey:["analytics"]});
                qc.invalidateQueries({queryKey:["dashboard"]});
              })
              .catch(() => {
                setNeedsSave(true);
                setMessage("Your focus time ended, but we couldn’t save it. Try again below.");
              })
              .finally(()=>{completionInFlight.current=false;setCompletionPending(false)});
          } else {
            setMessage(mode==="FOCUS"?"🎉 Great work! Focus session complete!":"Break complete. Ready when you are.");
            clearStoredFocusSession();
            if(mode==="FOCUS"){
              setSessionId(null);
              qc.invalidateQueries({queryKey:["analytics"]});
              qc.invalidateQueries({queryKey:["dashboard"]});
            }
          }
          if(mode==="BREAK"){setMode("FOCUS");setRemaining(minutes*60)}
        }
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [running, paused, sessionId, minutes, mode]);

  async function start(){
    if(startInFlight.current)return;
    startInFlight.current=true;
    setStartPending(true);
    setMode("FOCUS");localStorage.removeItem("focus_mode");setPaused(false);setMessage("");
    try {
      const data=await api("/focus",{method:"POST",body:JSON.stringify({minutes})});
      changeFocusDuration(data.minutes);
      setRunning(true);
      setSessionId(data.id);
      localStorage.setItem("focus_session_id",data.id);
      localStorage.setItem("focus_running","true");
      localStorage.setItem("focus_paused","false");
      if(data.paused){
        setPaused(true);
        setRemaining(data.pausedRemainingSeconds);
        localStorage.setItem("focus_paused","true");
        localStorage.setItem("focus_remaining",String(data.pausedRemainingSeconds));
      }else{
        const target = data.targetEndAt ? new Date(data.targetEndAt).getTime() : Date.now()+minutes*60*1000;
        localStorage.setItem("focus_target",String(target));
        setRemaining(Math.max(0,Math.ceil((target-Date.now())/1000)));
      }
    } catch { setRunning(false);setMessage("We couldn’t start a focus session. Please try again."); }
    finally { startInFlight.current=false;setStartPending(false); }
  }
  async function togglePause() {
    if (!sessionId) return;
    if (!paused) {
      try {
        const data = await api(`/focus/${sessionId}`, { method:"PATCH", body:JSON.stringify({ paused:true }) });
        if(data.status==="COMPLETED"){
          setRunning(false);setPaused(false);setSessionId(null);setRemaining(0);setMode("FOCUS");setMessage("🎉 Great work! Your focus session finished.");clearStoredFocusSession();qc.invalidateQueries({queryKey:["analytics"]});qc.invalidateQueries({queryKey:["dashboard"]});return;
        }
        setPaused(true);
        setRemaining(data.pausedRemainingSeconds || remaining);
        localStorage.setItem("focus_paused","true");
        localStorage.setItem("focus_remaining",String(data.pausedRemainingSeconds || remaining));
      } catch { setMessage("We couldn’t pause the session. Please try again."); }
    } else {
      try {
        const data = await api(`/focus/${sessionId}`, { method:"PATCH", body:JSON.stringify({ paused:false }) });
        if(data.status==="COMPLETED"){
          setRunning(false);setPaused(false);setSessionId(null);setRemaining(0);setMode("FOCUS");setMessage("🎉 Great work! Your focus session finished.");clearStoredFocusSession();qc.invalidateQueries({queryKey:["analytics"]});qc.invalidateQueries({queryKey:["dashboard"]});return;
        }
        setPaused(false);
        const target = new Date(data.targetEndAt).getTime();
        localStorage.setItem("focus_paused","false");
        localStorage.setItem("focus_target",String(target));
        setRemaining(Math.max(0,Math.ceil((target-Date.now())/1000)));
      } catch { setMessage("We couldn’t resume the session. Please try again."); }
    }
  }
  function toggleBreakPause() {
    const target=Number(localStorage.getItem("focus_target"));
    if(!paused){const seconds=Math.max(0,Math.ceil((target-Date.now())/1000));setRemaining(seconds);setPaused(true);localStorage.setItem("focus_remaining",String(seconds));localStorage.setItem("focus_paused","true")}
    else{const nextTarget=Date.now()+remaining*1000;localStorage.setItem("focus_target",String(nextTarget));localStorage.setItem("focus_paused","false");setPaused(false)}
  }
  async function stop(status:"COMPLETED"|"STOPPED"|"INTERRUPTED"){
    if(completionPending)return false;
    if(sessionId){
      const elapsed = paused ? Math.max(0, Math.floor((minutes*60-(localStorage.getItem("focus_remaining") ? Number(localStorage.getItem("focus_remaining")) : remaining))/60)) : Math.max(0,Math.floor((minutes*60-remaining)/60));
      try {
        const saved=await api(`/focus/${sessionId}/stop`,{method:"POST",body:JSON.stringify({status,elapsedMinutes:elapsed})});
        if(saved.status==="COMPLETED"){
          setMessage("🎉 Great work! Your focus session is saved.");
          qc.invalidateQueries({queryKey:["analytics"]});
          qc.invalidateQueries({queryKey:["dashboard"]});
        }
      }
      catch { setMessage("We couldn’t save the session. Please try again."); return false; }
    }
    setRunning(false);
    clearStoredFocusSession();setMode("FOCUS");setSessionId(null);setPaused(false);setRemaining(minutes*60);setNeedsSave(false);qc.invalidateQueries({queryKey:["analytics"]});qc.invalidateQueries({queryKey:["dashboard"]});return true;
  }
  async function reset(){if(sessionId){try{const saved=await api(`/focus/${sessionId}/stop`,{method:"POST",body:JSON.stringify({status:"STOPPED",elapsedMinutes:0})});if(saved.status==="COMPLETED"){setMessage("🎉 Great work! Your focus session finished.");}}catch{setMessage("We couldn’t reset the session. Please try again.");return}}setRunning(false);setMode("FOCUS");setPaused(false);setRemaining(minutes*60);setSessionId(null);setNeedsSave(false);clearStoredFocusSession();qc.invalidateQueries({queryKey:["analytics"]});qc.invalidateQueries({queryKey:["dashboard"]})}
  function savePreferences(){localStorage.setItem("focus_preferences",JSON.stringify({focus:minutes,shortBreak,longBreak,sessionsBeforeBreak}));setMessage("Break settings saved! ☕")}
  async function startBreak(){if(sessionId){const saved=await stop("INTERRUPTED");if(!saved)return}const target=Date.now()+shortBreak*60*1000;setMode("BREAK");setPaused(false);setRemaining(shortBreak*60);setRunning(true);setMessage("Take a mindful break ☕");localStorage.setItem("focus_target",String(target));localStorage.setItem("focus_running","true");localStorage.setItem("focus_mode","BREAK")}
  const mm=Math.floor(remaining/60).toString().padStart(2,"0"), ss=(remaining%60).toString().padStart(2,"0");
  const timerDuration=(mode==="FOCUS"?minutes:shortBreak)*60;
  const elapsedPercent=timerDuration>0?Math.max(0,Math.min(100,100-remaining/timerDuration*100)):0;
  return <div className="page">
    <PageHeader title="🧠 Focus Time" subtitle="Set aside time for one thing. You can pause whenever you need." action={<div className="focus-today"><strong>{focusStats?.todayMinutes||0} min</strong><span>focused today</span></div>}/>
    <section className={`panel focus-panel ${mode==="BREAK"?"break-mode":""} ${running?"running":""}`}>
      <p className="focus-status">{running?(paused?"Paused":"Session in progress"):mode==="BREAK"?"Break time":"Ready when you are"}</p>
      <div className="focus-ring" style={{"--focus-progress":`${elapsedPercent}%`} as CSSProperties}><span>{mm}:{ss}</span><small>{mode==="FOCUS"?"Focus":"Break"}{paused?" · paused":""}</small></div>
      <div className="focus-time-picker" aria-label="Choose focus duration">
        <div className="focus-time-unit">
          <button type="button" aria-label="Increase hours" disabled={durationControlsDisabled||durationHours>=23} onClick={()=>changeFocusDuration((durationHours+1)*60+durationMinutePart)}>+</button>
          <input aria-label="Hours" type="number" min="0" max="23" value={durationHours} disabled={durationControlsDisabled} onChange={event=>changeFocusDuration(Number(event.target.value)*60+durationMinutePart)}/>
          <button type="button" aria-label="Decrease hours" disabled={durationControlsDisabled||durationHours===0} onClick={()=>changeFocusDuration((durationHours-1)*60+durationMinutePart)}>−</button>
          <span>Hours</span>
        </div>
        <span className="focus-time-separator">:</span>
        <div className="focus-time-unit">
          <button type="button" aria-label="Increase minutes" disabled={durationControlsDisabled||durationMinutePart>=59} onClick={()=>changeFocusDuration(durationHours*60+durationMinutePart+1)}>+</button>
          <input aria-label="Minutes" type="number" min="0" max="59" value={durationMinutePart} disabled={durationControlsDisabled} onChange={event=>changeFocusDuration(durationHours*60+Number(event.target.value))}/>
          <button type="button" aria-label="Decrease minutes" disabled={durationControlsDisabled||durationMinutePart===0} onClick={()=>changeFocusDuration(durationHours*60+durationMinutePart-1)}>−</button>
          <span>Minutes</span>
        </div>
      </div>
      <p className="focus-duration-summary">Selected: {String(durationHours).padStart(2,"0")} hours {String(durationMinutePart).padStart(2,"0")} minutes</p>
      <div className="focus-actions focus-controls">{needsSave?<button className="primary" disabled={completionPending} onClick={()=>stop("COMPLETED")}>Retry saving session</button>:<button className="primary large" disabled={completionPending||startPending||mode==="FOCUS"&&!sessionId&&minutes<1} onClick={sessionId?togglePause:mode==="BREAK"&&running?toggleBreakPause:start}>{paused?"Resume":running?"Pause":sessionId?"Resume":"Start"}</button>}{running&&<button className="secondary" disabled={completionPending||startPending} onClick={reset}>Reset</button>}{(running||sessionId)&&!needsSave&&<button className="secondary" disabled={completionPending||startPending} onClick={()=>stop("STOPPED")}>End session</button>}<button className="secondary" disabled={completionPending||startPending} onClick={startBreak}>Start a {shortBreak}-minute break</button></div>
      <button className="text-button focus-settings-toggle" onClick={()=>setSettingsOpen(value=>!value)}>{settingsOpen?"Hide break settings":"Break settings"}</button>
      {settingsOpen&&<div className="focus-settings-panel"><div className="form-grid timer-settings"><label>Short break, in minutes<input type="number" min="1" max="60" value={shortBreak} onChange={e=>setShortBreak(Number(e.target.value))}/></label><label>Long break, in minutes<input type="number" min="1" max="120" value={longBreak} onChange={e=>setLongBreak(Number(e.target.value))}/></label><label>Focus sessions before a long break<input type="number" min="1" max="12" value={sessionsBeforeBreak} onChange={e=>setSessionsBeforeBreak(Number(e.target.value))}/></label></div><button className="secondary" onClick={savePreferences}>Save break settings</button></div>}
      {message&&<div className="focus-message" role="status">{message}</div>}
    </section>
  </div>;
}

function Analytics() {
  const {data,isLoading,error}=useQuery({queryKey:["analytics"],queryFn:()=>api("/analytics")});
  if(isLoading)return <div className="page"><div className="loading">Loading your focus summary…</div></div>;
  if(error)return <div className="page"><div className="error-state">We couldn’t load your focus summary. Please try again.</div></div>;
  return <div className="page"><PageHeader title="📊 Focus Summary" subtitle="Your focus time and sessions."/>
    <div className="metric-grid"><Metric title="Today" value={`${data.todayMinutes} min`} tone="indigo"/><Metric title="This week" value={`${data.weekHours} hours`} tone="amber"/><Metric title="This month" value={`${Math.round(data.monthMinutes/60*10)/10} hours`} tone="green"/><Metric title="Sessions" value={data.sessionCount} tone="rose"/></div>
    <div className="dashboard-grid"><section className="panel"><h2>Daily focus time</h2>{data.trend.map((d:any)=><div className="schedule-row" key={d.date}><span className="time">{new Date(`${d.date}T12:00:00`).toLocaleDateString(undefined,{weekday:"short",month:"short",day:"numeric"})}</span><strong>{d.minutes} minutes</strong></div>)}</section><section className="panel"><h2>Session details</h2><div className="task-mini"><div><strong>{data.averageMinutes} minutes</strong><small>Average session length</small></div></div><div className="task-mini"><div><strong>{data.completedTasks}</strong><small>Tasks finished</small></div></div></section></div>
    <section className="panel postponement-insights">
      <h2>Tasks moved more than once</h2>
      {data.postponementInsights && data.postponementInsights.length > 0
        ? data.postponementInsights.map((insight:any)=><article className="task-mini" key={insight.taskId}><span>↻</span><div><strong>{insight.title}</strong><small>{insight.message}</small></div></article>)
        : <Empty text="No tasks have been moved more than once in the last 90 days."/>}
    </section>
  </div>;
}

function Exams() {
  const qc=useQueryClient();
  const [selectedExamId,setSelectedExamId]=useState<string|null>(null);
  const [examComposerOpen,setExamComposerOpen]=useState(false);
  const {data=[],isLoading,error}=useQuery({queryKey:["exams"],queryFn:()=>api("/exams")});
  const {data:meData}=useQuery({queryKey:["me"],queryFn:()=>api("/me")});
  const create=useMutation({mutationFn:(body:any)=>api("/exams",{method:"POST",body:JSON.stringify(body)}),onSuccess:(created:any)=>{qc.invalidateQueries({queryKey:["exams"]});setSelectedExamId(created.id);setExamComposerOpen(false)}});
  const remove=useMutation({mutationFn:(examId:string)=>api(`/exams/${examId}`,{method:"DELETE"}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const retrieve=useMutation({mutationFn:(examId:string)=>api(`/exams/${examId}/retrieve-syllabus`,{method:"POST"}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const subjectCreate=useMutation({mutationFn:(arg:{examId:string;name:string})=>api(`/exams/${arg.examId}/subjects`,{method:"POST",body:JSON.stringify({name:arg.name})}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const subjectUpdate=useMutation({mutationFn:(arg:{subjectId:string;name?:string;orderIndex?:number})=>api(`/exams/subjects/${arg.subjectId}`,{method:"PATCH",body:JSON.stringify({name:arg.name,orderIndex:arg.orderIndex})}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const subjectDelete=useMutation({mutationFn:(subjectId:string)=>api(`/exams/subjects/${subjectId}`,{method:"DELETE"}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const topicCreate=useMutation({mutationFn:(arg:{subjectId:string;title:string;parentTopicId?:string})=>api(`/exams/subjects/${arg.subjectId}/topics`,{method:"POST",body:JSON.stringify({title:arg.title,parentTopicId:arg.parentTopicId})}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const topicUpdate=useMutation({mutationFn:(arg:{topicId:string;status?:string;revisionRequested?:boolean;title?:string;orderIndex?:number})=>api(`/exams/topics/${arg.topicId}`,{method:"PATCH",body:JSON.stringify({status:arg.status,revisionRequested:arg.revisionRequested,title:arg.title,orderIndex:arg.orderIndex})}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  const topicDelete=useMutation({mutationFn:(topicId:string)=>api(`/exams/topics/${topicId}`,{method:"DELETE"}),onSuccess:()=>qc.invalidateQueries({queryKey:["exams"]})});
  useEffect(()=>{if(data.length&&!data.some((exam:any)=>exam.id===selectedExamId))setSelectedExamId(data[0].id)},[data,selectedExamId]);
  const activeExam=data.find((exam:any)=>exam.id===selectedExamId)||data[0];
  const studyPlan=useQuery({queryKey:["study-plan",activeExam?.id],queryFn:()=>api(`/exams/${activeExam.id}/study-plan`),enabled:Boolean(activeExam?.id)});
  const makeStudyPlan=useMutation({mutationFn:(arg:{examId:string;body:any})=>api(`/exams/${arg.examId}/study-plan`,{method:"POST",body:JSON.stringify(arg.body)}),onSuccess:(_result,arg)=>{qc.invalidateQueries({queryKey:["study-plan",arg.examId]});qc.invalidateQueries({queryKey:["planner"]});qc.invalidateQueries({queryKey:["weekly"]});qc.invalidateQueries({queryKey:["dashboard"]})}});
  const updateStudySession=useMutation({mutationFn:(sessionId:string)=>api(`/exam-study-sessions/${sessionId}`,{method:"PATCH",body:JSON.stringify({completed:true})}),onSuccess:()=>{qc.invalidateQueries({queryKey:["study-plan",activeExam?.id]});qc.invalidateQueries({queryKey:["planner"]});qc.invalidateQueries({queryKey:["weekly"]});qc.invalidateQueries({queryKey:["dashboard"]})}});
  function editSubject(subject:any){
    const name=window.prompt("Subject name",subject.name);
    if(name?.trim())subjectUpdate.mutate({subjectId:subject.id,name:name.trim()});
  }
  function editTopic(topic:any){
    const title=window.prompt("Topic name",topic.title);
    if(title?.trim())topicUpdate.mutate({topicId:topic.id,title:title.trim()});
  }
  function moveSubject(index:number,direction:-1|1){
    const target=activeExam?.subjects?.[index+direction];
    if(!target)return;
    const subject=activeExam.subjects[index];
    subjectUpdate.mutate({subjectId:subject.id,orderIndex:target.orderIndex});
    subjectUpdate.mutate({subjectId:target.id,orderIndex:subject.orderIndex});
  }
  function moveTopic(subject:any,topic:any,direction:-1|1){
    const siblings=subject.topics.filter((item:any)=>item.parentTopicId===topic.parentTopicId);
    const index=siblings.findIndex((item:any)=>item.id===topic.id);
    const target=siblings[index+direction];
    if(!target)return;
    topicUpdate.mutate({topicId:topic.id,orderIndex:target.orderIndex});
    topicUpdate.mutate({topicId:target.id,orderIndex:topic.orderIndex});
  }
  function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const f=new FormData(e.currentTarget);const date=String(f.get("date")||"");create.mutate({name:String(f.get("name")),examDate:date?new Date(`${date}T00:00:00Z`).toISOString():undefined,year:f.get("year")?Number(f.get("year")):undefined,stream:String(f.get("stream")||"")||undefined});e.currentTarget.reset();}
  return <div className="page">
    <PageHeader title="📚 Exam Preparation" subtitle="Plan your study by exam, subject, and topic." action={<button className="primary" onClick={()=>setExamComposerOpen(value=>!value)}>{examComposerOpen?"Close form":"＋ Add an exam"}</button>}/>
    {examComposerOpen&&<form className="panel exam-create-form" onSubmit={submit}><h2>Add an exam</h2><p>Choose an exam name. You can add subjects and topics after saving.</p><div className="form-grid"><label>Exam<select name="name" required defaultValue=""><option value="" disabled>Choose an exam</option><option>GATE</option><option>CAT</option><option>UPSC</option><option>GRE</option></select></label><label>Subject or paper<input name="stream" placeholder="Example: Computer Science"/></label><label>Year<input name="year" type="number" min="2025" max="2035" placeholder="Example: 2027"/></label><label>Exam date<input name="date" type="date"/></label></div><button className="primary">Save exam</button></form>}
    {isLoading?<div className="loading">Loading your exams…</div>:error?<div className="error-state">We couldn’t load your exams. Please try again.</div>:data.length===0?<section className="panel"><Empty text="No exams yet. Add one to start planning your study. 📚"/></section>:<>
      <div className="segmented exam-tabs">{data.map((exam:any)=><button className={exam.id===activeExam?.id?"active":""} key={exam.id} onClick={()=>setSelectedExamId(exam.id)}>{exam.name}{exam.year?` ${exam.year}`:""}</button>)}</div>
      {activeExam&&<section className="panel exam-panel"><div className="panel-heading"><div><h2>{activeExam.name}{activeExam.year?` · ${activeExam.year}`:""}{activeExam.stream?` · ${activeExam.stream}`:""}</h2><p>{activeExam.examDate?`Exam date: ${new Date(activeExam.examDate).toLocaleDateString()}`:"No exam date set."}</p></div><div className="exam-actions"><button className="secondary" disabled={retrieve.isPending} onClick={()=>retrieve.mutate(activeExam.id)}>{retrieve.isPending?"Checking…":"Check syllabus"}</button><button className="danger-button" onClick={()=>{if(window.confirm("Delete this exam and its subjects and topics?"))remove.mutate(activeExam.id)}}>Delete exam</button></div></div>
        {activeExam.syllabusRetrievalStatus==="EXTRACTED"&&<div className="exam-source-state"><strong>Official syllabus added</strong><small>Topics were loaded from the official GATE 2026 PDFs.</small>{activeExam.syllabusSource&&<a href={activeExam.syllabusSource} target="_blank" rel="noreferrer">Open the official syllabus page</a>}</div>}
        {activeExam.syllabusRetrievalStatus==="OFFICIAL_SOURCE_REACHED"&&<div className="exam-source-state"><strong>Official page reached</strong><small>Automatic syllabus import is not supported for this exam yet.</small>{activeExam.syllabusSource&&<a href={activeExam.syllabusSource} target="_blank" rel="noreferrer">Open official page</a>}</div>}
        {activeExam.syllabusRetrievalStatus==="PAPER_REQUIRED"&&<div className="exam-source-state"><strong>Add a paper name or code</strong><small>Enter the GATE paper when you add the exam, then check the syllabus again.</small></div>}
        {activeExam.syllabusRetrievalStatus==="PAPER_NOT_FOUND"&&<div className="exam-source-state exam-source-unavailable"><strong>We couldn’t find that paper</strong><small>Check the GATE paper name or code and try again.</small></div>}
        {activeExam.syllabusRetrievalStatus==="UNSUPPORTED_YEAR"&&<div className="exam-source-state"><strong>This year isn’t supported yet</strong><small>Automatic import is currently available for GATE 2026.</small></div>}
        {activeExam.syllabusRetrievalStatus==="UNSUPPORTED"&&<div className="exam-source-state"><strong>No official source is set up</strong><small>We don’t have a verified syllabus source for this exam yet.</small></div>}
        {(activeExam.syllabusRetrievalStatus==="RETRIEVAL_FAILED"||retrieve.error)&&<div className="exam-source-state exam-source-unavailable" role="status"><strong>The official syllabus is temporarily unavailable.</strong><small>Please try again later.</small></div>}
        {retrieve.data?.message&&<div className="exam-source-state" role="status"><small>{retrieve.data.message}</small></div>}
        <div className="metric-grid exam-counters"><Metric title="Overall progress" value={`${activeExam.overallProgress}%`} tone="indigo"/><Metric title="Finished topics" value={activeExam.completedTopics} tone="green"/><Metric title="To study" value={activeExam.remainingTopics} tone="amber"/><Metric title="Needs review" value={activeExam.revisionTopics} tone="rose"/></div>
        <form className="inline-form subject-add-form" onSubmit={ev=>{ev.preventDefault();const f=new FormData(ev.currentTarget);subjectCreate.mutate({examId:activeExam.id,name:String(f.get("name"))});ev.currentTarget.reset()}}><input name="name" required placeholder="Example: Mathematics"/><button className="secondary">Add a subject</button></form>
        {activeExam.subjects?.length?activeExam.subjects.map((subject:any,subjectIndex:number)=><details className="subject-block" key={subject.id} open>
          <summary className="subject-heading"><div><h3>📘 {subject.name}</h3><small>{subject.topics.filter((topic:any)=>topic.status==="COMPLETED").length} of {subject.topics.length} topics finished</small></div><strong>{subject.progress}%</strong></summary>
          <div className="subject-edit-actions"><button className="secondary" onClick={()=>editSubject(subject)}>Edit subject</button><button className="secondary" disabled={subjectIndex===0} onClick={()=>moveSubject(subjectIndex,-1)}>Move up</button><button className="secondary" disabled={subjectIndex===activeExam.subjects.length-1} onClick={()=>moveSubject(subjectIndex,1)}>Move down</button><button className="danger-button" onClick={()=>{if(window.confirm(`Delete ${subject.name} and all its topics?`))subjectDelete.mutate(subject.id)}}>Delete subject</button></div>
          <div className="progress small"><span style={{width:`${subject.progress}%`}}/></div>
          {subject.topics.filter((topic:any)=>!topic.parentTopicId).length?subject.topics.filter((topic:any)=>!topic.parentTopicId).map((topic:any)=><details className="topic-tree" key={topic.id} open>
            <summary className="topic-row"><strong>{topic.title}</strong><span>{topic.status==="COMPLETED"?"Finished":topic.status==="IN_PROGRESS"?"In progress":topic.status==="REVISION_REQUIRED"?"Revision required":"Not started"}</span></summary>
            <div className="topic-controls"><select aria-label={`Progress for ${topic.title}`} value={topic.status} onChange={ev=>topicUpdate.mutate({topicId:topic.id,status:ev.target.value})}><option value="NOT_STARTED">Not started</option><option value="IN_PROGRESS">In progress</option><option value="COMPLETED">Finished</option><option value="REVISION_REQUIRED">Revision required</option></select><label className="revision-checkbox"><input type="checkbox" checked={topic.revisionRequested} onChange={ev=>topicUpdate.mutate({topicId:topic.id,revisionRequested:ev.target.checked})}/> Needs review</label><button className="secondary" onClick={()=>editTopic(topic)}>Edit</button><button className="secondary" onClick={()=>moveTopic(subject,topic,-1)}>Up</button><button className="secondary" onClick={()=>moveTopic(subject,topic,1)}>Down</button><button className="danger-button" onClick={()=>{if(window.confirm(`Delete ${topic.title}?`))topicDelete.mutate(topic.id)}}>Delete</button></div>
            {subject.topics.filter((child:any)=>child.parentTopicId===topic.id).map((child:any)=><div className="subtopic-row" key={child.id}><strong>↳ {child.title}</strong><select aria-label={`Progress for ${child.title}`} value={child.status} onChange={ev=>topicUpdate.mutate({topicId:child.id,status:ev.target.value})}><option value="NOT_STARTED">Not started</option><option value="IN_PROGRESS">In progress</option><option value="COMPLETED">Finished</option><option value="REVISION_REQUIRED">Revision required</option></select><button className="secondary" onClick={()=>editTopic(child)}>Edit</button><button className="secondary" onClick={()=>moveTopic(subject,child,-1)}>Up</button><button className="secondary" onClick={()=>moveTopic(subject,child,1)}>Down</button><button className="danger-button" onClick={()=>{if(window.confirm(`Delete ${child.title}?`))topicDelete.mutate(child.id)}}>Delete</button></div>)}
            <form className="topic-form subtopic-form" onSubmit={ev=>{ev.preventDefault();const f=new FormData(ev.currentTarget);topicCreate.mutate({subjectId:subject.id,title:String(f.get("title")),parentTopicId:topic.id});ev.currentTarget.reset()}}><input name="title" required placeholder={`Add a subtopic to ${topic.title}`}/><button className="secondary">Add subtopic</button></form>
          </details>):<Empty text="No topics yet. Add your first topic below."/>}
          <form className="topic-form" onSubmit={ev=>{ev.preventDefault();const f=new FormData(ev.currentTarget);topicCreate.mutate({subjectId:subject.id,title:String(f.get("title"))});ev.currentTarget.reset()}}><input name="title" required placeholder={`Add a topic to ${subject.name}`}/><button className="secondary">Add topic</button></form>
        </details>):<Empty text="No subjects yet. Add one above to begin."/>}
        <section className="exam-study-plan">
          <div className="panel-heading"><div><h3>Study plan</h3><p>We’ll plan only topics saved for this exam.</p></div></div>
          {activeExam.examDate?<form className="study-plan-builder" onSubmit={ev=>{ev.preventDefault();const f=new FormData(ev.currentTarget);makeStudyPlan.mutate({examId:activeExam.id,body:{minutesPerDay:Number(f.get("minutesPerDay")),sessionMinutes:Number(f.get("sessionMinutes"))}})}}><label>Study time each day<input name="minutesPerDay" type="number" min="15" max="1440" defaultValue={Math.max(45,Math.min(480,Number(meData?.profile?.availableHours||2)*60))}/></label><label>Length of each session<input name="sessionMinutes" type="number" min="15" max="180" defaultValue="45"/></label><button className="secondary" disabled={makeStudyPlan.isPending}>{makeStudyPlan.isPending?"Making plan…":"Make a study plan"}</button></form>:<p className="study-plan-note">Add an exam date before making a study plan.</p>}
          {makeStudyPlan.error&&<div className="form-error" role="alert">We couldn’t make that study plan. Check the exam date and daily study time.</div>}
          {studyPlan.isLoading?<div className="loading">Loading your study plan…</div>:studyPlan.error?<div className="error-state">We couldn’t load your study plan. Please try again.</div>:studyPlan.data?.sessions?.length?<div className="study-session-list">{studyPlan.data.sessions.map((session:any)=><article className={`study-session ${session.status==="COMPLETED"?"done":""}`} key={session.id}><time>{new Date(`${session.scheduledDate}T12:00:00`).toLocaleDateString(undefined,{weekday:"short",month:"short",day:"numeric"})}</time><div><strong>{session.type==="REVISION"?"🔁 Review":"📚 Study"} · {session.topicTitle}</strong><small>{session.durationMinutes} minutes</small></div><button className="secondary" disabled={session.status==="COMPLETED"||updateStudySession.isPending} onClick={()=>updateStudySession.mutate(session.id)}>{session.status==="COMPLETED"?"Finished ✓":"Mark finished"}</button></article>)}</div>:<Empty text={activeExam.subjects?.some((subject:any)=>subject.topics.length)?"No study sessions yet. Choose your daily study time to make a plan.":"Add topics to this exam before making a study plan."}/>}
          {studyPlan.data?.unscheduledTopics?.length>0&&<div className="unscheduled-study-topics"><strong>Not yet planned</strong><small>{studyPlan.data.unscheduledTopics.map((topic:any)=>topic.title).join(" · ")}</small></div>}
          {updateStudySession.error&&<div className="form-error" role="alert">We couldn’t save that session. Please try again.</div>}
        </section>
        {(create.error||remove.error||subjectCreate.error||subjectUpdate.error||subjectDelete.error||topicCreate.error||topicUpdate.error||topicDelete.error)&&<div className="form-error" role="alert">That change didn’t save. Please try again.</div>}
      </section>}
    </>}
  </div>;
}

function Journey() {
  const {data,isLoading,error}=useQuery({queryKey:["journey"],queryFn:()=>api("/journey")});
  const {data:history,isLoading:historyLoading,error:historyError}=useQuery({queryKey:["analytics"],queryFn:()=>api("/analytics")});
  const previousProgress=useRef<number|null>(null);
  const previousTarget=useRef<number|null>(null);
  const [dailyCelebration,setDailyCelebration]=useState(false);
  useEffect(()=>{
    if(isLoading||error||!data)return;
    const previous=previousProgress.current;
    const targetWasUnchanged=previousTarget.current===data.dailyTarget;
    previousProgress.current=data.todayProgress;
    previousTarget.current=data.dailyTarget;
    if(previous!==null&&targetWasUnchanged&&previous<data.dailyTarget&&data.todayProgress>=data.dailyTarget&&data.dailyTarget>0){
      setDailyCelebration(true);
      const timer=window.setTimeout(()=>setDailyCelebration(false),2600);
      return ()=>window.clearTimeout(timer);
    }
  },[data,isLoading,error]);
  if(isLoading)return <div className="page"><div className="loading">Loading your achievements…</div></div>;
  if(error)return <div className="page"><div className="error-state">We couldn’t load your achievements. Please try again.</div></div>;
  const targetProgress=data.dailyTarget?Math.min(100,Math.round(data.todayProgress/data.dailyTarget*100)):0;
  const streakProgress=data.nextMilestone?Math.min(100,Math.round(data.currentStreak/data.nextMilestone*100)):100;
  const historyDays=history?.trend||[];
  const maxFocusMinutes=Math.max(1,...historyDays.map((day:any)=>day.minutes));
  return <div className="page">
    <PageHeader title="🏆 My Achievements" subtitle="See the progress you’ve made and the habits you’re building."/>
    {dailyCelebration&&<Celebration message="🎉 Daily goal reached!" detail="Your progress is saved."/>}
    <div className="metric-grid"><Metric title="Points" value={data.points||0} tone="indigo"/><Metric title="Current streak 🔥" value={`${data.currentStreak||0} days`} tone="amber"/><Metric title="Longest streak" value={`${data.longestStreak||0} days`} tone="green"/><Metric title="Today’s progress" value={`${data.todayProgress||0} / ${data.dailyTarget||0}`} tone="rose"/></div>
    <section className="panel streak-panel"><div><span className="streak-flame">🔥</span><div><h2>Your streak</h2><p>{data.message||"A little progress adds up. Keep going."}</p></div></div><div className="streak-stats"><span>Next mark: {data.nextMilestone?`${data.nextMilestone} days`:"Keep it going"}</span><span>{data.nextMilestone?`${Math.max(0,data.nextMilestone-data.currentStreak)} days to go`:"All marks reached"}</span></div><div className="progress"><span style={{width:`${streakProgress}%`}}/></div></section>
    <section className="panel journey-history"><div className="panel-heading"><h2>Focus time this week</h2><span>Minutes each day</span></div>{historyLoading?<div className="loading">Loading your focus history…</div>:historyError?<div className="error-state">We couldn’t load your focus history.</div>:historyDays.map((day:any)=><div className="journey-bar-row" key={day.date}><span>{new Date(`${day.date}T12:00:00`).toLocaleDateString(undefined,{weekday:"short",month:"short",day:"numeric"})}</span><div className="progress"><span style={{width:`${day.minutes?Math.max(3,day.minutes/maxFocusMinutes*100):0}%`}}/></div><strong>{day.minutes} min</strong></div>)}</section>
    <section className="panel achievement-gallery"><div className="panel-heading"><h2>Badges</h2><span>{data.badges.filter((badge:any)=>badge.earned).length} of {data.badges.length} earned</span></div><div className="badge-grid">{data.badges.map((badge:any)=><article className={badge.earned?"achievement earned":"achievement"} key={badge.code}><strong>{badge.emoji}</strong><h3>{badge.title}</h3><p>{badge.description}</p><small>{badge.earned?"Earned ✓":"Keep going"}</small></article>)}</div></section>
    <section className="panel"><h2>Today’s goal</h2><p>{data.todayProgress||0} of {data.dailyTarget||0} points</p><div className="progress"><span style={{width:`${targetProgress}%`}}/></div><a href="/tasks">Open my tasks →</a></section>
  </div>;
}

function ProfileSectionHeading({icon,title,description,sectionId}:{icon:string;title:string;description:string;sectionId:string}) {
  return <div className="profile-section-heading"><span>{icon}</span><div><h2>{title}</h2><p>{description}</p></div><button type="button" className="secondary" onClick={()=>{const section=document.getElementById(sectionId);section?.scrollIntoView({behavior:"smooth",block:"start"});section?.querySelector<HTMLElement>("input,select,textarea")?.focus();}}>Edit</button></div>;
}

function Profile() {
  const {data,isLoading,error}=useQuery({queryKey:["me"],queryFn:()=>api("/me")});
  const qc=useQueryClient();
  const [primaryRole,setPrimaryRole]=useState("STUDENT");
  const [additionalRoles,setAdditionalRoles]=useState<string[]>([]);
  const [responsibilities,setResponsibilities]=useState("");
  const [roleDetails,setRoleDetails]=useState<Record<string,Record<string,string>>>({});
  const [dailyRoutines,setDailyRoutines]=useState<ProfileRoutine[]>([]);
  const [routineDayDrafts,setRoutineDayDrafts]=useState<Record<number,string>>({});
  const [workingDays,setWorkingDays]=useState<string[]>([]);
  const [routineDraft,setRoutineDraft]=useState({title:"",startTime:"08:00",endTime:"09:00",days:"Monday, Tuesday, Wednesday, Thursday, Friday",category:"PERSONAL",role:""});
  const [formError,setFormError]=useState("");
  useEffect(()=>{
    if(!data?.profile)return;
    const saved=data.profile;
    const savedDetails={...(saved.roleDetails||{})};
    savedDetails.STUDENT={...(savedDetails.STUDENT||{}),qualification:savedDetails.STUDENT?.qualification??saved.qualification??"",course:savedDetails.STUDENT?.course??saved.course??"",collegeName:savedDetails.STUDENT?.collegeName??saved.collegeName??"",academicYear:savedDetails.STUDENT?.academicYear??saved.academicYear??""};
    savedDetails.WORKING_PROFESSIONAL={...(savedDetails.WORKING_PROFESSIONAL||{}),jobTitle:savedDetails.WORKING_PROFESSIONAL?.jobTitle??saved.jobTitle??"",companyName:savedDetails.WORKING_PROFESSIONAL?.companyName??saved.companyName??""};
    setPrimaryRole(saved.primaryRole||"OTHER");
    setAdditionalRoles(saved.additionalRoles||[]);
    setResponsibilities(saved.responsibilities||"");
    setRoleDetails(savedDetails);
    setDailyRoutines(saved.dailyRoutines||[]);
    setRoutineDayDrafts({});
    setWorkingDays(saved.workingDays?.length?saved.workingDays:(saved.institutionStart||saved.institutionEnd?weekdays:[]));
  },[data]);
  const activeRoles=[primaryRole,...additionalRoles.filter(role=>role!==primaryRole)];
  const update=useMutation({mutationFn:(body:any)=>api("/me",{method:"PATCH",body:JSON.stringify(body)}),onSuccess:(saved)=>{
    qc.setQueryData(["me"],saved);
    qc.invalidateQueries({queryKey:["dashboard"]});
    qc.invalidateQueries({queryKey:["planner"]});
    qc.invalidateQueries({queryKey:["weekly"]});
  }});
  function submit(e:FormEvent<HTMLFormElement>){
    e.preventDefault();
    const f=new FormData(e.currentTarget);
    const institutionStart=String(f.get("institutionStart")||"");
    const institutionEnd=String(f.get("institutionEnd")||"");
    if((institutionStart||institutionEnd)&&(!institutionStart||!institutionEnd||!workingDays.length)){
      setFormError("Add both regular start and end times, and choose at least one day.");
      return;
    }
    const routinesToSave=dailyRoutines.map((routine,index)=>({
      ...routine,
      days:routineDayDrafts[index]===undefined?routine.days:parseRoutineDays(routineDayDrafts[index])
    }));
    const invalidRoutineDays=Object.values(routineDayDrafts).some(value=>{
      const entries=value.split(",").map(day=>day.trim()).filter(Boolean);
      return !entries.length||parseRoutineDays(value).length!==entries.length;
    });
    if(invalidRoutineDays||routinesToSave.some(routine=>!routine.title.trim()||!routine.days.length||routine.endTime<=routine.startTime)){
      setFormError("Check each routine has a name, valid times, and at least one day.");
      return;
    }
    setFormError("");
    update.mutate({name:String(f.get("name")),profile:{
      ageRange:String(f.get("ageRange")||""),      wakeTime:String(f.get("wakeTime")),sleepTime:String(f.get("sleepTime")),timeZone:String(f.get("timeZone")),planningStyle:String(f.get("planningStyle")),
      breakPreference:String(f.get("breakPreference")),dailyTaskTarget:Number(f.get("dailyTaskTarget")||3),
      primaryRole,additionalRoles:additionalRoles.filter(role=>role!==primaryRole),responsibilities,roleDetails,dailyRoutines:routinesToSave,workingDays,
      qualification:roleDetails.STUDENT?.qualification||"",course:roleDetails.STUDENT?.course||"",collegeName:roleDetails.STUDENT?.collegeName||"",academicYear:roleDetails.STUDENT?.academicYear||"",
      institutionStart,institutionEnd,availableHours:String(f.get("availableHours")||""),
      preferredTime:String(f.get("preferredTime")||""),quietHoursStart:String(f.get("quietHoursStart")||""),quietHoursEnd:String(f.get("quietHoursEnd")||""),
      goals:String(f.get("goals")||""),interests:f.getAll("interests").map(String),
      remindersEnabled:f.get("remindersEnabled")==="on",
      jobTitle:roleDetails.WORKING_PROFESSIONAL?.jobTitle||"",companyName:roleDetails.WORKING_PROFESSIONAL?.companyName||""
    }});
  }
  function addRoutine(){
    const days=parseRoutineDays(routineDraft.days);
    const dayEntries=routineDraft.days.split(",").map(day=>day.trim()).filter(Boolean);
    if(!routineDraft.title.trim()||!routineDraft.startTime||!routineDraft.endTime||routineDraft.endTime<=routineDraft.startTime||!days.length||days.length!==dayEntries.length){
      setFormError("Add a routine name, valid times, and at least one weekday.");
      return;
    }
    setDailyRoutines(current=>[...current,{title:routineDraft.title.trim(),startTime:routineDraft.startTime,endTime:routineDraft.endTime,days,category:routineDraft.category,role:routineDraft.role||null}]);
    setRoutineDraft(current=>({...current,title:""}));
    setFormError("");
  }
  function updateRoutine(index:number, changes:Partial<ProfileRoutine>){
    setDailyRoutines(current=>current.map((routine,routineIndex)=>routineIndex===index?{...routine,...changes}:routine));
  }
  function removeRoutine(index:number){
    setDailyRoutines(current=>current.filter((_routine,routineIndex)=>routineIndex!==index));
    setRoutineDayDrafts(current=>Object.fromEntries(Object.entries(current).filter(([key])=>Number(key)!==index).map(([key,value])=>[Number(key)>index?Number(key)-1:Number(key),value])));
  }
  if(isLoading)return <div className="page"><div className="loading">Loading your profile…</div></div>;
  if(error)return <div className="page"><div className="error-state">We couldn’t load your profile. Please try again.</div></div>;
  const profile=data.profile||{};
  const isStudent=primaryRole==="STUDENT";
  const dayRoleLabel=isStudent?"class":primaryRole==="WORKING_PROFESSIONAL"?"work":"regular";
  const selectedInterests:string[]=Array.isArray(profile.interests)?profile.interests:[];
  const customSavedInterests=selectedInterests.filter(value=>!interestOptions.some(([option])=>option===value));
  const completionChecks=[
    data.name,
    primaryRole,
    profile.ageRange,
    profile.wakeTime,
    profile.sleepTime,
    profile.availableHours,
    profile.preferredTime,
    workingDays.length>0,
    dailyRoutines.length>0,
    profile.goals,
    selectedInterests.length>0,
    profile.planningStyle,
    profile.breakPreference,
    profile.remindersEnabled!==false,
  ];
  const profileCompletion=Math.round(completionChecks.filter(Boolean).length/completionChecks.length*100);
  const completionSuggestions=[
    !profile.wakeTime&&!profile.sleepTime?"Add your usual sleep routine":"",
    !workingDays.length?"Add your regular work or study days":"",
    !profile.goals?"Add one goal you want to work toward":"",
    !selectedInterests.length?"Choose an interest to personalize suggestions":"",
  ].filter(Boolean);
  return <div className="page">
    <section className="profile-hero">
      <div className="profile-user">
        <div className="profile-avatar">{data.name.split(/\s+/).map((part:string)=>part.charAt(0)).slice(0,2).join("").toUpperCase()}</div>
        <div className="profile-identity"><span>Personal dashboard</span><h1>{data.name}</h1><p>{data.email}</p><div className="profile-role-list"><strong>{roleLabel(primaryRole)}</strong>{additionalRoles.map(role=><span key={role}>{roleLabel(role)}</span>)}</div></div>
      </div>
      <div className="profile-intro"><span>Welcome to Liflow</span><h2>Your Personal Dashboard</h2><p>Your profile helps Liflow understand your routine and create a daily plan that works for you.</p></div>
      <button className="profile-completion profile-completion-button" type="button" onClick={()=>document.getElementById("profile-routine")?.scrollIntoView({behavior:"smooth",block:"start"})}>
        <div className="profile-completion-ring" style={{"--completion":`${profileCompletion}%`} as CSSProperties}><strong>{profileCompletion}%</strong></div>
        <div><h2>Profile Completion</h2><p>Complete your profile to make your daily plans more personal.</p></div>
      </button>
    </section>
    {completionSuggestions.length>0&&<div className="profile-suggestions"><strong>Suggested next steps</strong><span>{completionSuggestions.slice(0,2).join(" · ")}</span></div>}
    <form className="settings-form" onSubmit={submit}>
      <section id="profile-roles" className="panel profile-form-section"><ProfileSectionHeading icon="🧩" title="Roles and interests" description="Choose the roles that shape your planner." sectionId="profile-roles"/><div className="form-grid"><label>Your main role<select value={primaryRole} onChange={event=>setPrimaryRole(event.target.value)}>{roleOptions.map(role=><option key={role.value} value={role.value}>{role.label}</option>)}</select></label></div><fieldset className="role-choice-fieldset"><legend>Other roles</legend><div className="role-choice-grid">{roleOptions.filter(role=>role.value!==primaryRole).map(role=><label key={role.value}><input type="checkbox" checked={additionalRoles.includes(role.value)} onChange={event=>setAdditionalRoles(current=>event.target.checked?[...current,role.value]:current.filter(value=>value!==role.value))}/>{role.label}</label>)}</div></fieldset></section>
      <section id="profile-personal" className="panel profile-form-section"><ProfileSectionHeading icon="👤" title="Personal information" description="Keep your name, age range and role-specific details current." sectionId="profile-personal"/><div className="form-grid"><label>Your name<input name="name" defaultValue={data.name} required placeholder="Your name"/></label><label>Email address<input value={data.email} disabled/></label><label>Age range (optional)<select name="ageRange" defaultValue={profile.ageRange||""}><option value="">Prefer not to say</option><option value="UNDER_18">Under 18</option><option value="18_24">18–24</option><option value="25_34">25–34</option><option value="35_44">35–44</option><option value="45_54">45–54</option><option value="55_PLUS">55+</option></select></label></div>{activeRoles.map(role=><section className="role-details-group" key={role}><h3>{roleLabel(role)}</h3><div className="form-grid">{(roleDetailFields[role]||[]).map(field=><label key={field.key}>{field.label}<input value={roleDetails[role]?.[field.key]||""} onChange={event=>setRoleDetails(current=>({...current,[role]:{...(current[role]||{}),[field.key]:event.target.value}}))} placeholder={field.placeholder}/></label>)}</div></section>)}<label className="profile-wide-field">Anything else you’d like us to plan around? (optional)<textarea value={responsibilities} onChange={event=>setResponsibilities(event.target.value)} rows={2} placeholder="Example: Regular appointments or personal responsibilities"/></label></section>
      <section id="profile-routine" className="panel profile-form-section"><ProfileSectionHeading icon="🌅" title="Daily routine and planning preferences" description="Set the rhythm, availability and break preferences that fit your day." sectionId="profile-routine"/><div className="form-grid"><label>Wake-up time<input name="wakeTime" type="time" defaultValue={profile.wakeTime||""}/></label><label>Bedtime<input name="sleepTime" type="time" defaultValue={profile.sleepTime||""}/></label><label>Time zone<input name="timeZone" defaultValue={profile.timeZone||Intl.DateTimeFormat().resolvedOptions().timeZone}/></label><label>Planning style<select name="planningStyle" defaultValue={profile.planningStyle||"BALANCED"}><option value="BALANCED">Balanced</option><option value="FLEXIBLE">Flexible</option><option value="STRICT">Structured</option></select></label><label>Preferred breaks<select name="breakPreference" defaultValue={profile.breakPreference||"FLEXIBLE"}><option value="FLEXIBLE">I’ll decide as I go</option><option value="25_5">Short break every 25 minutes</option><option value="50_10">Short break every 50 minutes</option></select></label><label>Daily task target<input name="dailyTaskTarget" type="number" min="1" max="20" defaultValue={profile.dailyTaskTarget||3}/></label><label>Available hours each day<input name="availableHours" type="number" min="1" max="24" defaultValue={profile.availableHours||""}/></label><label>Best time to {isStudent?"study":"work or take care of your priorities"}<select name="preferredTime" defaultValue={profile.preferredTime||"Morning"}><option>Morning</option><option>Afternoon</option><option>Evening</option><option>Night</option></select></label><label>Quiet time starts<input name="quietHoursStart" type="time" defaultValue={profile.quietHoursStart||"22:00"}/></label><label>Quiet time ends<input name="quietHoursEnd" type="time" defaultValue={profile.quietHoursEnd||"08:00"}/></label><label>{dayRoleLabel[0].toUpperCase()+dayRoleLabel.slice(1)} hours start<input name="institutionStart" type="time" defaultValue={profile.institutionStart||""}/></label><label>{dayRoleLabel[0].toUpperCase()+dayRoleLabel.slice(1)} hours end<input name="institutionEnd" type="time" defaultValue={profile.institutionEnd||""}/></label></div><fieldset className="role-choice-fieldset"><legend>Days these regular hours apply</legend><div className="role-choice-grid">{weekdays.map(day=><label key={day}><input type="checkbox" checked={workingDays.includes(day)} onChange={event=>setWorkingDays(current=>event.target.checked?[...current,day]:current.filter(value=>value!==day))}/>{day}</label>)}</div></fieldset><small>We hold reminders during quiet time. Set the same start and end time to turn it off.</small></section>
      <section id="profile-routines" className="panel profile-form-section">
        <ProfileSectionHeading icon="🗓️" title="Regular routines" description="Add classes, appointments, care and household activities that repeat." sectionId="profile-routines"/>
        {dailyRoutines.map((routine,index)=><div className="profile-routine-row" key={`${routine.title}-${index}`}>
          <label>Routine name<input value={routine.title} onChange={event=>updateRoutine(index,{title:event.target.value})}/></label>
          <label>Starts<input type="time" value={routine.startTime} onChange={event=>updateRoutine(index,{startTime:event.target.value})}/></label>
          <label>Ends<input type="time" value={routine.endTime} onChange={event=>updateRoutine(index,{endTime:event.target.value})}/></label>
          <label>Days<input value={routineDayDrafts[index]??routine.days.join(", ")} onChange={event=>setRoutineDayDrafts(current=>({...current,[index]:event.target.value}))} onBlur={event=>{const entries=event.target.value.split(",").map(day=>day.trim()).filter(Boolean);const days=parseRoutineDays(event.target.value);if(entries.length&&days.length===entries.length){updateRoutine(index,{days});setRoutineDayDrafts(current=>{const next={...current};delete next[index];return next});setFormError("")}else setFormError("Use full weekday names separated by commas.")}} placeholder="Monday, Wednesday"/></label>
          <label>Area<select value={routine.category} onChange={event=>updateRoutine(index,{category:event.target.value})}><option value="EDUCATION">Education</option><option value="WORK">Work</option><option value="BUSINESS">Business</option><option value="HOUSEHOLD">Household</option><option value="HEALTH">Health</option><option value="PERSONAL">Personal</option><option value="FINANCE">Finance</option><option value="HOBBIES">Hobbies</option><option value="OTHER">Other</option></select></label>
          <label>Role<select value={routine.role||""} onChange={event=>updateRoutine(index,{role:event.target.value||null})}><option value="">All roles</option>{activeRoles.map(role=><option key={role} value={role}>{roleLabel(role)}</option>)}</select></label>
          <button type="button" className="secondary" onClick={()=>removeRoutine(index)}>Remove</button>
        </div>)}
        <div className="profile-routine-add">
          <label>Routine name<input value={routineDraft.title} onChange={event=>setRoutineDraft(current=>({...current,title:event.target.value}))} placeholder="Example: Prepare dinner"/></label>
          <label>Starts<input type="time" value={routineDraft.startTime} onChange={event=>setRoutineDraft(current=>({...current,startTime:event.target.value}))}/></label>
          <label>Ends<input type="time" value={routineDraft.endTime} onChange={event=>setRoutineDraft(current=>({...current,endTime:event.target.value}))}/></label>
          <label>Days<input value={routineDraft.days} onChange={event=>setRoutineDraft(current=>({...current,days:event.target.value}))} placeholder="Monday, Wednesday"/></label>
          <label>Area<select value={routineDraft.category} onChange={event=>setRoutineDraft(current=>({...current,category:event.target.value}))}><option value="EDUCATION">Education</option><option value="WORK">Work</option><option value="BUSINESS">Business</option><option value="HOUSEHOLD">Household</option><option value="HEALTH">Health</option><option value="PERSONAL">Personal</option><option value="FINANCE">Finance</option><option value="HOBBIES">Hobbies</option><option value="OTHER">Other</option></select></label>
          <label>Role<select value={routineDraft.role} onChange={event=>setRoutineDraft(current=>({...current,role:event.target.value}))}><option value="">All roles</option>{activeRoles.map(role=><option key={role} value={role}>{roleLabel(role)}</option>)}</select></label>
          <button type="button" className="secondary" onClick={addRoutine}>Add routine</button>
        </div>
        <small>Enter days separated by commas. Example: Monday, Wednesday, Friday.</small>
      </section>
      <section id="profile-goals" className="panel profile-form-section">
        <ProfileSectionHeading icon="🎯" title="Goals and interests" description="Tell us what matters so suggestions stay useful." sectionId="profile-goals"/>
        <label className="profile-wide-field">What would you like to achieve?<textarea name="goals" defaultValue={profile.goals||""} rows={3} placeholder="Share a few goals or priorities (optional)"/></label>
        <fieldset className="role-choice-fieldset"><legend>Interests</legend><div className="role-choice-grid">{interestOptions.map(([value,label])=><label key={value}><input type="checkbox" name="interests" value={value} defaultChecked={selectedInterests.includes(value)}/>{label}</label>)}{customSavedInterests.map(value=><label key={value}><input type="checkbox" name="interests" value={value} defaultChecked/>{value}</label>)}</div></fieldset>
      </section>
      <section id="profile-notifications" className="panel profile-form-section">
        <ProfileSectionHeading icon="🔔" title="Notification preferences" description="Choose whether helpful planner reminders should be created." sectionId="profile-notifications"/>
        <label className="onboarding-choice"><input type="checkbox" name="remindersEnabled" defaultChecked={profile.remindersEnabled!==false}/>Send me planner reminders</label>
      </section>
      {formError&&<div className="form-error" role="alert">{formError}</div>}{update.isSuccess&&<div className="success-state" role="status">Your profile was saved.</div>}{update.error&&<div className="form-error" role="alert">We couldn’t save your profile. Please check the role and routine details.</div>}<button className="primary" disabled={update.isPending}>{update.isPending?"Saving…":"Save profile"}</button>
    </form>
  </div>;
}

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth";
import Login from "./pages/Login";
import Sessions from "./pages/Sessions";
import NewSession from "./pages/NewSession";
import SessionDetail from "./pages/SessionDetail";
import AuditLog from "./pages/AuditLog";
import Users from "./pages/Users";
import Glossary from "./pages/Glossary";
import Search from "./pages/Search";
import Patients from "./pages/Patients";
import PatientProfile from "./pages/PatientProfile";
import Rules from "./pages/Rules";
import "./styles.css";

function Shell() {
  const { user, loading, logout } = useAuth();
  if (loading) return <div className="center muted">Loading…</div>;
  if (!user) return <Login />;
  const home = user.role === "admin" ? "/audit" : "/sessions";
  return (
    <>
      <header className="topbar">
        <Link to={home} className="brand">HIN <span>Recorder</span></Link>
        <nav>
          {user.role !== "admin" && <NavLink to="/sessions">Sessions</NavLink>}
          {user.role !== "admin" && <NavLink to="/patients">Patients</NavLink>}
          {user.role !== "admin" && <NavLink to="/rules">Rules</NavLink>}
          {user.role !== "admin" && <NavLink to="/search">Search</NavLink>}
          {user.role === "admin" && <NavLink to="/audit">Audit log</NavLink>}
          {user.role === "admin" && <NavLink to="/users">Users</NavLink>}
          <NavLink to="/glossary">Glossary</NavLink>
        </nav>
        <div className="who">
          <span>{user.full_name}</span><span className="pill">{user.role}</span>
          <button className="link" onClick={logout}>Sign out</button>
        </div>
      </header>
      <div className="synthetic-banner">Synthetic data only. Do not record real patients.</div>
      <main>
        <Routes>
          {user.role !== "admin" && <>
            <Route path="/sessions" element={<Sessions />} />
            <Route path="/sessions/:id" element={<SessionDetail />} />
            <Route path="/search" element={<Search />} />
            <Route path="/patients" element={<Patients />} />
            <Route path="/patients/:id" element={<PatientProfile />} />
            <Route path="/rules" element={<Rules />} />
          </>}
          {user.role === "clinician" && <Route path="/sessions/new" element={<NewSession />} />}
          {user.role === "admin" && <>
            <Route path="/audit" element={<AuditLog />} />
            <Route path="/users" element={<Users />} />
          </>}
          <Route path="/glossary" element={<Glossary />} />
          <Route path="*" element={<Navigate to={home} replace />} />
        </Routes>
      </main>
    </>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider><Shell /></AuthProvider>
    </BrowserRouter>
  </StrictMode>,
);

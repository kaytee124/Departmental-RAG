import React from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth.jsx";
import PortalLayout from "./PortalLayout.jsx";
import LoginPage from "./pages/LoginPage.jsx";
import HomePage from "./pages/HomePage.jsx";
import AssistantPage from "./pages/AssistantPage.jsx";
import LibraryPage from "./pages/LibraryPage.jsx";
import ReportsPage from "./pages/ReportsPage.jsx";
import ReconciliationPage from "./pages/ReconciliationPage.jsx";
import RunDetailPage from "./pages/RunDetailPage.jsx";
import AdminHome from "./pages/admin/AdminHome.jsx";
import UsersPage from "./pages/admin/UsersPage.jsx";
import DepartmentsPage from "./pages/admin/DepartmentsPage.jsx";
import RolesPage from "./pages/admin/RolesPage.jsx";
import ConsoleApp from "../App.jsx";
import "./portal.css";

function RequireAuth({ children }) {
  const { auth } = useAuth();
  const location = useLocation();
  if (!auth) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return children;
}

function StaffOnly({ children }) {
  const { isAdmin } = useAuth();
  return isAdmin ? <Navigate to="/" replace /> : children;
}

function RAOnly({ children }) {
  const { isRA } = useAuth();
  return isRA ? children : <Navigate to="/" replace />;
}

function AdminOnly({ children }) {
  const { isAdmin } = useAuth();
  return isAdmin ? children : <Navigate to="/" replace />;
}

function Routed() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/console/*" element={<ConsoleApp />} />
      <Route
        element={
          <RequireAuth>
            <PortalLayout />
          </RequireAuth>
        }
      >
        <Route index element={<HomePage />} />
        <Route path="assistant" element={<StaffOnly><AssistantPage /></StaffOnly>} />
        <Route path="assistant/:conversationId" element={<StaffOnly><AssistantPage /></StaffOnly>} />
        <Route path="library" element={<StaffOnly><LibraryPage /></StaffOnly>} />
        <Route path="library/:docName" element={<StaffOnly><LibraryPage /></StaffOnly>} />
        <Route path="reports" element={<StaffOnly><ReportsPage /></StaffOnly>} />
        <Route path="reconciliation" element={<RAOnly><ReconciliationPage /></RAOnly>} />
        <Route path="reconciliation/runs/:runId" element={<RAOnly><RunDetailPage /></RAOnly>} />
        <Route path="admin" element={<AdminOnly><AdminHome /></AdminOnly>} />
        <Route path="admin/users" element={<AdminOnly><UsersPage /></AdminOnly>} />
        <Route path="admin/departments" element={<AdminOnly><DepartmentsPage /></AdminOnly>} />
        <Route path="admin/roles" element={<AdminOnly><RolesPage /></AdminOnly>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function PortalApp() {
  return (
    <AuthProvider>
      <Routed />
    </AuthProvider>
  );
}

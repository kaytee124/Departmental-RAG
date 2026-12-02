import React from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { BRAND, departmentLabel, displayName, initials } from "./brand.js";
import { useAuth } from "./auth.jsx";

const Icon = ({ d }) => (
  <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d={d} />
  </svg>
);

const ICONS = {
  home: "M3 11l9-8 9 8v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z",
  chat: "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z",
  book: "M4 4h7a3 3 0 0 1 3 3v13a2 2 0 0 0-2-2H4zM20 4h-7a3 3 0 0 0-3 3v13a2 2 0 0 1 2-2h8z",
  file: "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h6",
  recon: "M4 7h16M4 12h10M4 17h7M18 15l2 2 4-4",
  admin: "M12 3l8 4v5c0 5-3.5 8-8 9-4.5-1-8-4-8-9V7zM9 12l2 2 4-4",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8",
  building: "M3 21h18M5 21V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16M9 7h2M13 7h2M9 11h2M13 11h2M9 15h2M13 15h2",
  key: "M21 2l-2 2m-7.6 7.6a5 5 0 1 1-7.1 7.1 5 5 0 0 1 7.1-7.1zm0 0L19 3m-3 3l2 2",
};

export default function PortalLayout() {
  const { user, department, isAdmin, isRA, signOut } = useAuth();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const mainRef = React.useRef(null);
  const [menuOpen, setMenuOpen] = React.useState(false);

  React.useEffect(() => {
    mainRef.current?.scrollTo({ top: 0 });
    setMenuOpen(false);
  }, [pathname]);

  const nav = isAdmin
    ? [
        { to: "/", label: "Home", icon: "home", end: true },
        { to: "/admin/users", label: "Users", icon: "users" },
        { to: "/admin/departments", label: "Departments", icon: "building" },
        { to: "/admin/roles", label: "Roles & access", icon: "key" },
      ]
    : [
        { to: "/", label: "Home", icon: "home", end: true },
        { to: "/assistant", label: "Assistant", icon: "chat" },
        { to: "/library", label: "Knowledge library", icon: "book" },
        { to: "/reports", label: "My reports", icon: "file" },
        ...(isRA ? [{ to: "/reconciliation", label: "Reconciliation", icon: "recon" }] : []),
      ];

  return (
    <div className="pt">
      <header className="pt-topbar">
        <NavLink to="/" className="pt-brand">
          <span className="pt-mark">{BRAND.mark}</span>
          <span>
            <span className="pt-brand-name">{BRAND.name}</span>
            <span className="pt-brand-tag">{BRAND.tagline}</span>
          </span>
        </NavLink>
        <div className="pt-topbar-right">
          <span className="pt-dept">{departmentLabel(department)}</span>
          <div className="pt-usermenu">
            <button className="pt-avatar-btn" onClick={() => setMenuOpen((o) => !o)} aria-haspopup="menu">
              <span className="pt-avatar">{initials(user)}</span>
              <span className="pt-username">{displayName(user)}</span>
            </button>
            {menuOpen ? (
              <div className="pt-menu" role="menu" onMouseLeave={() => setMenuOpen(false)}>
                <div className="pt-menu-head">
                  <strong>{displayName(user)}</strong>
                  <small>{departmentLabel(department)}</small>
                </div>
                <button
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    signOut();
                    navigate("/login");
                  }}
                >
                  Sign out
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </header>
      <div className="pt-body">
        <nav className="pt-nav">
          {nav.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `pt-nav-item${isActive ? " active" : ""}`}
            >
              <Icon d={ICONS[item.icon]} />
              <span>{item.label}</span>
            </NavLink>
          ))}
          <div className="pt-nav-foot">
            <small>{BRAND.company}</small>
          </div>
        </nav>
        <main className="pt-main" ref={mainRef}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}

import React from "react";
import { loadAuth, onAuthChange, saveAuth } from "../api/client.js";

const AuthContext = React.createContext(null);

export function AuthProvider({ children }) {
  const [auth, setAuth] = React.useState(loadAuth());
  React.useEffect(() => onAuthChange(setAuth), []);
  const value = React.useMemo(() => {
    const identity = auth?.identity || null;
    const permissions = identity?.permissions || [];
    return {
      auth,
      identity,
      permissions,
      user: identity?.user || null,
      department: identity?.department || null,
      isAdmin: !!auth && !identity?.department,
      isRA: identity?.department === "revenue_assurance",
      can: (perm) => permissions.includes(perm),
      signOut: () => saveAuth(null),
    };
  }, [auth]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  return React.useContext(AuthContext);
}

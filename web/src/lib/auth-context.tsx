import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import type { Role } from "./contracts";
import { apiClient, getAuthToken } from "./api-client";
import { ROLE_ACTORS } from "./mock-data";

export interface AuthState {
  role: Role;
  actorId: string;
  token: string | null;
  permissions: string[];
  switching: boolean;
  switchRole: (nextRole: Role) => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [role, setRole] = useState<Role>("sre");
  const [actorId, setActorId] = useState<string>(ROLE_ACTORS.sre.actorId);
  const [permissions, setPermissions] = useState<string[]>(ROLE_ACTORS.sre.permissions);
  const [token, setToken] = useState<string | null>(() => {
    const initial = `mock-jwt-sre-${ROLE_ACTORS.sre.actorId}`;
    return getAuthToken() ?? initial;
  });
  const [switching, setSwitching] = useState(false);

  const switchRole = useCallback(async (nextRole: Role) => {
    setSwitching(true);
    try {
      const res = await apiClient.switchRole(nextRole);
      setRole(res.role);
      setActorId(res.actor_id);
      setPermissions(res.permissions);
      setToken(res.token);
    } finally {
      setSwitching(false);
    }
  }, []);

  return (
    <AuthContext.Provider value={{ role, actorId, token, permissions, switching, switchRole }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}

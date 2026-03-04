"use client";

import React, { createContext, useContext, useState, useEffect, useCallback, useRef } from "react";
import { useRouter, usePathname } from "next/navigation";
import { api, refreshAccessToken } from "../lib/api";

const AuthContext = createContext();

// Refresh 5 minutes before the 60-min access token expires
const REFRESH_INTERVAL_MS = 55 * 60 * 1000;

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const refreshTimer = useRef(null);

  const router = useRouter();
  const pathname = usePathname();

  // ── Logout ───────────────────────────────────────────────────────────────

  const logout = useCallback((redirect = true) => {
    localStorage.removeItem("access_token");
    localStorage.removeItem("refresh_token");
    setUser(null);
    setIsAuthenticated(false);
    if (refreshTimer.current) {
      clearInterval(refreshTimer.current);
      refreshTimer.current = null;
    }
    if (redirect) {
      router.push("/login");
    }
  }, [router]);

  // ── Proactive Token Refresh ──────────────────────────────────────────────

  const startRefreshTimer = useCallback(() => {
    // Clear any existing timer
    if (refreshTimer.current) {
      clearInterval(refreshTimer.current);
    }

    refreshTimer.current = setInterval(async () => {
      const newToken = await refreshAccessToken();
      if (!newToken) {
        // Refresh token is dead — force logout
        logout();
      }
    }, REFRESH_INTERVAL_MS);
  }, [logout]);

  // ── Initial Auth Check ───────────────────────────────────────────────────

  useEffect(() => {
    const checkAuth = async () => {
      const token = localStorage.getItem("access_token");
      if (token) {
        try {
          // Verify token by fetching user profile
          const userData = await api.get("/auth/me");
          setUser(userData);
          setIsAuthenticated(true);
          startRefreshTimer();
        } catch (error) {
          console.error("Token verification failed:", error);
          logout(false); // Silent logout on load failure
        }
      }
      setIsLoading(false);
    };

    checkAuth();

    // Listen for global 401s fired by api.js (after refresh also failed)
    const handleUnauthorized = () => {
      logout();
    };

    window.addEventListener("auth:unauthorized", handleUnauthorized);
    return () => {
      window.removeEventListener("auth:unauthorized", handleUnauthorized);
      if (refreshTimer.current) {
        clearInterval(refreshTimer.current);
      }
    };
  }, [logout, startRefreshTimer]);

  // ── Protected Routes ─────────────────────────────────────────────────────

  useEffect(() => {
    if (!isLoading) {
      const isProtectedRoute = pathname.startsWith("/dashboard");
      const isAuthRoute = pathname === "/login" || pathname === "/register";

      if (isProtectedRoute && !isAuthenticated) {
        router.push("/login");
      } else if (isAuthRoute && isAuthenticated) {
        router.push("/dashboard");
      }
    }
  }, [isAuthenticated, isLoading, pathname, router]);

  // ── Login ────────────────────────────────────────────────────────────────

  const login = async (email, password) => {
    try {
      const data = await api.post("/auth/login", { email, password });

      localStorage.setItem("access_token", data.access_token);
      localStorage.setItem("refresh_token", data.refresh_token);

      const userData = await api.get("/auth/me");
      setUser(userData);
      setIsAuthenticated(true);
      startRefreshTimer();
      router.push("/dashboard");
      return { success: true };
    } catch (error) {
      return { success: false, error: error.message };
    }
  };

  // ── Register ─────────────────────────────────────────────────────────────

  const register = async (userData) => {
    try {
      const { email, password, firstName, lastName, experience } = userData;
      await api.post("/auth/register", {
        email,
        password,
        first_name: firstName,
        last_name: lastName,
        experience,
      });
      // If successful, log them right in
      return await login(email, password);
    } catch (error) {
      return { success: false, error: error.message };
    }
  };

  return (
    <AuthContext.Provider value={{ user, isAuthenticated, isLoading, login, register, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);

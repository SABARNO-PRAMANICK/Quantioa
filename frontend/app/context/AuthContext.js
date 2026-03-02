"use client";

import React, { createContext, useContext, useState, useEffect, useCallback } from "react";
import { useRouter, usePathname } from "next/navigation";
import { api } from "../lib/api";

const AuthContext = createContext();

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  
  const router = useRouter();
  const pathname = usePathname();

  const logout = useCallback((redirect = true) => {
    localStorage.removeItem("access_token");
    localStorage.removeItem("refresh_token");
    setUser(null);
    setIsAuthenticated(false);
    if (redirect) {
      router.push("/login");
    }
  }, [router]);

  // On mount, check if tokens exist and validate them
  useEffect(() => {
    const checkAuth = async () => {
      const token = localStorage.getItem("access_token");
      if (token) {
        try {
          // Verify token by fetching user profile
          const userData = await api.get("/auth/me");
          setUser(userData);
          setIsAuthenticated(true);
        } catch (error) {
          console.error("Token verification failed:", error);
          logout(false); // Silent logout on load failure
        }
      }
      setIsLoading(false);
    };

    checkAuth();
    
    // Listen for global 401s fired by our api.js fetch wrapper
    const handleUnauthorized = () => {
      logout();
    };
    
    window.addEventListener('auth:unauthorized', handleUnauthorized);
    return () => window.removeEventListener('auth:unauthorized', handleUnauthorized);
  }, [logout]);

  // Protected Routes enforcement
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


  const login = async (email, password) => {
    try {
      const data = await api.post("/auth/login", { email, password });
      
      localStorage.setItem("access_token", data.access_token);
      localStorage.setItem("refresh_token", data.refresh_token);
      
      const userData = await api.get("/auth/me");
      setUser(userData);
      setIsAuthenticated(true);
      router.push("/dashboard");
      return { success: true };
    } catch (error) {
      return { success: false, error: error.message };
    }
  };

  const register = async (userData) => {
    try {
      const { email, password, firstName, lastName, experience } = userData;
      await api.post("/auth/register", { 
        email, 
        password, 
        first_name: firstName, 
        last_name: lastName, 
        experience 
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

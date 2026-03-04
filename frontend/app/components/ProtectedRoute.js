"use client";

import { useAuth } from "../context/AuthContext";
import { useRouter } from "next/navigation";
import { useEffect, useRef } from "react";
import styles from "./ProtectedRoute.module.css";

/**
 * ProtectedRoute — production-grade auth gate for any route subtree.
 *
 * Behaviour:
 *  1. While auth status is resolving (`isLoading`) → render a full-screen
 *     branded loading spinner to prevent flashing unauthorized content.
 *  2. Once resolved, if NOT authenticated → redirect to /login and render nothing.
 *  3. If authenticated → render children immediately.
 *
 * Edge cases handled:
 *  - Double redirect prevention via `hasRedirected` ref
 *  - Ref resets when user re-authenticates (prevents stuck state)
 *  - SSR-safe (all browser APIs accessed inside useEffect)
 *
 * Usage:
 *   <ProtectedRoute>{children}</ProtectedRoute>
 */
export default function ProtectedRoute({ children }) {
  const { isAuthenticated, isLoading } = useAuth();
  const router = useRouter();
  const hasRedirected = useRef(false);

  // Reset redirect ref when auth state changes (e.g., user logs back in)
  useEffect(() => {
    if (isAuthenticated) {
      hasRedirected.current = false;
    }
  }, [isAuthenticated]);

  useEffect(() => {
    if (!isLoading && !isAuthenticated && !hasRedirected.current) {
      hasRedirected.current = true;
      router.replace("/login");
    }
  }, [isLoading, isAuthenticated, router]);

  // ── Loading gate ──────────────────────────────────────────────────────────
  if (isLoading) {
    return (
      <div className={styles.loadingScreen} role="status" aria-label="Verifying credentials">
        <div className={styles.spinnerContainer}>
          <div className={styles.spinner} />
          <div className={styles.brandMark}>Q</div>
        </div>
        <p className={styles.loadingText}>Verifying credentials…</p>
      </div>
    );
  }

  // ── Unauthorized — render nothing while redirect fires ────────────────────
  if (!isAuthenticated) {
    return (
      <div className={styles.loadingScreen} role="status" aria-label="Redirecting">
        <div className={styles.spinnerContainer}>
          <div className={styles.spinner} />
          <div className={styles.brandMark}>Q</div>
        </div>
        <p className={styles.loadingText}>Redirecting to login…</p>
      </div>
    );
  }

  // ── Authenticated — render protected content ──────────────────────────────
  return children;
}

"use client";

import { useCallback, useEffect, useState } from "react";
import { Sidebar } from "../components/dashboard/Sidebar";
import { TopBar } from "../components/dashboard/TopBar";
import ProtectedRoute from "../components/ProtectedRoute";
import styles from "./layout.module.css";

const SIDEBAR_KEY = "quantioa:sidebar:collapsed";

/**
 * Dashboard Layout — client component wrapped with ProtectedRoute
 * to prevent unauthorized access and flash of protected content.
 *
 * The navigation sidebar is collapsible (icon rail) with the toggle living in
 * the TopBar; the collapsed state is persisted per browser.
 */
export default function DashboardLayout({ children }) {
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    const restore = setTimeout(() => {
      try {
        if (localStorage.getItem(SIDEBAR_KEY) === "1") setCollapsed(true);
      } catch {
        /* ignore */
      }
    }, 0);
    return () => clearTimeout(restore);
  }, []);

  const toggleSidebar = useCallback(() => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(SIDEBAR_KEY, next ? "1" : "0");
      } catch {
        /* ignore */
      }
      return next;
    });
  }, []);

  return (
    <ProtectedRoute>
      <div className={styles.dashboardContainer}>
        <Sidebar collapsed={collapsed} />
        <div className={styles.mainContent}>
          <TopBar collapsed={collapsed} onToggleSidebar={toggleSidebar} />
          <main className={styles.pageContent}>
            {children}
          </main>
        </div>
      </div>
    </ProtectedRoute>
  );
}

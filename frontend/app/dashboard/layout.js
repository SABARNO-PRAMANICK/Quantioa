"use client";

import { Sidebar } from "../components/dashboard/Sidebar";
import { TopBar } from "../components/dashboard/TopBar";
import ProtectedRoute from "../components/ProtectedRoute";
import styles from "./layout.module.css";

/**
 * Dashboard Layout — client component wrapped with ProtectedRoute
 * to prevent unauthorized access and flash of protected content.
 *
 * NOTE: `metadata` export is not supported in client components.
 * Metadata is inherited from the root layout or handled via <title> tags.
 */
export default function DashboardLayout({ children }) {
  return (
    <ProtectedRoute>
      <div className={styles.dashboardContainer}>
        <Sidebar />
        <div className={styles.mainContent}>
          <TopBar />
          <main className={styles.pageContent}>
            {children}
          </main>
        </div>
      </div>
    </ProtectedRoute>
  );
}

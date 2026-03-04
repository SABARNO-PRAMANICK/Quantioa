"use client";

import { Bell, Search, User } from "lucide-react";
import styles from "../../dashboard/layout.module.css";
import { useAuth } from "../../context/AuthContext";

/**
 * Role → Human-readable label mapping.
 * Extensible — add new roles here as tiers evolve.
 */
const ROLE_LABELS = {
  FREE_TRADER: "Free Tier",
  PRO: "Pro",
  PREMIUM: "Premium",
  ADMIN: "Admin",
};

/**
 * Extract initials from a full name string.
 * Falls back to "U" if name is empty/null.
 *
 * @param {string|null} fullName - e.g. "Sabarno Pramanick"
 * @returns {string} - e.g. "SP"
 */
function getInitials(fullName) {
  if (!fullName || typeof fullName !== "string") return "U";
  const parts = fullName.trim().split(/\s+/);
  if (parts.length === 1) return parts[0][0].toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

export function TopBar() {
  const { user } = useAuth();

  const displayName = user?.full_name || user?.email?.split("@")[0] || "Trader";
  const roleLabel = ROLE_LABELS[user?.role] || user?.role || "Trader";
  const initials = getInitials(user?.full_name);

  return (
    <header className={styles.topbar}>
      <div className={styles.searchContainer}>
        <Search size={16} className={styles.searchIcon} />
        <input 
          type="text" 
          placeholder="Search symbols, strategies, or docs..." 
          className={styles.searchInput}
        />
      </div>

      <div className={styles.actions}>
        <div className={styles.marketStatus}>
          <span className={styles.statusDot}></span>
          <span className={styles.statusText}>NSE Open</span>
        </div>

        <button className={styles.iconBtn} aria-label="Notifications">
          <Bell size={18} />
          <span className={styles.badge}>3</span>
        </button>

        <div className={styles.userProfile}>
          <div className={styles.avatar} aria-label="User avatar">
            {user?.full_name ? (
              <span className={styles.avatarInitials}>{initials}</span>
            ) : (
              <User size={16} />
            )}
          </div>
          <div className={styles.userInfo}>
            <div className={styles.userName}>{displayName}</div>
            <div className={styles.userTier}>{roleLabel}</div>
          </div>
        </div>
      </div>
    </header>
  );
}

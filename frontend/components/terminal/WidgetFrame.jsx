"use client";

import React from "react";
import { X } from "lucide-react";
import styles from "./terminal.module.css";

/** Isolates a crashing widget so one panel can't take down the workspace. */
export class WidgetErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className={styles.empty}>
          <span className={styles.emptyIcon}>!</span>
          <span>{this.props.label || "Widget"} unavailable</span>
        </div>
      );
    }
    return this.props.children;
  }
}

export default function WidgetFrame({ title, icon: Icon, badge, onClose, flush, children }) {
  return (
    <div className={styles.widget}>
      <div className={`${styles.widgetHeader} widgetDragHandle`}>
        <div className={styles.widgetTitle}>
          {Icon ? <Icon size={13} /> : null}
          <span>{title}</span>
        </div>
        <div className={styles.widgetTools}>
          {badge ? <span className={styles.widgetBadge}>{badge}</span> : null}
          {onClose ? (
            <button
              type="button"
              className={styles.widgetBtn}
              onMouseDown={(e) => e.stopPropagation()}
              onClick={onClose}
              title="Remove widget"
            >
              <X size={13} />
            </button>
          ) : null}
        </div>
      </div>
      <div className={`${styles.widgetBody} ${flush ? styles.widgetBodyFlush : ""}`}>
        <WidgetErrorBoundary label={title}>{children}</WidgetErrorBoundary>
      </div>
    </div>
  );
}

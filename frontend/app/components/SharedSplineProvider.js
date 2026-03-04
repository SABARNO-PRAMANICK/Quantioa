"use client";

import { createContext, useContext, useState, useMemo } from "react";
import dynamic from "next/dynamic";

const Spline = dynamic(
  () => import("@splinetool/react-spline"),
  {
    ssr: false,
    loading: () => null,
  }
);

const SplineContext = createContext({ loaded: false });

/**
 * Access the Spline loading state from any child component.
 * @returns {{ loaded: boolean }}
 */
export function useSpline() {
  return useContext(SplineContext);
}

/**
 * SharedSplineProvider — mounts a single Spline 3D scene at the root
 * layout level so it persists across all route navigations.
 *
 * Performance considerations:
 *  - Context value is memoized to prevent unnecessary re-renders.
 *  - The Spline wrapper uses `will-change: opacity` for GPU-accelerated transitions.
 *  - `pointer-events: none` ensures the 3D scene never intercepts user clicks.
 */
export default function SharedSplineProvider({ children }) {
  const [loaded, setLoaded] = useState(false);

  // Memoize context value to prevent re-renders when parent re-renders
  const contextValue = useMemo(() => ({ loaded }), [loaded]);

  return (
    <SplineContext.Provider value={contextValue}>
      {/* Single persistent Spline instance — never unmounts */}
      <div
        style={{
          position: "fixed",
          top: 0,
          left: 0,
          width: "100%",
          height: "100%",
          zIndex: 1,
          pointerEvents: "none",
          overflow: "hidden",
          willChange: "opacity",
        }}
        aria-hidden="true"
      >
        <Spline
          scene="https://prod.spline.design/7pxfoTqR3HEceO82/scene.splinecode"
          onLoad={() => setLoaded(true)}
          style={{
            width: "100%",
            height: "100%",
            opacity: loaded ? 1 : 0,
            transition: "opacity 0.8s ease",
          }}
        />
      </div>
      {children}
    </SplineContext.Provider>
  );
}

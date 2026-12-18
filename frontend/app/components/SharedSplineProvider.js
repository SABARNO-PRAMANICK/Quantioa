"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";

const Spline = dynamic(
  () => import("@splinetool/react-spline"),
  {
    ssr: false,
    loading: () => null,
  }
);

const SPLINE_PREF_KEY = "quantioa:spline:enabled";

const SplineContext = createContext({
  loaded: false,
  splineEnabled: true,
  setSplineEnabled: () => {},
  toggleSpline: () => {},
});

/**
 * Access the Spline loading & toggle state from any child component.
 * @returns {{ loaded: boolean, splineEnabled: boolean, setSplineEnabled: Function, toggleSpline: Function }}
 */
export function useSpline() {
  return useContext(SplineContext);
}

/**
 * SharedSplineProvider — mounts a single Spline 3D scene at the root
 * layout level so it persists across all route navigations, with an
 * aesthetic toggle between the 3D Spline render and a magenta-red glass backdrop.
 */
export default function SharedSplineProvider({ children }) {
  const pathname = usePathname();
  const [loaded, setLoaded] = useState(false);
  const [splineEnabled, setSplineEnabledState] = useState(true);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(SPLINE_PREF_KEY);
      if (saved === "0") {
        setSplineEnabledState(false);
      }
    } catch {
      /* ignore */
    }
  }, []);

  const setSplineEnabled = useCallback((next) => {
    const val = Boolean(next);
    if (val) setLoaded(false);
    setSplineEnabledState(val);
    try {
      localStorage.setItem(SPLINE_PREF_KEY, val ? "1" : "0");
    } catch {
      /* ignore */
    }
  }, []);

  const toggleSpline = useCallback(() => {
    setSplineEnabledState((prev) => {
      const next = !prev;
      if (next) setLoaded(false);
      try {
        localStorage.setItem(SPLINE_PREF_KEY, next ? "1" : "0");
      } catch {
        /* ignore */
      }
      return next;
    });
  }, []);

  const isLanding = pathname === "/";
  const showSpline = isLanding || splineEnabled;

  const contextValue = useMemo(
    () => ({ loaded, splineEnabled, setSplineEnabled, toggleSpline }),
    [loaded, splineEnabled, setSplineEnabled, toggleSpline]
  );

  return (
    <SplineContext.Provider value={contextValue}>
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
          background: showSpline
            ? "transparent"
            : [
                "radial-gradient(ellipse 80% 60% at 20% 15%, rgba(197, 19, 93, 0.38), transparent 65%)",
                "radial-gradient(ellipse 70% 55% at 85% 80%, rgba(197, 19, 93, 0.28), transparent 60%)",
                "linear-gradient(135deg, rgba(197, 19, 93, 0.22) 0%, rgba(28, 7, 18, 0.94) 52%, rgba(197, 19, 93, 0.18) 100%)",
              ].join(", "),
          backdropFilter: showSpline ? "none" : "blur(24px) saturate(140%)",
          WebkitBackdropFilter: showSpline ? "none" : "blur(24px) saturate(140%)",
          transition: "background 0.45s ease",
        }}
        aria-hidden="true"
      >
        {showSpline ? (
          <Spline
            key="quantioa-spline-3d"
            scene="https://prod.spline.design/7pxfoTqR3HEceO82/scene.splinecode"
            onLoad={() => setLoaded(true)}
            style={{
              width: "100%",
              height: "100%",
              opacity: loaded ? 1 : 0,
              transition: "opacity 0.8s ease",
            }}
          />
        ) : null}
      </div>
      {children}
    </SplineContext.Provider>
  );
}

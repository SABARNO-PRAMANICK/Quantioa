"use client";

import { createContext, useContext, useState } from "react";
import dynamic from "next/dynamic";

const Spline = dynamic(
  () => import("@splinetool/react-spline"),
  {
    ssr: false,
    loading: () => null,
  }
);

const SplineContext = createContext({ loaded: false });

export function useSpline() {
  return useContext(SplineContext);
}

export default function SharedSplineProvider({ children }) {
  const [loaded, setLoaded] = useState(false);

  return (
    <SplineContext.Provider value={{ loaded }}>
      {/* Single persistent Spline instance */}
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
        }}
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

export function getToken() {
  if (typeof window !== "undefined") {
    return localStorage.getItem("access_token") || "mock-token-for-demo";
  }
  return "mock-token-for-demo";
}

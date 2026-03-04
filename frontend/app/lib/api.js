export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1";

const getAuthHeaders = () => {
  const token = localStorage.getItem("access_token");
  return token ? { Authorization: `Bearer ${token}` } : {};
};

class APIError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

// ── Token Refresh ────────────────────────────────────────────────────────────

let _refreshPromise = null; // Mutex: only one refresh at a time

/**
 * Attempt to refresh the access token using the stored refresh token.
 * Returns the new access token on success, or null on failure.
 * Uses a mutex so concurrent 401s don't fire multiple refresh requests.
 */
export async function refreshAccessToken() {
  // If a refresh is already in flight, wait for it
  if (_refreshPromise) return _refreshPromise;

  const refreshToken = localStorage.getItem("refresh_token");
  if (!refreshToken) return null;

  _refreshPromise = (async () => {
    try {
      const res = await fetch(`${API_BASE_URL}/auth/token/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });

      if (!res.ok) {
        // Refresh token itself is expired/invalid — force logout
        return null;
      }

      const data = await res.json();
      localStorage.setItem("access_token", data.access_token);
      localStorage.setItem("refresh_token", data.refresh_token);
      return data.access_token;
    } catch {
      return null;
    } finally {
      _refreshPromise = null;
    }
  })();

  return _refreshPromise;
}

// ── Response Handler with 401 Retry ──────────────────────────────────────────

async function handleResponse(response, retryFn) {
  if (!response.ok) {
    // 401 → attempt silent token refresh + retry (once)
    if (response.status === 401 && retryFn) {
      const newToken = await refreshAccessToken();
      if (newToken) {
        // Retry the original request with the fresh token
        const retryRes = await retryFn(newToken);
        // Pass null for retryFn so we don't infinite-loop
        return handleResponse(retryRes, null);
      }
      // Refresh failed — fire logout event
      if (typeof window !== "undefined") {
        window.dispatchEvent(new Event("auth:unauthorized"));
      }
    }

    let errorMessage = "API Error";
    try {
      const errorData = await response.json();
      errorMessage = errorData.detail || errorData.error || response.statusText;
    } catch {
      // Fallback to generic message
    }
    throw new APIError(errorMessage, response.status);
  }

  // Handle No Content (204)
  if (response.status === 204) {
    return null;
  }

  return response.json();
}

// ── Core API Client ──────────────────────────────────────────────────────────

export const api = {
  get: async (endpoint) => {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
    });
    return handleResponse(res, (newToken) =>
      fetch(`${API_BASE_URL}${endpoint}`, {
        method: "GET",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${newToken}`,
        },
      })
    );
  },

  post: async (endpoint, data) => {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(res, (newToken) =>
      fetch(`${API_BASE_URL}${endpoint}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${newToken}`,
        },
        body: JSON.stringify(data),
      })
    );
  },

  put: async (endpoint, data) => {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "PUT",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
      body: JSON.stringify(data),
    });
    return handleResponse(res, (newToken) =>
      fetch(`${API_BASE_URL}${endpoint}`, {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${newToken}`,
        },
        body: JSON.stringify(data),
      })
    );
  },

  delete: async (endpoint) => {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "DELETE",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
    });
    return handleResponse(res, (newToken) =>
      fetch(`${API_BASE_URL}${endpoint}`, {
        method: "DELETE",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${newToken}`,
        },
      })
    );
  },
};

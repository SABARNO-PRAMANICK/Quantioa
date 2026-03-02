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

async function handleResponse(response) {
  if (!response.ok) {
    // Attempt to handle 401 Unauthorized globally (Token Expiry)
    if (response.status === 401) {
      if (typeof window !== "undefined") {
        // Simple token refresh could go here, but for now we dispatch an event
        // so the AuthContext can pick it up and log the user out / refresh
        window.dispatchEvent(new Event('auth:unauthorized'));
      }
    }
    
    let errorMessage = "API Error";
    try {
      const errorData = await response.json();
      errorMessage = errorData.detail || errorData.error || response.statusText;
    } catch (e) {
      // Fallback to text
    }
    throw new APIError(errorMessage, response.status);
  }

  // Handle No Content (204)
  if (response.status === 204) {
    return null;
  }
  
  return response.json();
}

/**
 * Core API Client
 */
export const api = {
  get: async (endpoint) => {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
    });
    return handleResponse(res);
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
    return handleResponse(res);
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
    return handleResponse(res);
  },

  delete: async (endpoint) => {
    const res = await fetch(`${API_BASE_URL}${endpoint}`, {
      method: "DELETE",
      headers: {
        "Content-Type": "application/json",
        ...getAuthHeaders(),
      },
    });
    return handleResponse(res);
  },
};

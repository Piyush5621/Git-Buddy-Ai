const BASE_URL = import.meta.env?.VITE_API_URL || "http://localhost:8000/api";

export function getToken() {
  return localStorage.getItem("codereview_token");
}

export function setToken(token) {
  if (token) {
    localStorage.setItem("codereview_token", token);
  } else {
    localStorage.removeItem("codereview_token");
  }
}

export function getActiveOrgId() {
  return localStorage.getItem("codereview_org_id");
}

export function setActiveOrgId(orgId) {
  if (orgId) {
    localStorage.setItem("codereview_org_id", String(orgId));
  } else {
    localStorage.removeItem("codereview_org_id");
  }
}

async function request(path, options = {}) {
  let response;
  const token = getToken();
  const orgId = getActiveOrgId();

  const authHeaders = {};
  if (token) {
    authHeaders["Authorization"] = `Bearer ${token}`;
  }
  if (orgId) {
    authHeaders["X-Organization-Id"] = String(orgId);
  }

  try {
    response = await fetch(`${BASE_URL}${path}`, {
      credentials: "include",
      ...options,
      headers: {
        "Content-Type": "application/json",
        ...authHeaders,
        ...(options.headers || {}),
      },
    });
  } catch {
    throw new Error("Could not reach the server. Is the backend running?");
  }

  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }

  if (!response.ok) {
    const message = data?.error || data?.detail || "Request failed.";
    if (response.status === 401 && token && token === getToken()) {
      window.dispatchEvent(new Event("session-expired"));
    }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return data;
}

export function createReview(code, language) {
  return request("/reviews/", {
    method: "POST",
    body: JSON.stringify({ code, language }),
  });
}

export function createPRReview(pr_url) {
  return request("/reviews/from-pr/", {
    method: "POST",
    body: JSON.stringify({ pr_url }),
  });
}

export function listReviews() {
  return request("/reviews/");
}

export function getDashboardStats() {
  return request("/stats/");
}

export function getReview(id) {
  return request(`/reviews/${id}/`);
}

export function sendFeedback(issueId, feedback) {
  return request(`/issues/${issueId}/feedback/`, {
    method: "POST",
    body: JSON.stringify({ feedback }),
  });
}

export function updateIssueStatus(issueId, reviewStatus) {
  return request(`/issues/${issueId}/status/`, {
    method: "POST",
    body: JSON.stringify({ review_status: reviewStatus }),
  });
}

export function getReviewSource(reviewId, filePath) {
  return request(`/reviews/${reviewId}/source/?file=${encodeURIComponent(filePath)}`);
}

export function chatWithIssueAI(issueId, question, history = []) {
  return request(`/issues/${issueId}/chat/`, {
    method: "POST",
    body: JSON.stringify({ question, history }),
  });
}

export function listRepositoryPulls(repo, github = false) {
  return request("/repos/" + repo.split("/").map(encodeURIComponent).join("/") + "/pulls/" + (github ? "?github=1" : ""));
}

export function listUserRepos() {
  return request("/repos/");
}

export function toggleRepoWebhook(owner, repo, enable, webhook_id = null) {
  return request("/repos/webhook/toggle/", {
    method: "POST",
    body: JSON.stringify({ owner, repo, enable, webhook_id }),
  });
}

export function getGitHubAuthUrl() {
  return request("/auth/github/url/");
}

export function exchangeGitHubCode(code, state) {
  return request("/auth/github/callback/", {
    method: "POST",
    body: JSON.stringify({ code, state }),
  });
}

export function getDemoAvailability() {
  return request("/auth/demo-login/");
}

export function loginDemo(username = "developer") {
  return request("/auth/demo-login/", {
    method: "POST",
    body: JSON.stringify({ username }),
  });
}

export function revokeToken() {
  return request("/auth/logout/", { method: "POST" });
}

export function getCurrentUser() {
  return request("/auth/me/");
}

export function createOrganization(name) {
  return request("/organizations/", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function startRepositoryIndex(owner, repo) {
  return request(`/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/index/`, {
    method: "POST",
  });
}

export function getRepositoryIndexStatus(owner, repo) {
  return request(`/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/index/status/`);
}

export function getIndexingJob(jobId) {
  return request(`/indexing-jobs/${encodeURIComponent(jobId)}/`);
}

export function listRepositoryFiles(owner, repo, params = {}) {
  const qs = new URLSearchParams();
  if (params.search) qs.set("search", params.search);
  if (params.language) qs.set("language", params.language);
  if (params.parse_status) qs.set("parse_status", params.parse_status);
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return request(
    `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/files/${query ? `?${query}` : ""}`
  );
}

export function getRepositoryFileSymbols(owner, repo, fileId, depth = 1) {
  return request(
    `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/files/${fileId}/symbols/?depth=${depth}`
  );
}

export function previewRepositoryContext(owner, repo, payload) {
  return request(
    `/repos/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/context/preview/`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function getAIUsage(params = {}) {
  const qs = new URLSearchParams();
  if (params.period) qs.set("period", params.period);
  if (params.start) qs.set("start", params.start);
  if (params.end) qs.set("end", params.end);
  const query = qs.toString();
  return request(`/ai/usage/${query ? `?${query}` : ""}`);
}

export function getAIUsageActivity(params = {}) {
  const qs = new URLSearchParams();
  if (params.period) qs.set("period", params.period);
  if (params.start) qs.set("start", params.start);
  if (params.end) qs.set("end", params.end);
  if (params.request_type) qs.set("request_type", params.request_type);
  if (params.status) qs.set("status", params.status);
  if (params.model) qs.set("model", params.model);
  if (params.limit != null) qs.set("limit", String(params.limit));
  if (params.offset != null) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return request(`/ai/usage/activity/${query ? `?${query}` : ""}`);
}

export function getAICredentials(params = {}) {
  const qs = new URLSearchParams();
  if (params.period) qs.set("period", params.period);
  if (params.start) qs.set("start", params.start);
  if (params.end) qs.set("end", params.end);
  const query = qs.toString();
  return request(`/ai/usage/credentials/${query ? `?${query}` : ""}`);
}

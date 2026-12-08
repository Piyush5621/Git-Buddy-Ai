import test from "node:test";
import assert from "node:assert/strict";
import {
  setToken,
  setActiveOrgId,
  getReview,
  exchangeGitHubCode,
  revokeToken,
  updateIssueStatus,
  getReviewSource,
  getAIUsage,
  getAIUsageActivity,
  getAICredentials,
} from "../src/api.js";

test("workspace switch, OAuth callback and logout use the current credentials", async () => {
  const values = new Map();
  globalThis.localStorage = {
    getItem: key => values.get(key), setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({url, ...options});
    return Response.json({id: 3});
  };
  setToken("test");
  setActiveOrgId(1);
  await getReview(3);
  setActiveOrgId(2);
  await getReview(3);
  assert.deepEqual(calls.map(call => call.headers["X-Organization-Id"]), ["1","2"]);
  assert.equal(calls[1].headers.Authorization, "Bearer test");
  await exchangeGitHubCode("code", "state");
  assert.deepEqual(JSON.parse(calls[2].body), {code:"code", state:"state"});
  assert.equal(calls[2].credentials, "include");
  await revokeToken();
  assert.ok(calls[3].url.endsWith("/auth/logout/"));
  setToken(null);
  setActiveOrgId(null);
  globalThis.fetch = async () => Response.json({detail:"Session expired"}, {status:401});
  await assert.rejects(getReview(3), {message:"Session expired", status:401});
});

test("Phase 4 review source and issue status API helpers", async () => {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, ...options });
    return Response.json({ ok: true });
  };
  setToken("t4");
  setActiveOrgId(9);
  await updateIssueStatus(10, "addressed");
  await getReviewSource(5, "orders/views.py");
  assert.ok(calls[0].url.endsWith("/issues/10/status/"));
  assert.equal(calls[0].method, "POST");
  assert.deepEqual(JSON.parse(calls[0].body), { review_status: "addressed" });
  assert.ok(calls[1].url.includes("/reviews/5/source/?file=orders%2Fviews.py"));
  assert.equal(calls[1].headers["X-Organization-Id"], "9");
  setToken(null);
  setActiveOrgId(null);
});

test("Phase 6B AI usage, activity, and credentials API helpers", async () => {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, ...options });
    return Response.json({ ok: true });
  };
  setToken("t6b");
  setActiveOrgId(4);
  await getAIUsage({ period: "30d" });
  await getAIUsageActivity({ period: "7d", request_type: "ai_chat", status: "success", limit: 10, offset: 0 });
  await getAICredentials({ period: "7d" });
  assert.ok(calls[0].url.includes("/ai/usage/?period=30d"));
  assert.ok(calls[1].url.includes("/ai/usage/activity/"));
  assert.ok(calls[1].url.includes("request_type=ai_chat"));
  assert.ok(calls[2].url.includes("/ai/usage/credentials/?period=7d"));
  assert.equal(calls[2].headers["X-Organization-Id"], "4");
  setToken(null);
  setActiveOrgId(null);
});

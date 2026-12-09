import hashlib
import hmac
import json
import os
from datetime import timedelta
from urllib.parse import parse_qs, urlparse
from unittest.mock import Mock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from google.genai import types
from rest_framework.test import APITestCase

from .models import (
    ApiToken,
    CodeDependency,
    CodeSymbol,
    IndexingJob,
    Issue,
    Organization,
    OrganizationMember,
    Repository,
    RepositoryFile,
    RepositoryHook,
    RepositoryIndexVersion,
    Review,
    UserProfile,
    WebhookDelivery,
)
from .services.credentials import seal, unseal
from .services.github import fetch_pr_files
from .services.gemini import REVIEW_SCHEMA, added_lines, redact, review_code
from .services.review import clean_issue
from .tasks import MAX_ATTEMPTS, dispatch_due, enqueue_delivery, enqueue_indexing_job, process_delivery, process_indexing_job


class WorkflowTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.env = patch.dict(os.environ, {"GEMINI_API_KEY": "", "GITHUB_WEBHOOK_SECRET": "unit-test",
                                          "ENABLE_DEMO_LOGIN": "true"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user = User.objects.create_user("member")
        self.org = Organization.objects.create(name="First", slug="first")
        self.other = Organization.objects.create(name="Other", slug="other")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        self.key = ApiToken.generate_token(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key}")
        self.url = "https://github.com/example/project/pull/7"
        self.files = [{"filename": "module.py", "patch": "@@ -80,2 +90,3 @@\n context\n-deleted\n+token = 'fake_test_value'\n+pass"}]

    def post(self, path, data, **headers):
        return self.client.post("/api/" + path, data, format="json", **headers)

    @patch("reviews.tasks.post_pr_comment", return_value={"id": 77})
    @patch("reviews.tasks.fetch_pr_files")
    @patch("reviews.tasks.fetch_pr_metadata")
    def test_webhook_pr_revisions_and_shared_head(self, metadata, files, comment):
        from .views import installation_secret
        files.return_value = self.files, False
        UserProfile.objects.create(user=self.user, github_token=seal("fixture"))
        hook = RepositoryHook.objects.create(repository="example/project", organization=self.org,
                                             installer=self.user, hook_id=1)
        for i, (number, action, sha) in enumerate(((7, "opened", "a"), (8, "reopened", "a"), (7, "synchronize", "b"))):
            sha *= 40
            url = f"https://github.com/example/project/pull/{number}"
            body = json.dumps({"action": action, "repository": {"id": 100, "name": "project", "owner": {"login": "example"}},
                               "pull_request": {"number": number, "html_url": url, "head": {"sha": sha},
                                                "title": f"Review {number}"}}).encode()
            key = f"revision-{i}"
            signature = hmac.new(installation_secret("unit-test", hook).encode(), body, hashlib.sha256).hexdigest()
            response = self.client.generic("POST", "/api/webhooks/github/", body, content_type="application/json",
                                           HTTP_X_HUB_SIGNATURE_256="sha256=" + signature,
                                           HTTP_X_GITHUB_EVENT="pull_request", HTTP_X_GITHUB_DELIVERY=key)
            self.assertEqual(response.status_code, 202)
            metadata.return_value = {"head_sha": sha, "is_fork": True}
            process_delivery.run(key)
            review = WebhookDelivery.objects.get(pk=key).review
            self.assertEqual((review.pr_url, review.commit_sha), (url, sha))
            self.assertEqual(review.context_metadata["pr"]["action"], action)
            self.assertEqual(comment.call_args.args[:3], ("example", "project", number))
        response = self.client.get("/api/repos/example/project/pulls/")
        self.assertEqual(len(response.data["deliveries"]), 3)
        self.assertEqual(comment.call_count, 3)
        OrganizationMember.objects.create(user=self.user, organization=self.other, role="owner")
        self.assertEqual(self.client.get("/api/repos/example/project/pulls/",
                         HTTP_X_ORGANIZATION_ID=str(self.other.pk)).status_code, 404)

    def test_auth_expiration_and_revocation(self):
        self.assertFalse(ApiToken.objects.filter(key=self.key).exists())
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
        self.assertEqual(self.post("auth/logout/", {}).status_code, 204)
        self.assertEqual(self.client.get("/api/reviews/").status_code, 401)
        key = ApiToken.generate_token(self.user)
        ApiToken.objects.update(created_at=timezone.now() - timedelta(days=31))
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + key)
        self.assertEqual(self.client.get("/api/stats/").status_code, 401)

    def test_scope_history_feedback_and_chat(self):
        own = self.post("reviews/", {"code": "token = 'fake_test_value'", "language": "py"})
        self.assertEqual(own.status_code, 201)
        self.assertEqual(own.data["status"], "heuristic")
        self.assertEqual(own.data["issues"][0]["line"], 1)
        issue_id = own.data["issues"][0]["id"]
        self.assertEqual(self.post(f"issues/{issue_id}/feedback/", {"feedback": "up"}).data["feedback"], "up")
        with patch("reviews.views.chat_about_issue", return_value="answer") as chat:
            self.assertEqual(self.post(f"issues/{issue_id}/chat/", {"question": "Why?"}).data["response"], "answer")
            self.assertEqual(self.post(f"issues/{issue_id}/chat/", {"question": "Why?", "history": [True]}).status_code, 400)
            self.assertEqual(chat.call_count, 1)
        review = Review.objects.create(organization=self.other)
        issue = Issue.objects.create(review=review, confidence=90)
        self.assertEqual(self.client.get(f"/api/reviews/{review.pk}/").status_code, 404)
        for route in ("feedback", "chat"):
            self.assertEqual(self.post(f"issues/{issue.pk}/{route}/", {}).status_code, 404)
        self.assertEqual([r["id"] for r in self.client.get("/api/reviews/").data], [own.data["id"]])
        self.assertEqual(self.client.get("/api/stats/").data["total_reviews"], 1)
        for value in (self.other.pk, "invalid"):
            self.assertEqual(self.client.get("/api/reviews/", HTTP_X_ORGANIZATION_ID=value).status_code, 403)
        self.client.credentials()
        for path in ("reviews/", "organizations/", "stats/", "repos/"):
            self.assertEqual(self.client.get("/api/" + path).status_code, 401)

    def test_invalid_input(self):
        for code, language in [(None, "py"), ("x"*15001, "py"), ("ok", []), ("x", "a"*31)]:
            self.assertEqual(self.post("reviews/", {"code": code, "language": language}).status_code, 400)
        self.assertFalse(Review.objects.exists())

    @override_settings(DEBUG=True)
    def test_demo_isolation_and_portal(self):
        self.assertEqual(self.client.get("/portal/").status_code, 403)
        first = self.post("auth/demo-login/", {"username": "member"}).data
        second = self.post("auth/demo-login/", {"username": "member"}).data
        self.assertNotEqual(first["user"]["id"], second["user"]["id"])
        self.assertNotEqual(first["user"]["id"], self.user.pk)
        self.assertEqual(self.client.get(f"/portal/?org_id={self.org.pk}").status_code, 403)
        self.assertEqual(self.client.post("/portal/", {"code": "pass", "language": "py"}).status_code, 200)
        self.assertEqual(Review.objects.get().created_by_id, second["user"]["id"])
        with override_settings(DEBUG=False):
            self.assertEqual(self.post("auth/demo-login/", {}).status_code, 403)

    @patch.dict(os.environ, {"GITHUB_CLIENT_ID": "client", "GITHUB_CLIENT_SECRET": "test"})
    @patch("reviews.views._safe_github_request")
    def test_oauth_state_and_identity(self, github):
        self.assertEqual(self.post("auth/github/callback/", {"code": "code"}).status_code, 400)
        github.assert_not_called()
        url = self.client.get("/api/auth/github/url/").data["url"]
        params = parse_qs(urlparse(url).query)
        state = params["state"][0]
        self.assertEqual(params["prompt"], ["select_account"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        github.side_effect = [Mock(**{"json.return_value": {"access_token": "fake-token"}}),
                              Mock(**{"json.return_value": {"id": 25, "login": "member"}})]
        response = self.post("auth/github/callback/", {"state": state, "code": "code"})
        self.assertEqual(response.status_code, 200)
        import base64
        exchange = github.call_args_list[0].kwargs["json"]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(exchange["code_verifier"].encode()).digest()).decode().rstrip("=")
        self.assertEqual(params["code_challenge"], [challenge])
        self.assertEqual(params["redirect_uri"], [exchange["redirect_uri"]])
        profile = UserProfile.objects.get(github_id="25")
        self.assertNotEqual(profile.user_id, self.user.pk)
        self.assertNotEqual(profile.github_token, "fake-token")
        self.assertEqual(unseal(profile.github_token), "fake-token")
        self.assertEqual(self.post("auth/github/callback/", {"state": state, "code": "code"}).status_code, 400)

    @patch("reviews.views.fetch_pr_files")
    def test_pr_snapshot_and_diff_lines(self, fetch):
        fetch.return_value = self.files, False
        response = self.post("reviews/from-pr/", {"pr_url": self.url})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["issues"][0]["line"], 91)
        detail = self.client.get("/api/reviews/%d/" % response.data["id"])
        self.assertEqual(detail.data["patches"]["module.py"], self.files[0]["patch"])
        fetch.assert_called_once_with(self.url, token="")

    def test_schema_and_validation(self):
        types.GenerateContentConfig(response_schema=REVIEW_SCHEMA)
        self.assertEqual(added_lines("@@ -2 +4 @@\n-old\n+new\n@@ -90 +111 @@\n+late"), {4: "new", 111: "late"})
        self.assertNotIn("test_secret_value", redact('api_key="test_secret_value"'))
        issue = dict(line=20, severity="low", confidence=80, problem="p", why_it_matters="w", category="c", suggested_fix="f")
        self.assertIsNone(clean_issue(issue, 2)["line"])
        for invalid in (dict(confidence=True), dict(confidence=130), dict(problem=[]), dict(severity=[])):
            self.assertIsNone(clean_issue({**issue, **invalid}, 20))

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test"})
    @patch("reviews.services.gemini.genai.Client")
    def test_malformed_provider_json(self, client):
        client.return_value.__enter__.return_value.models.generate_content.return_value.text = "invalid"
        result = review_code("pass", "py")
        self.assertEqual(result["status"], "heuristic")
        self.assertIn("unavailable", result["summary"])

    @patch("reviews.services.review.review_code", return_value={"status":"ai","summary":"Reviewed","issues":[]})
    def test_duplicate_source_reuses_analysis(self, provider):
        for _ in range(2):
            self.assertEqual(self.post("reviews/", {"language":"py","code":"pass"}).data["status"], "ai")
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(Review.objects.count(), 2)

    @patch("reviews.tasks.post_pr_comment")
    @patch("reviews.tasks.fetch_pr_files")
    def test_webhook_authentication_routing_and_replay(self, fetch, comment):
        from .views import installation_secret

        body = json.dumps({"action": "opened", "pull_request": {"number":7, "html_url":self.url},
                           "repository":{"name":"project", "owner":{"login":"example"}}}).encode()
        headers = dict(HTTP_X_GITHUB_EVENT="pull_request", HTTP_X_GITHUB_DELIVERY="delivery-1")
        def deliver():
            return self.client.generic("POST","/api/webhooks/github/",body,content_type="application/json",**headers)
        self.assertEqual(deliver().status_code, 403)
        OrganizationMember.objects.create(user=self.user, organization=self.other, role="owner")
        UserProfile.objects.create(user=self.user, github_token=seal("oauth-hook-token"))
        hook = RepositoryHook.objects.create(
            repository="example/project", organization=self.other, installer=self.user, hook_id=77
        )
        headers["HTTP_X_HUB_SIGNATURE_256"] = "sha256=" + hmac.new(
            installation_secret("unit-test", hook).encode(), body, hashlib.sha256
        ).hexdigest()
        with patch.dict(os.environ, {"GITHUB_WEBHOOK_SECRET": ""}):
            self.assertEqual(deliver().status_code, 403)
        fetch.return_value = self.files, False
        from .tasks import process_delivery
        response = deliver()
        self.assertEqual(response.status_code, 202)
        fetch.assert_not_called()
        comment.return_value = {"id": 17}
        process_delivery.run("delivery-1")
        process_delivery.run("delivery-1")
        self.assertEqual(deliver().data["status"],"duplicate")
        headers["HTTP_X_GITHUB_DELIVERY"] = "different-header"
        self.assertEqual(deliver().data["status"],"duplicate")
        self.assertEqual(Review.objects.get().organization_id, self.other.pk)
        comment.assert_called_once()
        fetch.assert_called_once()

    @patch("reviews.views._safe_github_request")
    def test_repository_installation_permissions_and_status(self, github):
        UserProfile.objects.create(user=self.user, github_token=seal("test-token"))
        payload = {"owner":"sample","repo":"repo","enable":True}
        with patch.dict(os.environ, {"CURRENT_TUNNEL_URL":"https://example.invalid"}):
            github.return_value = Mock(**{"json.return_value":{"id":42}})
            result = self.post("repos/webhook/toggle/", payload)
            self.assertEqual(result.status_code, 200)
            secret = github.call_args.kwargs["json"]["config"]["secret"]
            self.assertNotEqual(secret, "unit-test")
            self.assertEqual(RepositoryHook.objects.get().organization, self.org)
            body = json.dumps({"repository":{"full_name":"sample/repo"}}).encode()
            signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            pong = self.client.generic("POST", "/api/webhooks/github/", body, content_type="application/json",
                HTTP_X_GITHUB_EVENT="ping", HTTP_X_HUB_SIGNATURE_256="sha256=" + signature)
            self.assertEqual(pong.data["status"], "pong")
            OrganizationMember.objects.create(user=self.user,organization=self.other,role="owner")
            headers = {"HTTP_X_ORGANIZATION_ID":str(self.other.pk)}
            self.assertEqual(self.post("repos/webhook/toggle/", payload, **headers).status_code, 403)
            self.assertEqual(self.post("reviews/from-pr/", {"pr_url":"https://github.com/sample/repo/pull/1"}, **headers).status_code, 403)
            self.org.members.update(role="member")
            self.assertEqual(self.post("repos/webhook/toggle/", payload).status_code, 403)
            github.assert_called_once()

    @patch("reviews.services.github._safe_github_request")
    def test_github_limits_and_partial_review(self, github):
        github.return_value = Mock(status_code=200, links={}, **{"json.return_value":[
            *self.files, {"filename":"bundle.min.js","patch":"+skip"}]})
        files, limited = fetch_pr_files(self.url)
        self.assertEqual(files, self.files)
        self.assertTrue(limited)
        self.assertNotIn("Authorization", github.call_args.kwargs["headers"])
        result = self.post("reviews/from-pr/", {"pr_url":self.url})
        self.assertEqual(result.data["status"], "partial")
        self.assertIn("Gemini unavailable", result.data["summary"])

    @patch("reviews.services.github._safe_github_request")
    def test_changed_files_pagination_and_manifest(self, github):
        github.side_effect = [
            Mock(status_code=200, links={"next": {"rel": "next", "url": "https://api.github.com/repos/example/project/pulls/7/files?page=2"}}, **{"json.return_value": [
                {"filename": "photo.png", "status": "added", "additions": 0, "deletions": 0}]}),
            Mock(status_code=200, links={}, **{"json.return_value": [
                {**self.files[0], "status": "renamed", "previous_filename": "old.py", "additions": 2, "deletions": 1}]}),
        ]
        files, limited = fetch_pr_files(self.url)
        self.assertTrue(limited)
        self.assertEqual([f["filename"] for f in files], ["module.py"])
        self.assertEqual(files.manifest["photo.png"]["omitted"], "patch_unavailable")
        self.assertEqual(files.manifest["module.py"]["previous_filename"], "old.py")
        self.assertEqual(github.call_args.kwargs["params"]["page"], 2)

    def test_existing_credentials_migration(self):
        from importlib import import_module
        from django.apps import apps
        from django.db import connection
        ApiToken.objects.all().delete()
        ApiToken.objects.create(user=self.user,key="legacy-test-key")
        UserProfile.objects.create(user=self.user,github_token="legacy-test-value")
        migration = import_module("reviews.migrations.0004_stabilize_reviews")
        migration.protect_existing_tokens(apps, Mock(connection=connection))
        self.client.credentials(HTTP_AUTHORIZATION="Bearer legacy-test-key")
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
        self.assertEqual(unseal(UserProfile.objects.get().github_token),"legacy-test-value")

    def test_issue_write_failure_rolls_back_parent(self):
        from django.db import IntegrityError
        from .services.review import review_source
        with patch.object(Issue.objects, "bulk_create", side_effect=IntegrityError("fixture")):
            with self.assertRaises(IntegrityError):
                review_source(self.org, self.user, "token = 'test_value'", "py")
        self.assertEqual(Review.objects.count(), 0)


class Phase01InfrastructureTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.env = patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "",
                "GITHUB_WEBHOOK_SECRET": "unit-test",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user = User.objects.create_user("owner")
        self.org = Organization.objects.create(name="Primary", slug="primary")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        UserProfile.objects.create(user=self.user, github_token=seal("phase01-oauth-token"))
        self.hook = RepositoryHook.objects.create(
            repository="example/project", organization=self.org, installer=self.user, hook_id=88
        )
        self.url = "https://github.com/example/project/pull/9"
        self.files = [
            {"filename": "app.py", "patch": "@@ -1,1 +1,2 @@\n x = 1\n+token = 'fake_test_value'"}
        ]

    def _signed_headers(self, body, delivery="delivery-phase01"):
        from .views import installation_secret

        sig = hmac.new(installation_secret("unit-test", self.hook).encode(), body, hashlib.sha256).hexdigest()
        return {
            "HTTP_X_GITHUB_EVENT": "pull_request",
            "HTTP_X_GITHUB_DELIVERY": delivery,
            "HTTP_X_HUB_SIGNATURE_256": "sha256=" + sig,
        }

    @patch("reviews.tasks.post_review_status")
    def test_required_status_lifecycle_and_shared_sha(self, post):
        from .tasks import finish, publish_merge_status
        self.hook.required_review_branch = "main"
        self.hook.save()
        sha = "a" * 40
        def delivery(number, branch="main"):
            return WebhookDelivery.objects.create(delivery_id=f"status-{number}", payload_digest=str(number)*64,
                repository=self.hook.repository, installation_pk=self.hook.pk, installer_pk=self.user.pk,
                organization=self.org, pull_number=number, pr_metadata={"base_branch": branch, "head_sha": sha},
                status="queued", merge_status="send_pending")
        first = delivery(1)
        publish_merge_status.run(first.pk)
        self.assertEqual(post.call_args.args[2], "pending")
        review = Review.objects.create(organization=self.org, status="ai", commit_sha=sha,
            patches={"file.py": "@@ -0,0 +1 @@\n+pass"})
        finish(WebhookDelivery.objects.filter(pk=first.pk), "completed", review=review)
        publish_merge_status.run(first.pk)
        self.assertEqual(post.call_args.args[2], "success")
        other = delivery(2)
        finish(WebhookDelivery.objects.filter(pk=other.pk), "failed")
        publish_merge_status.run(other.pk)
        self.assertEqual(post.call_args.args[2], "error")
        Issue.objects.create(review=review, severity="high", confidence=90)
        WebhookDelivery.objects.filter(pk=first.pk).update(merge_status="send_final")
        publish_merge_status.run(first.pk)
        self.assertEqual(post.call_args.args[2], "failure")
        ignored = delivery(3, "develop")
        publish_merge_status.run(ignored.pk)
        publish_merge_status.run(first.pk)
        self.assertEqual(post.call_count, 4)

    def test_health_ready_and_db_unavailability(self):
        self.assertEqual(self.client.get("/health/ready/").status_code, 200)
        from django.db import DatabaseError, connection

        with patch.object(connection, "cursor", side_effect=DatabaseError("db down")):
            res = self.client.get("/health/ready/")
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.json(), {"ready": False})

    def test_broker_unavailability_leaves_durable_queued_job(self):
        body = json.dumps(
            {
                "action": "opened",
                "pull_request": {"number": 9, "html_url": self.url},
                "repository": {"name": "project", "owner": {"login": "example"}},
            }
        ).encode()
        with patch("reviews.tasks.process_delivery.apply_async", side_effect=RuntimeError("redis down")):
            res = self.client.generic(
                "POST",
                "/api/webhooks/github/",
                body,
                content_type="application/json",
                **self._signed_headers(body, delivery="delivery-broker-down"),
            )
            enqueue_delivery("delivery-broker-down")
        self.assertEqual(res.status_code, 202)
        job = WebhookDelivery.objects.get(pk="delivery-broker-down")
        self.assertEqual(job.status, "queued")
        self.assertIsNone(job.publish_after)

    @patch("reviews.tasks.process_delivery.apply_async")
    def test_dispatch_due_recovers_queued_and_stale_running_leases(self, apply_async):
        now = timezone.now()
        WebhookDelivery.objects.create(
            delivery_id="queued-1",
            payload_digest="a" * 64,
            organization=self.org,
            repository="example/project",
            pull_number=9,
            status="queued",
            available_at=now - timedelta(seconds=5),
        )
        WebhookDelivery.objects.create(
            delivery_id="stale-running-1",
            payload_digest="b" * 64,
            organization=self.org,
            repository="example/project",
            pull_number=9,
            status="running",
            available_at=now - timedelta(seconds=5),
        )
        dispatch_due.run()
        dispatched = {call.kwargs["args"][0] for call in apply_async.call_args_list}
        self.assertEqual(dispatched, {"queued-1", "stale-running-1"})
        self.assertIsNotNone(WebhookDelivery.objects.get(pk="queued-1").publish_after)

    @patch("reviews.tasks.fetch_pr_files", side_effect=ConnectionError("github timeout"))
    def test_retry_backoff_and_exhaustion(self, _fetch):
        job = WebhookDelivery.objects.create(
            delivery_id="retry-1",
            payload_digest="c" * 64,
            organization=self.org,
            repository="example/project",
            pull_number=9,
            installation_pk=self.hook.pk,
            installer_pk=self.user.pk,
            status="queued",
            available_at=timezone.now() - timedelta(seconds=1),
        )
        for attempt in range(1, MAX_ATTEMPTS + 1):
            WebhookDelivery.objects.filter(pk=job.pk).update(available_at=timezone.now() - timedelta(seconds=1))
            process_delivery.run(job.pk)
            job.refresh_from_db()
            self.assertEqual(job.attempts, attempt)
            if attempt < MAX_ATTEMPTS:
                self.assertEqual(job.status, "queued")
                self.assertEqual(job.last_error, "ConnectionError")
            else:
                self.assertEqual(job.status, "failed")

    @patch("reviews.tasks.post_pr_comment")
    @patch("reviews.tasks.fetch_pr_metadata")
    @patch("reviews.tasks.fetch_pr_files")
    def test_stale_delivery_and_denied_comment(self, fetch, metadata, comment):
        from .services.github import CommentAccessDenied
        from .models import AIUsageLog
        fetch.return_value = self.files, False
        metadata.return_value = {"head_sha": "b" * 40, "is_fork": True}
        comment.side_effect = CommentAccessDenied()
        for key, head in (("stale", "a"), ("denied", "b")):
            job = WebhookDelivery.objects.create(delivery_id=key, payload_digest=head * 64,
                organization=self.org, repository="example/project", pull_number=9,
                installation_pk=self.hook.pk, installer_pk=self.user.pk,
                pr_metadata={"head_sha": head * 40}, status="queued", available_at=timezone.now())
            process_delivery.run(job.pk)
            job.refresh_from_db()
            if key == "stale":
                self.assertEqual(job.last_error, "revision_superseded")
                self.assertIsNone(job.review_id)
                self.assertFalse(AIUsageLog.objects.exists())
                comment.assert_not_called()
            else:
                self.assertEqual((job.status, job.last_error), ("needs_attention", "comment_access_denied"))
                self.assertIsNotNone(job.review_id)
                comment.assert_called_once()

    @patch("reviews.tasks.find_review_comment")
    @patch("reviews.tasks.post_pr_comment")
    @patch("reviews.tasks.fetch_pr_files")
    def test_github_comment_reconciliation_avoids_duplicate_post(self, fetch, post_comment, find_comment):
        fetch.return_value = self.files, False
        post_comment.side_effect = TimeoutError("ambiguous post timeout")
        digest = "d" * 64
        job = WebhookDelivery.objects.create(
            delivery_id="reconcile-1",
            payload_digest=digest,
            organization=self.org,
            repository="example/project",
            pull_number=9,
            installation_pk=self.hook.pk,
            installer_pk=self.user.pk,
            status="queued",
            available_at=timezone.now() - timedelta(seconds=1),
        )
        process_delivery.run(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, "queued")
        self.assertTrue(job.comment_started)
        self.assertIsNotNone(job.review_id)
        post_comment.assert_called_once()

        find_comment.return_value = 998877
        WebhookDelivery.objects.filter(pk=job.pk).update(available_at=timezone.now() - timedelta(seconds=1))
        process_delivery.run(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.comment_id, 998877)
        post_comment.assert_called_once()
        find_comment.assert_called_once()
        self.assertIn(digest, find_comment.call_args.args[2])

    @patch("reviews.tasks.fetch_pr_files")
    def test_async_workspace_isolation_rejects_demoted_installer(self, fetch):
        hook = self.hook
        job = WebhookDelivery.objects.create(
            delivery_id="iso-1",
            payload_digest="e" * 64,
            organization=self.org,
            repository="example/project",
            pull_number=9,
            installation_pk=hook.pk,
            installer_pk=self.user.pk,
            status="queued",
            available_at=timezone.now() - timedelta(seconds=1),
        )
        OrganizationMember.objects.filter(organization=self.org, user=self.user).update(role="member")
        process_delivery.run(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.last_error, "installation_unavailable")
        fetch.assert_not_called()
        self.assertEqual(Review.objects.count(), 0)

    def test_sqlite_backup_and_cipher_verification(self):
        import sqlite3
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cryptography.fernet import InvalidToken
        from django.core.management import call_command
        from .management.commands.sqlite_transfer import cipher, snapshot

        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "source.sqlite3"
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, val TEXT)")
            conn.execute("INSERT INTO sample (val) VALUES ('ok')")
            conn.commit()
            conn.close()
            raw = snapshot(db_path)
            self.assertTrue(raw)

            archive = Path(tmp) / "backup.enc"
            box = cipher("strong-passphrase-16chars", b"0123456789abcdef")
            archive.write_bytes(b"0123456789abcdef" + box.encrypt(b"payload"))
            saved = archive.read_bytes()
            self.assertEqual(cipher("strong-passphrase-16chars", saved[:16]).decrypt(saved[16:]), b"payload")
            with self.assertRaises(InvalidToken):
                cipher("wrong-passphrase-16chars", saved[:16]).decrypt(saved[16:])


class Phase2AIndexingTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("indexer")
        self.other_user = User.objects.create_user("outsider")
        self.org = Organization.objects.create(name="Workspace One", slug="ws-one")
        self.other_org = Organization.objects.create(name="Workspace Two", slug="ws-two")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        OrganizationMember.objects.create(user=self.other_user, organization=self.other_org, role="owner")
        UserProfile.objects.create(user=self.user, github_id="101", github_token=seal("gh-user-token"))
        self.key = ApiToken.generate_token(self.user)
        self.other_key = ApiToken.generate_token(self.other_user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key}")

    def test_python_ast_parser_extracts_structure_and_handles_limits(self):
        from .services.python_ast import parse_python_source

        src = (
            "import os as operating_system\n"
            "from .utils import helper as h\n\n"
            "@dataclass\n"
            "class Service(Base):\n"
            "    async def fetch(self, item_id: int, *args, **kwargs) -> dict:\n"
            "        def inner(x):\n"
            "            return h(x)\n"
            "        return inner(operating_system.getpid())\n"
        )
        res = parse_python_source(src)
        self.assertEqual(res["status"], "parsed")
        qnames = [s["qualified_name"] for s in res["symbols"]]
        types = [s["symbol_type"] for s in res["symbols"]]
        self.assertEqual(qnames, ["Service", "Service.fetch", "Service.fetch.inner"])
        self.assertEqual(types, ["class", "async_method", "function"])
        self.assertEqual(res["symbols"][0]["metadata"]["decorators"], ["dataclass"])
        self.assertEqual(res["symbols"][0]["metadata"]["bases"], ["Base"])
        self.assertIn("item_id: int", res["symbols"][1]["signature"])
        self.assertEqual(res["imports"][0], {"kind": "import", "module": "os", "alias": "operating_system", "line": 1})
        self.assertEqual(res["imports"][1]["level"], 1)
        self.assertTrue(any(c["callee"] == "operating_system.getpid" for c in res["calls"]))

        bad = parse_python_source("def broken(:\n")
        self.assertEqual(bad["status"], "error")
        self.assertIn("SyntaxError", bad["error"])

        capped = parse_python_source("x = 1\ny = 2\n", max_nodes=3)
        self.assertEqual(capped["status"], "error")
        self.assertIn("AST node limit", capped["error"])

    def test_file_filter_excludes_sensitive_and_binary_paths(self):
        from .services.file_filter import evaluate_file_path

        self.assertFalse(evaluate_file_path(".env")["eligible"])
        self.assertFalse(evaluate_file_path("config/.env.production")["eligible"])
        self.assertFalse(evaluate_file_path("keys/id_rsa")["eligible"])
        self.assertFalse(evaluate_file_path("node_modules/pkg/index.js")["eligible"])
        self.assertFalse(evaluate_file_path("venv/lib/site.py")["eligible"])
        self.assertFalse(evaluate_file_path("assets/logo.png")["eligible"])
        self.assertFalse(evaluate_file_path("package-lock.json")["eligible"])
        self.assertFalse(evaluate_file_path("big.py", size_bytes=500_000)["eligible"])
        self.assertEqual(evaluate_file_path("src/app.py", size_bytes=200)["language"], "python")
        self.assertEqual(evaluate_file_path("src/app.js", size_bytes=200)["language"], "javascript")

    @patch("reviews.services.indexing.fetch_blob_content")
    @patch("reviews.services.indexing.fetch_repo_tree")
    @patch("reviews.services.indexing.resolve_branch_commit")
    @patch("reviews.views.verify_repo_access")
    def test_end_to_end_indexing_duplicate_prevention_and_isolation(
        self, mock_access, mock_commit, mock_tree, mock_blob
    ):
        mock_access.return_value = {
            "id": 777,
            "name": "demo-repo",
            "owner": {"login": "acme"},
            "default_branch": "main",
            "private": True,
            "html_url": "https://github.com/acme/demo-repo",
        }
        mock_commit.return_value = "commitsha1111"
        mock_tree.return_value = (
            [
                {"path": ".env", "type": "blob", "sha": "s0", "size": 20},
                {"path": "app.py", "type": "blob", "sha": "s1", "size": 80},
                {"path": "README.md", "type": "blob", "sha": "s2", "size": 30},
            ],
            False,
        )
        mock_blob.side_effect = [
            b"def greet(name):\n    return f'hi {name}'\n",
            b"# Demo Repo\n",
        ]

        res = self.client.post("/api/repos/acme/demo-repo/index/")
        self.assertEqual(res.status_code, 202)
        job_id = res.data["job"]["id"]

        # Duplicate request while queued returns existing active job
        dup = self.client.post("/api/repos/acme/demo-repo/index/")
        self.assertEqual(dup.status_code, 200)
        self.assertTrue(dup.data["already_active"])
        self.assertEqual(dup.data["job"]["id"], job_id)

        process_indexing_job.run(job_id)

        status_res = self.client.get("/api/repos/acme/demo-repo/index/status/")
        self.assertEqual(status_res.status_code, 200)
        idx = status_res.data["repository"]["active_index"]
        self.assertEqual(idx["status"], "complete")
        self.assertEqual(idx["commit_sha"], "commitsha1111")
        self.assertEqual(idx["parsed_python_files"], 1)
        self.assertEqual(idx["text_indexed_files"], 1)
        self.assertEqual(idx["skipped_files"], 1)
        self.assertEqual(idx["function_count"], 1)

        files_res = self.client.get("/api/repos/acme/demo-repo/files/")
        self.assertEqual(files_res.data["total"], 2)
        py_file = next(f for f in files_res.data["files"] if f["path"] == "app.py")
        md_file = next(f for f in files_res.data["files"] if f["path"] == "README.md")
        self.assertEqual(py_file["parse_status"], "parsed")
        self.assertEqual(md_file["parse_status"], "text_only")

        sym_res = self.client.get(f"/api/repos/acme/demo-repo/files/{py_file['id']}/symbols/")
        self.assertEqual(sym_res.status_code, 200)
        self.assertEqual(sym_res.data["symbols"][0]["qualified_name"], "greet")

        # Cross-workspace isolation
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.other_key}")
        self.assertEqual(self.client.get("/api/repos/acme/demo-repo/index/status/").status_code, 404)
        self.assertEqual(self.client.get("/api/repos/acme/demo-repo/files/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/indexing-jobs/{job_id}/").status_code, 404)

    @patch("reviews.services.indexing.resolve_branch_commit")
    def test_failed_reindex_preserves_previous_usable_index_and_retries(self, mock_commit):
        from .services.github import GitHubTransientError

        repo = Repository.objects.create(
            organization=self.org,
            github_id=888,
            owner="acme",
            name="stable-repo",
            full_name="acme/stable-repo",
            last_indexed_commit="goodsha",
            indexing_status="complete",
        )
        good_idx = RepositoryIndexVersion.objects.create(
            repository=repo, commit_sha="goodsha", status="complete"
        )
        repo.active_index = good_idx
        repo.save(update_fields=["active_index"])

        job = IndexingJob.objects.create(
            repository=repo,
            organization=self.org,
            requested_by=self.user,
            status="queued",
            available_at=timezone.now() - timedelta(seconds=1),
        )
        mock_commit.side_effect = GitHubTransientError("rate limit")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            IndexingJob.objects.filter(pk=job.pk).update(available_at=timezone.now() - timedelta(seconds=1))
            process_indexing_job.run(str(job.pk))
            job.refresh_from_db()
            self.assertEqual(job.attempts, attempt)
            if attempt < MAX_ATTEMPTS:
                self.assertEqual(job.status, "queued")
            else:
                self.assertEqual(job.status, "failed")

        repo.refresh_from_db()
        self.assertEqual(repo.active_index_id, good_idx.id)
        self.assertEqual(repo.indexing_status, "complete")

    @patch("reviews.tasks.process_indexing_job.apply_async")
    def test_indexing_broker_recovery_and_membership_revocation(self, apply_async):
        repo = Repository.objects.create(
            organization=self.org,
            github_id=999,
            owner="acme",
            name="leased-repo",
            full_name="acme/leased-repo",
        )
        job = IndexingJob.objects.create(
            repository=repo,
            organization=self.org,
            requested_by=self.user,
            status="running",
            available_at=timezone.now() - timedelta(seconds=5),
        )
        dispatch_due.run()
        self.assertTrue(any(c.kwargs["args"] == [str(job.pk)] for c in apply_async.call_args_list))

        # Revoke workspace membership before worker runs
        OrganizationMember.objects.filter(organization=self.org, user=self.user).delete()
        IndexingJob.objects.filter(pk=job.pk).update(available_at=timezone.now() - timedelta(seconds=1))
        process_indexing_job.run(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.error_message, "workspace_membership_unavailable")

        # Broker down during enqueue_indexing_job logs without raising
        with patch("reviews.tasks.process_indexing_job.apply_async", side_effect=RuntimeError("broker down")):
            enqueue_indexing_job(job.pk)


class Phase2BDependencyAndIncrementalTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("dep-user")
        self.other_user = User.objects.create_user("dep-outsider")
        self.org = Organization.objects.create(name="Shop Org", slug="shop-org")
        self.other_org = Organization.objects.create(name="Other Org", slug="other-org")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        OrganizationMember.objects.create(user=self.other_user, organization=self.other_org, role="owner")
        UserProfile.objects.create(user=self.user, github_id="202", github_token=seal("gh-dep-token"))
        self.key = ApiToken.generate_token(self.user)
        self.other_key = ApiToken.generate_token(self.other_user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key}")

    @patch("reviews.services.indexing.fetch_blob_content")
    @patch("reviews.services.indexing.fetch_repo_tree")
    @patch("reviews.services.indexing.resolve_branch_commit")
    @patch("reviews.views.verify_repo_access")
    def test_import_resolution_function_matching_bfs_and_cycles(
        self, mock_access, mock_commit, mock_tree, mock_blob
    ):
        mock_access.return_value = {
            "id": 3001,
            "name": "shop",
            "owner": {"login": "acme"},
            "default_branch": "main",
            "private": False,
            "html_url": "https://github.com/acme/shop",
        }
        mock_commit.return_value = "sha-v1"
        mock_tree.return_value = (
            [
                {"path": "orders/views.py", "type": "blob", "sha": "b1", "size": 120},
                {"path": "inventory/__init__.py", "type": "blob", "sha": "b2", "size": 5},
                {"path": "inventory/services.py", "type": "blob", "sha": "b3", "size": 120},
                {"path": "inventory/models.py", "type": "blob", "sha": "b4", "size": 120},
            ],
            False,
        )
        mock_blob.side_effect = [
            b"import requests\nfrom inventory.services import reduce_stock as rs\n\ndef place_order(p):\n    return rs(p)\n",
            b"# pkg\n",
            b"from .models import Stock\n\ndef reduce_stock(p):\n    return Stock()\n",
            b"from orders.views import place_order\n\nclass Stock:\n    pass\n",
        ]

        res = self.client.post("/api/repos/acme/shop/index/")
        self.assertEqual(res.status_code, 202)
        process_indexing_job.run(res.data["job"]["id"])

        status_res = self.client.get("/api/repos/acme/shop/index/status/")
        idx = status_res.data["repository"]["active_index"]
        self.assertEqual(idx["resolved_dependencies"], 3)
        self.assertEqual(idx["unresolved_imports"], 1)

        files = self.client.get("/api/repos/acme/shop/files/").data["files"]
        views_file = next(f for f in files if f["path"] == "orders/views.py")
        models_file = next(f for f in files if f["path"] == "inventory/models.py")

        sym_res = self.client.get(f"/api/repos/acme/shop/files/{views_file['id']}/symbols/?depth=2")
        self.assertEqual(sym_res.status_code, 200)
        self.assertEqual(len(sym_res.data["dependencies"]), 1)
        self.assertEqual(sym_res.data["dependencies"][0]["path"], "inventory/services.py")
        self.assertEqual(
            sym_res.data["dependencies"][0]["symbol_references"],
            [{"caller": "place_order", "target_symbol": "reduce_stock", "line": 5}],
        )
        self.assertEqual(len(sym_res.data["used_by"]), 1)
        self.assertEqual(sym_res.data["used_by"][0]["path"], "inventory/models.py")
        related_paths = {r["path"] for r in sym_res.data["related_files"]}
        self.assertEqual(related_paths, {"inventory/services.py", "inventory/models.py"})

        # Cross-workspace isolation
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.other_key}")
        self.assertEqual(
            self.client.get(f"/api/repos/acme/shop/files/{models_file['id']}/symbols/").status_code,
            404,
        )

    @patch("reviews.services.indexing.fetch_blob_content")
    @patch("reviews.services.indexing.fetch_repo_tree")
    @patch("reviews.services.indexing.resolve_branch_commit")
    @patch("reviews.views.verify_repo_access")
    def test_incremental_indexing_reuses_unchanged_and_renamed_and_preserves_on_failure(
        self, mock_access, mock_commit, mock_tree, mock_blob
    ):
        mock_access.return_value = {
            "id": 3002,
            "name": "inc",
            "owner": {"login": "acme"},
            "default_branch": "main",
            "private": False,
            "html_url": "https://github.com/acme/inc",
        }
        mock_commit.return_value = "sha-1"
        mock_tree.return_value = (
            [
                {"path": "a.py", "type": "blob", "sha": "sha-a", "size": 40},
                {"path": "b.py", "type": "blob", "sha": "sha-b1", "size": 40},
                {"path": "old.py", "type": "blob", "sha": "sha-old", "size": 40},
            ],
            False,
        )
        mock_blob.side_effect = [
            b"def keep():\n    return 1\n",
            b"def mod():\n    return 1\n",
            b"def moved():\n    return 2\n",
        ]
        res1 = self.client.post("/api/repos/acme/inc/index/")
        process_indexing_job.run(res1.data["job"]["id"])
        self.assertEqual(mock_blob.call_count, 3)

        # Second index: a.py unchanged, b.py modified, old.py renamed -> renamed.py, c.py new
        mock_blob.reset_mock()
        mock_commit.return_value = "sha-2"
        mock_tree.return_value = (
            [
                {"path": "a.py", "type": "blob", "sha": "sha-a", "size": 40},
                {"path": "b.py", "type": "blob", "sha": "sha-b2", "size": 60},
                {"path": "renamed.py", "type": "blob", "sha": "sha-old", "size": 40},
                {"path": "c.py", "type": "blob", "sha": "sha-c", "size": 50},
            ],
            False,
        )
        mock_blob.side_effect = [
            b"from a import keep\ndef mod():\n    return keep()\n",
            b"def added():\n    return 3\n",
        ]
        res2 = self.client.post("/api/repos/acme/inc/index/")
        process_indexing_job.run(res2.data["job"]["id"])

        # Only b.py and c.py were downloaded!
        self.assertEqual(mock_blob.call_count, 2)
        idx2 = self.client.get("/api/repos/acme/inc/index/status/").data["repository"]["active_index"]
        self.assertEqual(idx2["commit_sha"], "sha-2")
        self.assertEqual(idx2["unchanged_reused_files"], 2)
        self.assertEqual(idx2["modified_files"], 1)
        self.assertEqual(idx2["new_files"], 2)
        self.assertEqual(idx2["deleted_files"], 1)
        self.assertEqual(idx2["files_downloaded"], 2)
        self.assertEqual(idx2["resolved_dependencies"], 1)

        # Third index fails -> sha-2 index remains active
        from .services.github import GitHubAccessError

        mock_commit.side_effect = GitHubAccessError("revoked")
        res3 = self.client.post("/api/repos/acme/inc/index/")
        process_indexing_job.run(res3.data["job"]["id"])
        status3 = self.client.get("/api/repos/acme/inc/index/status/").data
        self.assertEqual(status3["latest_job"]["status"], "failed")
        self.assertEqual(status3["repository"]["active_index"]["commit_sha"], "sha-2")


class Phase2CContextRetrievalTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rag-user")
        self.other_user = User.objects.create_user("rag-outsider")
        self.org = Organization.objects.create(name="RAG Org", slug="rag-org")
        self.other_org = Organization.objects.create(name="RAG Other", slug="rag-other")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        OrganizationMember.objects.create(user=self.other_user, organization=self.other_org, role="owner")
        UserProfile.objects.create(user=self.user, github_id="303", github_token=seal("gh-rag-token"))
        self.key = ApiToken.generate_token(self.user)
        self.other_key = ApiToken.generate_token(self.other_user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key}")

    @patch("reviews.services.indexing.fetch_blob_content")
    @patch("reviews.services.indexing.fetch_repo_tree")
    @patch("reviews.services.indexing.resolve_branch_commit")
    @patch("reviews.views.verify_repo_access")
    def test_structural_rag_prioritization_budget_commit_and_isolation(
        self, mock_access, mock_commit, mock_tree, mock_blob
    ):
        from .services.context_retrieval import retrieve_repository_context

        mock_access.return_value = {
            "id": 4001,
            "name": "ecommerce",
            "owner": {"login": "acme"},
            "default_branch": "main",
            "private": False,
            "html_url": "https://github.com/acme/ecommerce",
        }
        mock_commit.return_value = "ragsha1"
        mock_tree.return_value = (
            [
                {"path": "orders/views.py", "type": "blob", "sha": "s1", "size": 200},
                {"path": "inventory/services.py", "type": "blob", "sha": "s2", "size": 200},
                {"path": "inventory/models.py", "type": "blob", "sha": "s3", "size": 200},
                {"path": "payments/gateway.py", "type": "blob", "sha": "s4", "size": 200},
                {"path": "README.md", "type": "blob", "sha": "s5", "size": 100},
            ],
            False,
        )
        mock_blob.side_effect = [
            (
                b"from inventory.services import reduce_stock\n\n"
                b"def place_order(product):\n"
                b"    return reduce_stock(product)\n\n"
                b"def other_view():\n"
                b"    return 'ok'\n"
            ),
            (
                b"from inventory.models import Stock\n\n"
                b"def unused_helper():\n"
                b"    return 0\n\n"
                b"def reduce_stock(product):\n"
                b"    return Stock.decrement(product)\n"
            ),
            b"class Stock:\n    @staticmethod\n    def decrement(p):\n        return True\n",
            b"from orders.views import place_order\n\ndef audit():\n    return place_order('x')\n",
            b"# Ecommerce\nLine 2\nLine 3\n",
        ]

        res = self.client.post("/api/repos/acme/ecommerce/index/")
        process_indexing_job.run(res.data["job"]["id"])
        repo = Repository.objects.get(organization=self.org, full_name="acme/ecommerce")

        # 1. Prioritized retrieval + direct symbol matching + BFS depth 2 + deleted/non-Python handling
        pkg = retrieve_repository_context(
            repository=repo,
            target_commit="ragsha1",
            changed_files=[
                {"path": "orders/views.py", "change_type": "modified", "start_line": 3, "end_line": 4},
                {"path": "README.md", "change_type": "added", "start_line": 2, "end_line": 2},
                {"path": "removed.py", "change_type": "deleted", "start_line": 1, "end_line": 5},
            ],
            max_bfs_depth=2,
        )
        self.assertEqual(pkg["status"], "ready")
        self.assertEqual(pkg["commit_sha"], "ragsha1")
        files_in_ctx = [(c["priority"], c["file"], c["symbol"]) for c in pkg["context"]]
        self.assertIn((1, "orders/views.py", "place_order"), files_in_ctx)
        self.assertIn((1, "README.md", ""), files_in_ctx)
        self.assertIn((2, "inventory/services.py", "reduce_stock"), files_in_ctx)
        self.assertIn((4, "payments/gateway.py", "audit"), files_in_ctx)
        self.assertIn((5, "inventory/models.py", ""), files_in_ctx)
        self.assertFalse(any(c["file"] == "removed.py" for c in pkg["context"]))

        # Verify priorities are monotonically ordered
        priorities = [c["priority"] for c in pkg["context"]]
        self.assertEqual(priorities, sorted(priorities))

        # 2. Budget enforcement (max_snippets, max_lines_per_snippet, max_total_chars)
        tight = retrieve_repository_context(
            repository=repo,
            target_commit="ragsha1",
            changed_files=[{"path": "orders/views.py", "start_line": 3, "end_line": 4}],
            max_snippets=2,
            max_lines_per_snippet=1,
            max_total_chars=500,
        )
        self.assertEqual(tight["statistics"]["selected_snippets"], 2)
        self.assertGreater(tight["statistics"]["truncated_snippets"], 0)
        self.assertGreater(tight["statistics"]["omitted_snippets"], 0)

        # 3. Commit mismatch & empty context
        mismatch = retrieve_repository_context(
            repository=repo,
            target_commit="different_sha",
            changed_files=["orders/views.py"],
        )
        self.assertEqual(mismatch["status"], "index_mismatch")
        self.assertEqual(mismatch["context"], [])

        empty = retrieve_repository_context(
            repository=repo,
            target_commit="ragsha1",
            changed_files=["nonexistent.py"],
        )
        self.assertEqual(empty["status"], "empty")

        # 4. API preview endpoint + cross-workspace isolation
        views_file = RepositoryFile.objects.get(index_version=repo.active_index, path="orders/views.py")
        api_res = self.client.post(
            "/api/repos/acme/ecommerce/context/preview/",
            {"file_id": views_file.id, "start_line": 3, "end_line": 4, "commit_sha": "ragsha1"},
            format="json",
        )
        self.assertEqual(api_res.status_code, 200)
        self.assertEqual(api_res.data["status"], "ready")

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.other_key}")
        self.assertEqual(
            self.client.post(
                "/api/repos/acme/ecommerce/context/preview/",
                {"file_id": views_file.id},
                format="json",
            ).status_code,
            404,
        )


class Phase3ACoreRAGTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.env = patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "",
                "GITHUB_WEBHOOK_SECRET": "unit-test",
                "GITHUB_REPO": "acme/app",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user = User.objects.create_user("rag3a-user")
        self.org = Organization.objects.create(name="RAG3A Org", slug="rag3a-org")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        UserProfile.objects.create(user=self.user, github_id="404", github_token=seal("gh-3a-token"))
        self.key = ApiToken.generate_token(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key}")

    @patch("reviews.services.gemini.genai.Client")
    @patch("reviews.services.review.fetch_pr_metadata")
    @patch("reviews.views.fetch_pr_files")
    @patch("reviews.services.indexing.fetch_blob_content")
    @patch("reviews.services.indexing.fetch_repo_tree")
    @patch("reviews.services.indexing.resolve_branch_commit")
    @patch("reviews.views.verify_repo_access")
    def test_repository_aware_pr_review_augments_prompt_and_preserves_metadata(
        self, mock_access, mock_commit, mock_tree, mock_blob, mock_pr_files, mock_pr_meta, mock_genai
    ):
        mock_access.return_value = {
            "id": 5001,
            "name": "app",
            "owner": {"login": "acme"},
            "default_branch": "main",
            "private": False,
            "html_url": "https://github.com/acme/app",
        }
        mock_commit.return_value = "prhead1"
        mock_tree.return_value = (
            [
                {"path": "orders/views.py", "type": "blob", "sha": "b1", "size": 100},
                {"path": "inventory/services.py", "type": "blob", "sha": "b2", "size": 100},
            ],
            False,
        )
        mock_blob.side_effect = [
            b"from inventory.services import reduce_stock\ndef place_order(p):\n    return reduce_stock(p)\n",
            b"def reduce_stock(p):\n    return p - 1\n",
        ]
        idx_res = self.client.post("/api/repos/acme/app/index/")
        process_indexing_job.run(idx_res.data["job"]["id"])

        mock_pr_files.return_value = (
            [{"filename": "orders/views.py", "patch": "@@ -1,2 +1,3 @@\n from inventory.services import reduce_stock\n def place_order(p):\n+    return reduce_stock(p)"}],
            False,
        )
        mock_pr_meta.return_value = {
            "head_sha": "prhead1",
            "head_repo": "acme/app",
            "base_repo": "acme/app",
            "is_fork": False,
        }
        fake_resp = Mock(
            text=json.dumps({
                "summary": "Repository-aware review completed.",
                "issues": [{
                    "line": 3,
                    "severity": "medium",
                    "category": "Bug",
                    "problem": "Missing validation before reducing stock",
                    "why_it_matters": "Negative input can corrupt stock count.",
                    "suggested_fix": "Validate p > 0 before calling reduce_stock(p).",
                    "confidence": 90,
                }],
            }),
            usage_metadata=Mock(prompt_token_count=120, candidates_token_count=40, total_token_count=160),
        )
        fake_client = mock_genai.return_value.__enter__.return_value
        fake_client.models.generate_content.return_value = fake_resp

        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-key"}):
            res = self.client.post(
                "/api/reviews/from-pr/",
                {"pr_url": "https://github.com/acme/app/pull/10"},
                format="json",
            )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data["context_mode"], "repository_aware")
        self.assertEqual(res.data["commit_sha"], "prhead1")
        self.assertTrue(res.data["context_metadata"]["context_included"])
        self.assertEqual(res.data["context_metadata"]["statistics"]["token_usage"]["total_token_count"], 160)

        sent_prompt = fake_client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("Retrieved Repository Context (commit: prhead1", sent_prompt)
        self.assertIn("return p - 1", sent_prompt)

        # Standalone code review remains standalone
        code_res = self.client.post("/api/reviews/", {"language": "py", "code": "x = 1"}, format="json")
        self.assertEqual(code_res.status_code, 201)
        self.assertEqual(code_res.data["context_mode"], "standalone")

    @patch("reviews.tasks.post_pr_comment")
    @patch("reviews.tasks.fetch_pr_metadata")
    @patch("reviews.tasks.fetch_pr_files")
    @patch("reviews.services.indexing.fetch_blob_content")
    @patch("reviews.services.indexing.fetch_repo_tree")
    @patch("reviews.tasks.verify_repo_access")
    def test_webhook_missing_index_schedules_nonblocking_and_falls_back_on_failure(
        self, mock_access, mock_tree, mock_blob, mock_pr_files, mock_pr_meta, mock_comment
    ):
        mock_access.return_value = {
            "id": 5002,
            "name": "app",
            "owner": {"login": "acme"},
            "default_branch": "main",
            "private": False,
            "html_url": "https://github.com/acme/app",
        }
        mock_pr_files.return_value = (
            [{"filename": "app.py", "patch": "@@ -1,1 +1,2 @@\n x = 1\n+token = 'fake_secret_value'"}],
            False,
        )
        mock_pr_meta.return_value = {
            "head_sha": "prhead2",
            "head_repo": "acme/app",
            "base_repo": "acme/app",
            "is_fork": False,
        }
        mock_comment.return_value = {"id": 88}

        body = json.dumps({
            "action": "opened",
            "pull_request": {"number": 11, "html_url": "https://github.com/acme/app/pull/11"},
            "repository": {"name": "app", "owner": {"login": "acme"}},
        }).encode()
        sig = hmac.new(b"unit-test", body, hashlib.sha256).hexdigest()
        RepositoryHook.objects.create(
            repository="acme/app", organization=self.org, installer=self.user, hook_id=99
        )
        hook_sig = hmac.new(
            hmac.new(b"unit-test", f"{self.org.pk}/acme/app".encode(), hashlib.sha256).hexdigest().encode(),
            body,
            hashlib.sha256,
        ).hexdigest()
        resp = self.client.generic(
            "POST",
            "/api/webhooks/github/",
            body,
            content_type="application/json",
            HTTP_X_GITHUB_EVENT="pull_request",
            HTTP_X_GITHUB_DELIVERY="deliv-rag-1",
            HTTP_X_HUB_SIGNATURE_256="sha256=" + hook_sig,
        )
        self.assertEqual(resp.status_code, 202)

        # First worker run schedules indexing job without blocking
        process_delivery.run("deliv-rag-1")
        job = WebhookDelivery.objects.get(pk="deliv-rag-1")
        self.assertEqual(job.status, "queued")
        self.assertEqual(job.last_error, "waiting_for_index")
        idx_job = IndexingJob.objects.get(target_commit="prhead2")
        self.assertFalse(idx_job.is_branch_head)

        # Give the commit-specific index time to finish without consuming a generation attempt.
        WebhookDelivery.objects.filter(pk=job.pk).update(available_at=timezone.now() - timedelta(seconds=1))
        process_delivery.run(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.last_error, "waiting_for_index")
        self.assertIsNone(job.review_id)
        self.assertEqual(job.attempts, 1)

        # Simulate indexing failure -> webhook falls back cleanly to diff_only + heuristic (no GEMINI_API_KEY)
        IndexingJob.objects.filter(pk=idx_job.pk).update(status=IndexingJob.STATUS_FAILED)
        WebhookDelivery.objects.filter(pk="deliv-rag-1").update(available_at=timezone.now() - timedelta(seconds=1))
        process_delivery.run("deliv-rag-1")
        job.refresh_from_db()
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.review.context_mode, "diff_only")
        self.assertEqual(job.review.status, "heuristic")
        self.assertEqual(job.review.context_metadata["fallback_reason"], "index_failed")
        mock_comment.assert_called_once()

    def test_extract_changed_files_handles_deleted_files(self):
        from .services.github import extract_changed_files_from_patches

        changed = extract_changed_files_from_patches([
            {"filename": "a.py", "status": "modified", "patch": "@@ -1,2 +1,2 @@\n-old\n+new\n ctx"},
            {"filename": "gone.py", "status": "removed", "patch": "@@ -1,2 +0,0 @@\n-a\n-b"},
        ])
        self.assertEqual(changed[0], {"path": "a.py", "change_type": "modified", "lines": [1]})
        self.assertEqual(changed[1], {"path": "gone.py", "change_type": "deleted", "lines": []})


class Phase3BEvidenceValidationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.env = patch.dict(
            os.environ,
            {
                "GEMINI_API_KEY": "",
                "GITHUB_WEBHOOK_SECRET": "unit-test",
                "GITHUB_REPO": "acme/shop",
                "ENABLE_GITHUB_INLINE_COMMENTS": "false",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.user = User.objects.create_user("ev-user")
        self.org = Organization.objects.create(name="EV Org", slug="ev-org")
        OrganizationMember.objects.create(user=self.user, organization=self.org, role="owner")
        UserProfile.objects.create(user=self.user, github_id="505", github_token=seal("gh-ev-token"))
        self.key = ApiToken.generate_token(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key}")

    def test_evidence_validation_cases(self):
        from .services.evidence_validation import (
            STATUS_NOT_APPLICABLE,
            STATUS_PARTIALLY_SUPPORTED,
            STATUS_SOURCE_VERIFIED,
            STATUS_UNSUPPORTED,
            validate_finding_evidence,
        )

        repo = Repository.objects.create(
            organization=self.org, github_id=6001, owner="acme", name="shop", full_name="acme/shop"
        )
        idx = RepositoryIndexVersion.objects.create(repository=repo, commit_sha="sha3b", status="complete")
        f1 = RepositoryFile.objects.create(
            index_version=idx, path="orders/views.py", language="python", parse_status="parsed", line_count=5
        )
        f2 = RepositoryFile.objects.create(
            index_version=idx, path="inventory/services.py", language="python", parse_status="parsed", line_count=5
        )
        CodeSymbol.objects.create(
            file=f1, name="place_order", qualified_name="place_order", symbol_type="function", start_line=1, end_line=4
        )
        CodeDependency.objects.create(
            index_version=idx, source_file=f1, target_file=f2, import_name="inventory.services", source_line=1
        )
        # Note: f3 is in index_version, but NOT in repo_context supplied to Gemini!
        RepositoryFile.objects.create(
            index_version=idx, path="not_sent.py", language="python", parse_status="parsed", line_count=2
        )

        supplied_diff = {"orders/views.py": {3: "    reduce_stock(p)", 4: "    process_payment(p)"}}
        repo_context = {
            "commit_sha": "sha3b",
            "context": [
                {"file": "inventory/services.py", "start_line": 10, "source": "def reduce_stock(p):\n    save_stock(p)"}
            ],
        }

        # 1. Valid primary + valid cross-file supporting evidence -> source_verified
        ok = validate_finding_evidence(
            {
                "file": "orders/views.py",
                "line": 3,
                "end_line": 4,
                "symbol_name": "place_order",
                "problematic_source": "reduce_stock(p)",
                "supporting_evidence": [
                    {
                        "file": "inventory/services.py",
                        "start_line": 10,
                        "end_line": 11,
                        "quoted_source": "save_stock(p)",
                        "explanation": "Commits stock before payment.",
                    }
                ],
            },
            supplied_diff_lines=supplied_diff,
            repo_context=repo_context,
            index_version=idx,
        )
        self.assertEqual(ok["validation_status"], STATUS_SOURCE_VERIFIED)
        self.assertFalse(ok["validation_details"]["runtime_verified"])
        self.assertIn("reduce_stock(p)", ok["original_source"])
        self.assertTrue(ok["supporting_evidence"][0]["dependency_supported"])

        # 2. Invented file path -> unsupported
        bad_file = validate_finding_evidence(
            {"file": "ghost.py", "line": 1},
            supplied_diff_lines=supplied_diff,
            repo_context=repo_context,
            index_version=idx,
        )
        self.assertEqual(bad_file["validation_status"], STATUS_UNSUPPORTED)

        # 3. Invalid line number -> unsupported
        bad_line = validate_finding_evidence(
            {"file": "orders/views.py", "line": 999},
            supplied_diff_lines=supplied_diff,
            repo_context=repo_context,
            index_version=idx,
        )
        self.assertEqual(bad_line["validation_status"], STATUS_UNSUPPORTED)

        # 4. Incorrect quoted source -> unsupported
        bad_quote = validate_finding_evidence(
            {"file": "orders/views.py", "line": 3, "problematic_source": "completely_different_call()"},
            supplied_diff_lines=supplied_diff,
            repo_context=repo_context,
            index_version=idx,
        )
        self.assertEqual(bad_quote["validation_status"], STATUS_UNSUPPORTED)

        # 5. Incorrect symbol name -> unsupported
        bad_sym = validate_finding_evidence(
            {"file": "orders/views.py", "line": 3, "symbol_name": "nonexistent_fn"},
            supplied_diff_lines=supplied_diff,
            repo_context=repo_context,
            index_version=idx,
        )
        self.assertEqual(bad_sym["validation_status"], STATUS_UNSUPPORTED)

        # 6. Supporting evidence in index but NOT supplied to Gemini -> partially_supported
        unsup_ev = validate_finding_evidence(
            {
                "file": "orders/views.py",
                "line": 3,
                "supporting_evidence": [
                    {"file": "not_sent.py", "start_line": 1, "end_line": 2, "quoted_source": "x", "explanation": "y"}
                ],
            },
            supplied_diff_lines=supplied_diff,
            repo_context=repo_context,
            index_version=idx,
        )
        self.assertEqual(unsup_ev["validation_status"], STATUS_PARTIALLY_SUPPORTED)

        # 7. Commit mismatch -> unsupported
        mismatch = validate_finding_evidence(
            {"file": "orders/views.py", "line": 3},
            supplied_diff_lines=supplied_diff,
            repo_context={"commit_sha": "other_sha", "context": []},
            index_version=idx,
        )
        self.assertEqual(mismatch["validation_status"], STATUS_UNSUPPORTED)

        # 8. Heuristic fallback -> not_applicable
        heur = validate_finding_evidence({"file": "orders/views.py", "line": 3}, is_heuristic=True)
        self.assertEqual(heur["validation_status"], STATUS_NOT_APPLICABLE)

    @patch("reviews.tasks.find_inline_comment")
    @patch("reviews.tasks.post_pr_inline_comment")
    @patch("reviews.tasks.post_pr_comment")
    @patch("reviews.tasks.fetch_pr_metadata")
    def test_inline_comment_gating_reconciliation_and_failure_isolation(
        self, mock_meta, mock_summary, mock_inline_post, mock_inline_find
    ):
        from .tasks import _publish_inline_comments

        review = Review.objects.create(
            organization=self.org,
            created_by=self.user,
            source=Review.SOURCE_PR,
            pr_url="https://github.com/acme/shop/pull/5",
            status="ai",
            commit_sha="headsha5",
            patches={"orders/views.py": "@@ -1,1 +1,2 @@\n x = 1\n+y = 2"},
        )
        ok_issue = Issue.objects.create(
            review=review,
            file="orders/views.py",
            line=2,
            severity="high",
            category="Bug",
            problem="Bad y",
            why_it_matters="Breaks",
            suggested_fix="Fix y",
            confidence=95,
            validation_status="source_verified",
        )
        bad_issue = Issue.objects.create(
            review=review,
            file="orders/views.py",
            line=1,  # context line, not added!
            severity="medium",
            category="Bug",
            problem="Context line",
            why_it_matters="Should be skipped",
            suggested_fix="Skip",
            confidence=85,
            validation_status="source_verified",
        )
        unsup_issue = Issue.objects.create(
            review=review,
            file="orders/views.py",
            line=2,
            severity="low",
            category="Bug",
            problem="Unsupported",
            why_it_matters="Should be skipped",
            suggested_fix="Skip",
            confidence=85,
            validation_status="unsupported",
        )
        job = Mock(repository="acme/shop", pull_number=5, payload_digest="dig5", review=review)

        # Disabled by default -> no inline comments posted
        _publish_inline_comments(job, "acme", "shop", "tok")
        mock_inline_post.assert_not_called()

        # Enabled + matching head_sha -> posts only ok_issue, skips bad_issue and unsup_issue
        mock_meta.return_value = {"head_sha": "headsha5"}
        mock_inline_post.return_value = {"id": 444}
        with patch.dict(os.environ, {"ENABLE_GITHUB_INLINE_COMMENTS": "true"}):
            _publish_inline_comments(job, "acme", "shop", "tok")
        ok_issue.refresh_from_db()
        bad_issue.refresh_from_db()
        unsup_issue.refresh_from_db()
        self.assertEqual(ok_issue.github_comment_status, "posted")
        self.assertEqual(ok_issue.github_comment_id, 444)
        self.assertEqual(bad_issue.github_comment_status, "skipped")
        self.assertEqual(unsup_issue.github_comment_status, "skipped")
        mock_inline_post.assert_called_once()

        # Ambiguous pending retry reconciles via find_inline_comment instead of reposting
        pending_issue = Issue.objects.create(
            review=review,
            file="orders/views.py",
            line=2,
            severity="high",
            category="Bug",
            problem="Retry",
            why_it_matters="Retry",
            suggested_fix="Fix",
            confidence=90,
            validation_status="source_verified",
            github_comment_status="pending",
        )
        mock_inline_find.return_value = 555
        with patch.dict(os.environ, {"ENABLE_GITHUB_INLINE_COMMENTS": "true"}):
            _publish_inline_comments(job, "acme", "shop", "tok")
        pending_issue.refresh_from_db()
        self.assertEqual(pending_issue.github_comment_id, 555)
        self.assertEqual(pending_issue.github_comment_status, "posted")
        mock_inline_post.assert_called_once()

        # Head commit changed -> skips remaining issues
        changed_issue = Issue.objects.create(
            review=review,
            file="orders/views.py",
            line=2,
            severity="high",
            category="Bug",
            problem="Stale commit",
            why_it_matters="Stale",
            suggested_fix="Fix",
            confidence=90,
            validation_status="source_verified",
        )
        mock_meta.return_value = {"head_sha": "newer_sha"}
        with patch.dict(os.environ, {"ENABLE_GITHUB_INLINE_COMMENTS": "true"}):
            _publish_inline_comments(job, "acme", "shop", "tok")
        changed_issue.refresh_from_db()
        self.assertEqual(changed_issue.github_comment_status, "skipped")


class Phase4WorkspaceTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="p4user", password="pw")
        self.org = Organization.objects.create(name="P4 Org", slug="p4-org")
        OrganizationMember.objects.create(organization=self.org, user=self.user, role="owner")
        self.other_user = User.objects.create_user(username="p4other", password="pw")
        self.other_org = Organization.objects.create(name="P4 Other", slug="p4-other")
        OrganizationMember.objects.create(organization=self.other_org, user=self.other_user, role="owner")
        self.client.force_authenticate(user=self.user)

        self.repo = Repository.objects.create(
            organization=self.org,
            github_id=7001,
            owner="acme",
            name="shop",
            full_name="acme/shop",
            default_branch="main",
            is_private=False,
        )
        self.index_version = RepositoryIndexVersion.objects.create(
            repository=self.repo,
            branch="main",
            commit_sha="sha_p4_111",
            status="complete",
        )
        RepositoryFile.objects.create(
            index_version=self.index_version,
            path="orders/views.py",
            language="python",
            parse_status="parsed",
            size_bytes=64,
            line_count=4,
            content="def create_order():\n    return True\n",
        )
        self.review = Review.objects.create(
            organization=self.org,
            created_by=self.user,
            source=Review.SOURCE_PR,
            pr_url="https://github.com/acme/shop/pull/19",
            commit_sha="sha_p4_111",
            index_version=self.index_version,
            summary="Looks good overall",
            context_metadata={"warnings": ["Partial context for helper"]},
        )
        self.issue = Issue.objects.create(
            review=self.review,
            title="Null check missing",
            file="orders/views.py",
            line=2,
            end_line=2,
            symbol_name="create_order",
            severity="high",
            category="Bug",
            problem="Missing guard",
            why_it_matters="May raise AttributeError",
            root_cause="Caller can pass None.",
            potential_impact="500 error on checkout.",
            original_source="    return True",
            proposed_replacement="    return bool(order)",
            suggested_fix="Guard against None.",
            fix_explanation="Prevents AttributeError.",
            supporting_evidence=[{"file": "orders/models.py", "line": 10, "reason": "Nullable field"}],
            confidence=91,
            validation_status="source_verified",
            validation_details={"reason": "Verified against indexed line."},
        )

    def test_issue_status_validation_persistence_and_isolation(self):
        res = self.client.post(f"/api/issues/{self.issue.id}/status/", {"review_status": "addressed"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["review_status"], "addressed")
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.review_status, Issue.REVIEW_ADDRESSED)
        self.assertEqual(self.issue.validation_status, "source_verified")

        bad = self.client.post(f"/api/issues/{self.issue.id}/status/", {"review_status": "invalid"}, format="json")
        self.assertEqual(bad.status_code, 400)

        self.client.force_authenticate(user=self.other_user)
        cross = self.client.post(f"/api/issues/{self.issue.id}/status/", {"review_status": "dismissed"}, format="json")
        self.assertEqual(cross.status_code, 404)

    def test_review_source_endpoint_auth_and_isolation(self):
        ok = self.client.get(f"/api/reviews/{self.review.id}/source/?file=orders/views.py")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.data["commit_sha"], "sha_p4_111")
        self.assertIn("def create_order():", ok.data["source"])

        missing_param = self.client.get(f"/api/reviews/{self.review.id}/source/")
        self.assertEqual(missing_param.status_code, 400)

        missing_file = self.client.get(f"/api/reviews/{self.review.id}/source/?file=orders/nope.py")
        self.assertEqual(missing_file.status_code, 404)

        self.repo.is_private = True
        self.repo.save(update_fields=["is_private"])
        forbidden = self.client.get(f"/api/reviews/{self.review.id}/source/?file=orders/views.py")
        self.assertEqual(forbidden.status_code, 403)

        self.client.force_authenticate(user=self.other_user)
        cross = self.client.get(f"/api/reviews/{self.review.id}/source/?file=orders/views.py")
        self.assertEqual(cross.status_code, 404)

    @patch("reviews.views.chat_about_issue")
    def test_issue_ai_chat_passes_finding_and_review_context(self, mock_chat):
        mock_chat.return_value = "Root cause is a missing None check."
        res = self.client.post(
            f"/api/issues/{self.issue.id}/chat/",
            {"question": "Why is this risky?", "history": []},
            format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["response"], "Root cause is a missing None check.")
        mock_chat.assert_called_once()
        issue_payload = mock_chat.call_args[0][0]
        self.assertEqual(issue_payload["root_cause"], "Caller can pass None.")
        self.assertEqual(issue_payload["potential_impact"], "500 error on checkout.")
        self.assertEqual(issue_payload["commit_sha"], "sha_p4_111")
        self.assertEqual(issue_payload["validation_status"], "source_verified")
        self.assertEqual(issue_payload["context_warnings"], ["Partial context for helper"])
        self.assertEqual(len(issue_payload["supporting_evidence"]), 1)


class Phase5AEvaluationTests(APITestCase):
    def test_dataset_loading_and_filtering(self):
        from .evaluation.dataset import load_test_cases

        all_cases = load_test_cases()
        self.assertEqual(len(all_cases), 10)
        self.assertEqual([c["id"] for c in all_cases], [f"TC{i:02d}" for i in range(1, 11)])
        subset = load_test_cases(["tc01", "TC06"])
        self.assertEqual([c["id"] for c in subset], ["TC01", "TC06"])

    def test_accuracy_metrics_zero_denominator_and_duplicate_handling(self):
        from .evaluation.dataset import load_test_cases
        from .evaluation.metrics import compute_accuracy_metrics, match_case_findings

        tc01 = load_test_cases(["TC01"])[0]
        # Duplicate findings for the same bug count as 1 TP + 1 deduplicated duplicate
        preds = [
            {
                "file": "orders/pricing.py",
                "line": 6,
                "category": "Bug",
                "problem": "Division by zero when item_count is 0",
                "suggested_fix": "Guard item_count == 0 before dividing.",
                "validation_status": "source_verified",
            },
            {
                "file": "orders/pricing.py",
                "line": 6,
                "category": "Bug",
                "problem": "ZeroDivisionError on item_count",
                "suggested_fix": "Check if item_count <= 0.",
                "validation_status": "diff_verified",
            },
        ]
        matched = match_case_findings(tc01, preds)
        self.assertEqual(matched["tp"], 1)
        self.assertEqual(matched["fp"], 0)
        self.assertEqual(matched["fn"], 0)
        self.assertEqual(matched["duplicate_matches"], 1)

        # Ambiguous location-only match (keywords unrelated)
        ambiguous_match = match_case_findings(
            tc01,
            [{"file": "orders/pricing.py", "line": 6, "category": "Style", "problem": "Rename variable"}],
        )
        self.assertEqual(len(ambiguous_match["ambiguous"]), 1)
        self.assertEqual(ambiguous_match["tp"], 0)

        agg = compute_accuracy_metrics([matched])
        self.assertEqual(agg["precision"], 1.0)
        self.assertEqual(agg["recall"], 1.0)
        self.assertEqual(agg["f1_score"], 1.0)

        # Zero denominator convention -> None
        empty_agg = compute_accuracy_metrics([match_case_findings(tc01, [])])
        self.assertIsNone(empty_agg["precision"])
        self.assertEqual(empty_agg["recall"], 0.0)
        self.assertIsNone(empty_agg["f1_score"])

    def test_retrieval_quality_and_prompt_size_evaluation(self):
        from .evaluation.dataset import load_test_cases
        from .evaluation.metrics import evaluate_retrieval_quality
        from .evaluation.runner import run_retrieval_and_prompt_benchmark

        tc06 = load_test_cases(["TC06"])[0]
        q_ok = evaluate_retrieval_quality(
            tc06,
            {
                "context": [
                    {"file": "orders/fulfillment.py", "symbol": "confirm_order"},
                    {"file": "inventory/stock.py", "symbol": "reserve_stock"},
                ],
                "statistics": {"duration_ms": 2.5, "total_chars": 300, "truncated_snippets": 0},
            },
        )
        self.assertTrue(q_ok["sufficient_for_cross_file"])
        self.assertEqual(q_ok["missing_required_evidence"], [])

        res = run_retrieval_and_prompt_benchmark([tc06], runs=2)
        self.assertEqual(res["runs_per_case"], 2)
        case_res = res["cases"][0]
        self.assertGreater(
            case_res["prompt_sizes"]["rag_total_prompt_chars"],
            case_res["prompt_sizes"]["diff_only_prompt_chars"],
        )

    def test_indexing_benchmark_stats_and_missing_gemini_key(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from .evaluation.dataset import load_test_cases
        from .evaluation.runner import (
            execute_benchmarks,
            run_indexing_benchmark,
            run_review_benchmark,
            write_benchmark_reports,
        )

        idx_bench = run_indexing_benchmark()
        scenarios = idx_bench["scenarios"]
        self.assertEqual(len(scenarios), 4)
        self.assertEqual(scenarios[0]["total_eligible_files"], 100)
        self.assertEqual(scenarios[1]["files_downloaded"], 5)
        self.assertEqual(scenarios[2]["files_downloaded"], 0)
        self.assertEqual(scenarios[2]["download_reduction_pct"], 100.0)

        tc01 = load_test_cases(["TC01"])
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            skipped = run_review_benchmark(tc01, live_gemini=True)
        self.assertEqual(skipped["status"], "skipped")
        self.assertIn("GEMINI_API_KEY", skipped["reason"])

        # Isolation & no GitHub comments published
        before_reviews = Review.objects.count()
        before_orgs = Organization.objects.count()
        with patch("reviews.services.github.post_pr_comment") as mock_c, patch(
            "reviews.services.github.post_pr_inline_comment"
        ) as mock_ic:
            report = execute_benchmarks(case_ids=["TC01"], runs=1, live_gemini=False, skip_indexing=True)
            mock_c.assert_not_called()
            mock_ic.assert_not_called()
        self.assertEqual(Review.objects.count(), before_reviews)
        self.assertEqual(Organization.objects.count(), before_orgs)

        with TemporaryDirectory() as tmp:
            md_p, json_p = write_benchmark_reports(report, Path(tmp))
            self.assertTrue(md_p.exists())
            self.assertTrue(json_p.exists())
            md_text = md_p.read_text(encoding="utf-8")
            self.assertIn("Metric | Diff-only | Structural RAG | Difference", md_text)


class Phase5BOptimizationAndReliabilityTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="p5buser", password="pw")
        self.org = Organization.objects.create(name="P5B Org", slug="p5b-org")
        OrganizationMember.objects.create(organization=self.org, user=self.user, role="owner")
        self.client.force_authenticate(user=self.user)
        self.repo = Repository.objects.create(
            organization=self.org,
            github_id=880001,
            owner="acme",
            name="opt",
            full_name="acme/opt",
            default_branch="main",
            is_private=False,
        )
        self.files = {
            "core/helpers.py": "class Calc:\n    def add(self, a, b):\n        return a + b\n",
            "app/service.py": "from core.helpers import Calc\n\ndef run():\n    return Calc().add(1, 2)\n",
        }
        self.tree = [
            {
                "path": path,
                "type": "blob",
                "sha": hashlib.sha1(src.encode()).hexdigest(),
                "size": len(src.encode()),
            }
            for path, src in sorted(self.files.items())
        ]
        self.blobs = {
            hashlib.sha1(src.encode()).hexdigest(): src.encode() for src in self.files.values()
        }

    def _run_job(self, sha, is_branch_head=True, force_rebuild=False):
        from .services.indexing import execute_indexing_job

        job = IndexingJob.objects.create(
            repository=self.repo,
            organization=self.org,
            requested_by=self.user,
            target_commit=sha,
            is_branch_head=is_branch_head,
            status=IndexingJob.STATUS_RUNNING,
        )
        owned = IndexingJob.objects.filter(pk=job.pk)
        with patch("reviews.services.indexing.resolve_branch_commit", return_value=sha), patch(
            "reviews.services.indexing.fetch_repo_tree", return_value=(self.tree, False)
        ) as mock_tree, patch(
            "reviews.services.indexing.fetch_blob_content",
            side_effect=lambda _o, _r, bsha, _t, **_kw: self.blobs[bsha],
        ) as mock_blob:
            execute_indexing_job(job, owned, "tok", force_rebuild=force_rebuild)
        self.repo.refresh_from_db()
        job.refresh_from_db()
        return job, mock_tree, mock_blob

    def test_identical_commit_reuse_force_rebuild_and_parser_mismatch(self):
        from .services.indexing import PARSER_VERSION

        # 1. Initial build
        job1, _, mock_blob1 = self._run_job("sha_v1")
        self.assertEqual(mock_blob1.call_count, 2)
        first_idx = self.repo.active_index
        self.assertIsNotNone(first_idx)
        # Verify bulk parent-child CodeSymbol FK & dependency edge
        calc = CodeSymbol.objects.get(file__index_version=first_idx, name="Calc")
        add = CodeSymbol.objects.get(file__index_version=first_idx, name="add")
        self.assertEqual(add.parent_id, calc.id)
        self.assertEqual(CodeDependency.objects.filter(index_version=first_idx).count(), 1)

        # 2. Identical commit -> reuses complete index with 0 tree/blob calls
        job2, mock_tree2, mock_blob2 = self._run_job("sha_v1")
        self.assertEqual(mock_tree2.call_count, 0)
        self.assertEqual(mock_blob2.call_count, 0)
        self.assertEqual(self.repo.active_index_id, first_idx.id)
        self.assertEqual(job2.files_downloaded, 0)
        self.assertEqual(job2.unchanged_reused_files, 2)

        # 3. Force rebuild -> builds new index version
        job3, mock_tree3, _ = self._run_job("sha_v1", force_rebuild=True)
        self.assertEqual(mock_tree3.call_count, 1)
        self.assertNotEqual(self.repo.active_index_id, first_idx.id)
        second_idx = self.repo.active_index

        # 4. Parser version mismatch -> does not reuse
        RepositoryIndexVersion.objects.filter(pk=second_idx.pk).update(parser_version="legacy")
        self._run_job("sha_v1")
        self.repo.refresh_from_db()
        self.assertNotEqual(self.repo.active_index_id, second_idx.id)
        self.assertEqual(self.repo.active_index.parser_version, PARSER_VERSION)

        # 5. Partial/failed index is never reused for identical-commit shortcut
        RepositoryIndexVersion.objects.filter(pk=self.repo.active_index_id).update(
            status=RepositoryIndexVersion.STATUS_PARTIAL
        )
        prev_partial_id = self.repo.active_index_id
        _, mock_tree5, _ = self._run_job("sha_v1")
        self.assertEqual(mock_tree5.call_count, 1)
        self.assertNotEqual(self.repo.active_index_id, prev_partial_id)

    def test_pr_index_safety_and_historical_review_preservation(self):
        self._run_job("sha_main", is_branch_head=True)
        main_idx = self.repo.active_index
        rev = Review.objects.create(
            organization=self.org,
            created_by=self.user,
            source=Review.SOURCE_PR,
            pr_url="https://github.com/acme/opt/pull/7",
            commit_sha="sha_main",
            index_version=main_idx,
            summary="Pinned review",
        )
        # PR-specific index must not overwrite default-branch active_index
        self._run_job("sha_pr_branch", is_branch_head=False)
        self.assertEqual(self.repo.active_index_id, main_idx.id)
        self.assertEqual(self.repo.indexing_status, main_idx.status)
        rev.refresh_from_db()
        self.assertEqual(rev.index_version_id, main_idx.id)

    def test_gemini_permanent_auth_failure_falls_back_without_retry_loop(self):
        class AuthErr(Exception):
            code = 401

        mock_client = Mock()
        mock_client.__enter__ = Mock(return_value=mock_client)
        mock_client.__exit__ = Mock(return_value=False)
        mock_client.models.generate_content.side_effect = AuthErr("401 UNAUTHENTICATED")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "bad-key"}), patch(
            "reviews.services.gemini.genai.Client", return_value=mock_client
        ):
            res = review_code("@@ -1 +1 @@\n+x = 1/0", "app.py", is_diff=True)
        self.assertEqual(res["status"], "heuristic")
        self.assertFalse(res.get("temporary_failure", False))
        self.assertEqual(mock_client.models.generate_content.call_count, 1)


class Phase6AApiKeyAndUsageTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="p6auser", password="pw")
        self.org = Organization.objects.create(name="P6A Org", slug="p6a-org")
        OrganizationMember.objects.create(organization=self.org, user=self.user, role="owner")
        self.other_org = Organization.objects.create(name="P6A Other", slug="p6a-other")

    def _clean_key_env(self):
        return {
            "GEMINI_API_KEY": "",
            "GEMINI_API_KEY_2": "",
            "GEMINI_API_KEY_3": "",
            "GEMINI_API_KEY_4": "",
            "GEMINI_API_KEY_QUOTA_GROUP": "default",
            "GEMINI_API_KEY_2_QUOTA_GROUP": "",
            "GEMINI_API_KEY_3_QUOTA_GROUP": "",
            "GEMINI_RETRY_BACKOFF_SECONDS": "0",
        }

    def test_credential_loading_deduplication_and_replacement_recovery(self):
        from .models import AIProviderKey
        from .services.api_key_manager import (
            get_sanitized_credentials_status,
            load_configured_credentials,
            mark_credential_failure,
            sync_provider_keys,
        )

        env = {
            **self._clean_key_env(),
            "GEMINI_API_KEY": "secret-alpha",
            "GEMINI_API_KEY_2": "secret-alpha",  # duplicate -> ignored
            "GEMINI_API_KEY_3": "secret-beta",
            "GEMINI_API_KEY_4": "secret-gamma",
        }
        with patch.dict(os.environ, env):
            creds = load_configured_credentials()
            self.assertEqual([c.key_id for c in creds], ["primary", "key_3", "key_4"])
            rows = sync_provider_keys(creds)
            self.assertEqual(len(rows), 3)
            # Mark primary invalid -> verify replacement secret recovers health
            mark_credential_failure(rows["primary"], category="auth_failed")
            rows["primary"].refresh_from_db()
            self.assertEqual(rows["primary"].health_status, AIProviderKey.HEALTH_INVALID)

        with patch.dict(os.environ, {**env, "GEMINI_API_KEY": "secret-alpha-rotated"}):
            creds2 = load_configured_credentials()
            rows2 = sync_provider_keys(creds2)
            self.assertEqual(rows2["primary"].health_status, AIProviderKey.HEALTH_UNKNOWN)
            status_list = get_sanitized_credentials_status()
            serialized = json.dumps(status_list)
            self.assertNotIn("secret-alpha", serialized)
            self.assertNotIn("secret-beta", serialized)

    def test_round_robin_redis_and_fallback_plus_disabled_and_cooldown(self):
        from .models import AIProviderKey
        from .services.api_key_manager import (
            load_configured_credentials,
            mark_credential_failure,
            select_credential,
            sync_provider_keys,
        )

        class FakeRedis:
            def __init__(self):
                self.counter = 0
                self.cooldowns = set()

            def incr(self, _key):
                self.counter += 1
                return self.counter

            def exists(self, key):
                return 1 if key in self.cooldowns else 0

            def setex(self, key, _ttl, _val):
                self.cooldowns.add(key)

        fake_redis = FakeRedis()
        env = {
            **self._clean_key_env(),
            "GEMINI_API_KEY": "k1",
            "GEMINI_API_KEY_2": "k2",
            "GEMINI_API_KEY_3": "k3",
            "GEMINI_API_KEY_2_QUOTA_GROUP": "group_b",
            "GEMINI_API_KEY_3_QUOTA_GROUP": "group_c",
        }
        with patch.dict(os.environ, env), patch(
            "reviews.services.api_key_manager._get_redis_client", return_value=fake_redis
        ):
            picked = [select_credential()[0].key_id for _ in range(4)]
            self.assertEqual(picked, ["primary", "key_2", "key_3", "primary"])

            # Disable key_2 -> skipped
            AIProviderKey.objects.filter(key_id="key_2").update(is_active=False)
            picked2 = [select_credential()[0].key_id for _ in range(3)]
            self.assertNotIn("key_2", picked2)

            # Rate limit key_3 -> quota_group group_c enters cooldown
            row3 = AIProviderKey.objects.get(key_id="key_3")
            mark_credential_failure(row3, category="rate_limited", retry_after_seconds=30)
            self.assertEqual(select_credential()[0].key_id, "primary")

        # Redis failure fallback still respects DB cooldown & health
        with patch.dict(os.environ, env), patch(
            "reviews.services.api_key_manager._get_redis_client", return_value=None
        ):
            c_fallback, _, mode = select_credential()
            self.assertEqual(mode, "local_fallback")
            self.assertEqual(c_fallback.key_id, "primary")

        # All credentials unavailable
        with patch.dict(os.environ, env):
            sync_provider_keys(load_configured_credentials())
            AIProviderKey.objects.update(health_status=AIProviderKey.HEALTH_DISABLED)
            c_none, _, reason = select_credential()
            self.assertIsNone(c_none)
            self.assertEqual(reason, "all_credentials_unavailable")

    def test_centralized_execution_retries_usage_logging_and_aggregates(self):
        from .models import AIProviderKey, AIUsageLog
        from .services.ai_usage import get_ai_usage_summary
        from .services.gemini import chat_about_issue

        class Err401(Exception):
            code = 401

        class Err404(Exception):
            code = 404

        class Err504(Exception):
            code = 504

        class Err429(Exception):
            code = 429

        usage_obj = Mock(
            prompt_token_count=100,
            candidates_token_count=50,
            thoughts_token_count=20,
            cached_content_token_count=None,
            total_token_count=170,
        )
        ok_resp = Mock(
            text=json.dumps({"summary": "All good", "issues": []}),
            usage_metadata=usage_obj,
        )

        # 1. Single key -> 401 on key_1 retries on key_2 and succeeds -> 2 usage attempts, 1 operation
        env2 = {
            **self._clean_key_env(),
            "GEMINI_API_KEY": "bad-k1",
            "GEMINI_API_KEY_2": "good-k2",
            "GEMINI_API_KEY_2_QUOTA_GROUP": "group_2",
        }
        calls = []

        def _client_factory(api_key=None, **_kw):
            c = Mock()
            c.__enter__ = Mock(return_value=c)
            c.__exit__ = Mock(return_value=False)

            def _gen(**_gkw):
                calls.append(api_key)
                if api_key == "bad-k1":
                    raise Err401("401")
                return ok_resp

            c.models.generate_content.side_effect = _gen
            return c

        with patch.dict(os.environ, env2), patch(
            "reviews.services.api_key_manager._get_redis_client", return_value=None
        ), patch("reviews.services.gemini.genai.Client", side_effect=_client_factory):
            res = review_code("x = 1", "python", organization=self.org, user=self.user)
        self.assertEqual(res["status"], "ai")
        self.assertEqual(len(calls), 2)
        self.assertEqual(AIUsageLog.objects.filter(organization=self.org).count(), 2)

        # Verify workspace isolation & admin-only credential breakdown
        org_summary = get_ai_usage_summary(organization=self.org, is_platform_admin=False)
        self.assertEqual(org_summary["total_logical_operations"], 1)
        self.assertEqual(org_summary["total_api_attempts"], 2)
        self.assertEqual(org_summary["successful_attempts"], 1)
        self.assertEqual(org_summary["retry_attempts"], 1)
        self.assertEqual(org_summary["total_tokens"], 170)
        self.assertEqual(org_summary["by_credential"], [])

        other_summary = get_ai_usage_summary(organization=self.other_org, is_platform_admin=False)
        self.assertEqual(other_summary["total_api_attempts"], 0)

        admin_summary = get_ai_usage_summary(organization=self.org, is_platform_admin=True)
        self.assertGreaterEqual(len(admin_summary["by_credential"]), 1)

        # 2. Missing token metadata -> stored as None (not 0)
        no_meta_resp = Mock(text="Chat reply", usage_metadata=None)
        with patch.dict(os.environ, env2), patch(
            "reviews.services.api_key_manager._get_redis_client", return_value=None
        ), patch("reviews.services.gemini.genai.Client") as mock_c:
            mock_c.return_value.__enter__.return_value.models.generate_content.return_value = no_meta_resp
            reply = chat_about_issue({"title": "Bug"}, "Why?", organization=self.org, user=self.user)
        self.assertEqual(reply, "Chat reply")
        latest_chat = AIUsageLog.objects.filter(request_type=AIUsageLog.TYPE_AI_CHAT).first()
        self.assertIsNone(latest_chat.total_tokens)

        # 3. 404 model unavailable & 504 timeout do not rotate/duplicate endlessly
        for err, expected_status in [(Err404("404"), AIUsageLog.STATUS_MODEL_UNAVAILABLE), (Err504("504"), AIUsageLog.STATUS_TIMEOUT)]:
            with patch.dict(os.environ, env2), patch(
                "reviews.services.api_key_manager._get_redis_client", return_value=None
            ), patch("reviews.services.gemini.genai.Client") as mock_c:
                mock_c.return_value.__enter__.return_value.models.generate_content.side_effect = err
                out = review_code("x = 1", "python", organization=self.org)
                self.assertEqual(out["status"], "heuristic")
                self.assertEqual(mock_c.return_value.__enter__.return_value.models.generate_content.call_count, 1)
                self.assertEqual(AIUsageLog.objects.first().status, expected_status)

        # 4. 429 rate limit cools down entire quota_group without bypassing limits
        AIProviderKey.objects.update(health_status=AIProviderKey.HEALTH_AVAILABLE, cooldown_until=None)
        shared_env = {**self._clean_key_env(), "GEMINI_API_KEY": "s1", "GEMINI_API_KEY_2": "s2"}
        with patch.dict(os.environ, shared_env), patch(
            "reviews.services.api_key_manager._get_redis_client", return_value=None
        ), patch("reviews.services.gemini.genai.Client") as mock_c:
            mock_c.return_value.__enter__.return_value.models.generate_content.side_effect = Err429("429")
            out429 = review_code("x = 1", "python", organization=self.org)
            self.assertEqual(out429["status"], "heuristic")
            self.assertTrue(out429.get("temporary_failure"))
            self.assertEqual(mock_c.return_value.__enter__.return_value.models.generate_content.call_count, 1)

    @patch("reviews.views._safe_github_request")
    def test_oauth_reconnect_and_no_global_github_fallback(self, mock_gh):
        from .tasks import InstallationUnavailable, authorized_identity

        key = ApiToken.generate_token(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {key}")

        # Missing OAuth token -> 403 reconnect prompt even if global env vars are set
        with patch.dict(
            os.environ,
            {
                "GITHUB_TOKEN": "global-fallback-should-not-be-used",
                "GITHUB_REPO": "acme/unhooked",
                "GITHUB_WEBHOOK_ORG_ID": str(self.org.pk),
            },
        ):
            missing = self.client.get("/api/repos/")
            self.assertEqual(missing.status_code, 403)

            # Expired OAuth token (GitHub 401) -> clear reconnect_github=True 401
            UserProfile.objects.create(user=self.user, github_token=seal("expired-user-token"))
            mock_gh.return_value = Mock(status_code=401)
            expired = self.client.get("/api/repos/")
            self.assertEqual(expired.status_code, 401)
            self.assertTrue(expired.data.get("reconnect_github"))

            # Background delivery without an OAuth-installed RepositoryHook fails closed
            job = WebhookDelivery(
                delivery_id="no-global-fallback",
                payload_digest="x" * 64,
                organization=self.org,
                repository="acme/unhooked",
                pull_number=1,
            )
            with self.assertRaises(InstallationUnavailable):
                authorized_identity(job)


class Phase6BAIUsageDashboardTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="p6buser", password="pw", is_staff=False)
        self.admin = User.objects.create_user(username="p6badmin", password="pw", is_staff=True)
        self.org = Organization.objects.create(name="P6B Org", slug="p6b-org")
        self.other_org = Organization.objects.create(name="P6B Other", slug="p6b-other")
        OrganizationMember.objects.create(organization=self.org, user=self.user, role="owner")
        OrganizationMember.objects.create(organization=self.org, user=self.admin, role="owner")
        OrganizationMember.objects.create(organization=self.other_org, user=self.user, role="owner")

    def test_unauthenticated_and_empty_and_invalid_dates(self):
        self.assertEqual(self.client.get("/api/ai/usage/").status_code, 401)
        self.assertEqual(self.client.get("/api/ai/usage/activity/").status_code, 401)
        self.assertEqual(self.client.get("/api/ai/usage/credentials/").status_code, 401)

        self.client.force_authenticate(user=self.user)
        empty = self.client.get("/api/ai/usage/?period=7d")
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.data["total_logical_operations"], 0)
        self.assertEqual(empty.data["total_api_attempts"], 0)
        self.assertIsNone(empty.data["success_rate"])
        self.assertFalse(empty.data["cost_estimate"]["available"])

        self.assertEqual(self.client.get("/api/ai/usage/?period=invalid").status_code, 400)
        self.assertEqual(self.client.get("/api/ai/usage/?period=custom&start=2026-01-01&end=2026-06-01").status_code, 400)
        self.assertEqual(self.client.get("/api/ai/usage/?period=custom&start=bad&end=2026-01-02").status_code, 400)

    @patch("reviews.services.gemini.genai.Client")
    def test_multifile_operation_id_and_usage_isolation_and_admin_credentials(self, mock_client):
        from .models import AIProviderKey, AIUsageLog
        from .services.review import review_patches

        usage_obj = Mock(
            prompt_token_count=40,
            candidates_token_count=20,
            thoughts_token_count=10,
            cached_content_token_count=5,
            total_token_count=70,
        )
        mock_client.return_value.__enter__.return_value.models.generate_content.return_value = Mock(
            text=json.dumps({"summary": "OK", "issues": []}),
            usage_metadata=usage_obj,
        )
        files = [
            {"filename": "a.py", "patch": "@@ -1,1 +1,2 @@\n x=1\n+y=2"},
            {"filename": "b.py", "patch": "@@ -1,1 +1,2 @@\n a=1\n+b=2"},
        ]
        with patch.dict(os.environ, {"GEMINI_API_KEY": "p6b-secret-xyz"}), patch(
            "reviews.services.api_key_manager._get_redis_client", return_value=None
        ), patch("reviews.services.review.fetch_pr_metadata", return_value={"head_sha": "", "base_repo": "", "is_fork": False}):
            rev = review_patches(self.org, self.user, "https://github.com/acme/repo/pull/1", files)

        # 1 logical PR review, 2 actual API attempts linked to the review
        self.assertEqual(AIUsageLog.objects.filter(organization=self.org).count(), 2)
        self.assertEqual(AIUsageLog.objects.filter(review=rev).count(), 2)

        # Add retry, missing-token chat, benchmark, and other-org log
        import uuid

        key_row = AIProviderKey.objects.first()
        AIUsageLog.objects.create(
            operation_id=uuid.uuid4(),
            provider_key=key_row,
            organization=self.org,
            user=self.user,
            request_type=AIUsageLog.TYPE_AI_CHAT,
            model_name="gemini-3.5-flash",
            attempt_number=2,
            status=AIUsageLog.STATUS_RATE_LIMITED,
            error_code="http_429",
            latency_ms=120.0,
        )
        AIUsageLog.objects.create(
            operation_id=uuid.uuid4(),
            organization=self.org,
            request_type=AIUsageLog.TYPE_BENCHMARK,
            model_name="gemini-3.5-flash",
            total_tokens=99,
            status=AIUsageLog.STATUS_SUCCESS,
        )
        AIUsageLog.objects.create(
            operation_id=uuid.uuid4(),
            organization=self.other_org,
            request_type=AIUsageLog.TYPE_STANDALONE_REVIEW,
            model_name="gemini-3.5-flash",
            total_tokens=500,
            status=AIUsageLog.STATUS_SUCCESS,
        )

        # Ordinary workspace owner: sees org reviews+chat (excludes benchmark & other_org), blocked from /credentials/
        self.client.force_authenticate(user=self.user)
        headers = {"HTTP_X_ORGANIZATION_ID": str(self.org.pk)}
        res = self.client.get("/api/ai/usage/?period=today", **headers)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["total_logical_operations"], 2)
        self.assertEqual(res.data["total_api_attempts"], 3)
        self.assertEqual(res.data["retry_attempts"], 1)
        self.assertEqual(res.data["attempts_missing_token_metadata"], 1)
        self.assertEqual(res.data["total_tokens"], 140)
        self.assertFalse(res.data["is_platform_admin"])

        act = self.client.get("/api/ai/usage/activity/?limit=2&offset=0&request_type=diff_only_review", **headers)
        self.assertEqual(act.status_code, 200)
        self.assertEqual(act.data["total"], 2)
        self.assertEqual(len(act.data["items"]), 2)
        self.assertEqual(act.data["items"][0]["review_id"], rev.id)

        self.assertEqual(self.client.get("/api/ai/usage/credentials/", **headers).status_code, 403)

        # Platform admin: can access /credentials/, and secrets/fingerprints are excluded
        self.client.force_authenticate(user=self.admin)
        creds = self.client.get("/api/ai/usage/credentials/?period=today")
        self.assertEqual(creds.status_code, 200)
        self.assertGreaterEqual(len(creds.data["credentials"]), 1)
        raw = json.dumps(creds.data)
        self.assertNotIn("p6b-secret-xyz", raw)
        self.assertNotIn("key_fingerprint", raw)






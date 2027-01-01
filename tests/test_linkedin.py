"""Tests for LinkedIn API client (mocked HTTP)."""

import json

import pytest
import responses

from src.linkedin.client import LinkedInAuthError, LinkedInClient


class TestLinkedInClient:
    def _make_client(self) -> LinkedInClient:
        return LinkedInClient(
            client_id="test-id",
            client_secret="test-secret",
            refresh_token="test-refresh-token",
        )

    @responses.activate
    def test_refresh_access_token(self):
        responses.add(
            responses.POST,
            "https://www.linkedin.com/oauth/v2/accessToken",
            json={"access_token": "new-access-token", "expires_in": 5184000},
            status=200,
        )
        client = self._make_client()
        token = client.refresh_access_token()
        assert token == "new-access-token"
        assert client.access_token == "new-access-token"

    @responses.activate
    def test_refresh_with_new_refresh_token(self):
        responses.add(
            responses.POST,
            "https://www.linkedin.com/oauth/v2/accessToken",
            json={"access_token": "at", "refresh_token": "new-rt", "expires_in": 5184000},
            status=200,
        )
        client = self._make_client()
        client.refresh_access_token()
        assert client.refresh_token == "new-rt"

    @responses.activate
    def test_refresh_failure_raises(self):
        responses.add(
            responses.POST,
            "https://www.linkedin.com/oauth/v2/accessToken",
            json={"error": "invalid_grant"},
            status=400,
        )
        client = self._make_client()
        try:
            client.refresh_access_token()
            assert False, "Should have raised"
        except LinkedInAuthError:
            pass

    @responses.activate
    def test_get_person_urn(self):
        responses.add(
            responses.GET,
            "https://api.linkedin.com/v2/userinfo",
            json={"sub": "abc123"},
            status=200,
        )
        client = self._make_client()
        client.access_token = "valid-token"
        urn = client.get_person_urn()
        assert urn == "urn:li:person:abc123"

    @responses.activate
    def test_create_post_dry_run(self):
        responses.add(
            responses.GET,
            "https://api.linkedin.com/v2/userinfo",
            json={"sub": "abc123"},
            status=200,
        )
        client = self._make_client()
        client.access_token = "valid-token"
        result = client.create_post("Test post", dry_run=True)
        assert result is None

    @responses.activate
    def test_create_post_success(self):
        responses.add(
            responses.GET,
            "https://api.linkedin.com/v2/userinfo",
            json={"sub": "abc123"},
            status=200,
        )
        responses.add(
            responses.POST,
            "https://api.linkedin.com/v2/ugcPosts",
            status=201,
            headers={"x-restli-id": "urn:li:share:123456"},
        )
        client = self._make_client()
        client.access_token = "valid-token"
        urn = client.create_post("Test post content")
        assert urn == "urn:li:share:123456"

    @responses.activate
    def test_retry_on_401_then_success(self):
        responses.add(
            responses.GET,
            "https://api.linkedin.com/v2/userinfo",
            json={"sub": "abc123"},
            status=200,
        )
        # First post attempt returns 401
        responses.add(
            responses.POST,
            "https://api.linkedin.com/v2/ugcPosts",
            status=401,
        )
        # Token refresh succeeds
        responses.add(
            responses.POST,
            "https://www.linkedin.com/oauth/v2/accessToken",
            json={"access_token": "fresh-token", "expires_in": 5184000},
            status=200,
        )
        # Second post attempt succeeds
        responses.add(
            responses.POST,
            "https://api.linkedin.com/v2/ugcPosts",
            status=201,
            headers={"x-restli-id": "urn:li:share:789"},
        )
        client = self._make_client()
        client.access_token = "expired-token"
        urn = client.create_post("Test post")
        assert urn == "urn:li:share:789"

    def test_no_refresh_token_raises(self):
        client = LinkedInClient(client_id="id", client_secret="secret", refresh_token="")
        try:
            client.refresh_access_token()
            assert False, "Should have raised"
        except LinkedInAuthError:
            pass

    @responses.activate
    def test_create_post_with_article(self):
        responses.add(
            responses.GET,
            "https://api.linkedin.com/v2/userinfo",
            json={"sub": "abc123"},
            status=200,
        )
        responses.add(
            responses.POST,
            "https://api.linkedin.com/v2/ugcPosts",
            status=201,
            headers={"x-restli-id": "urn:li:share:article1"},
        )
        client = self._make_client()
        client.access_token = "valid-token"
        urn = client.create_post(
            "Check out this update",
            article_url="https://example.com/article",
            article_title="Example Article",
        )
        assert urn == "urn:li:share:article1"

    @pytest.mark.parametrize("upload_url", [
        "https://api.linkedin.com/mediaUpload/test",
        "https://www.linkedin.com/dms-uploads/test",
    ])
    @responses.activate
    def test_image_upload_uses_image_media_and_keeps_clickable_source(self, upload_url):
        client = LinkedInClient(access_token="test-token")
        client.person_urn = "urn:li:person:abc"
        responses.add(
            responses.POST, "https://api.linkedin.com/v2/assets?action=registerUpload",
            json={"value": {
                "asset": "urn:li:digitalmediaAsset:image1",
                "uploadMechanism": {"com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest": {
                    "uploadUrl": upload_url,
                }},
            }},
        )
        responses.add(responses.PUT, upload_url, status=201)
        asset = client.upload_image(b"png")
        responses.add(
            responses.POST, "https://api.linkedin.com/v2/ugcPosts", status=201,
            headers={"x-restli-id": "urn:li:share:1"},
        )
        client.create_post("Review this plan", article_url="https://example.com", image_asset=asset)
        payload = json.loads(responses.calls[-1].request.body)
        share = payload["specificContent"]["com.linkedin.ugc.ShareContent"]
        assert share["shareMediaCategory"] == "IMAGE"
        assert "originalUrl" not in share["media"][0]
        assert share["shareCommentary"]["text"] == "Review this plan\n\nSource: https://example.com"
        assert share["media"][0]["media"] == asset

    @responses.activate
    def test_image_post_does_not_duplicate_an_existing_source(self):
        client = LinkedInClient(access_token="test-token")
        client.person_urn = "urn:li:person:abc"
        responses.add(
            responses.POST, "https://api.linkedin.com/v2/ugcPosts", status=201,
            headers={"x-restli-id": "urn:li:share:1"},
        )
        text = "Technical notes\n\nSource: https://example.com/article"
        client.create_post(text, article_url="https://example.com/article", image_asset="urn:li:digitalmediaAsset:1")
        share = json.loads(responses.calls[-1].request.body)["specificContent"]["com.linkedin.ugc.ShareContent"]
        assert share["shareCommentary"]["text"] == text

    @responses.activate
    def test_image_post_source_overflow_fails_before_posting(self):
        client = LinkedInClient(access_token="test-token")
        client.person_urn = "urn:li:person:abc"
        with pytest.raises(ValueError, match="including its source"):
            client.create_post("x" * 3000, article_url="https://example.com", image_asset="urn:li:digitalmediaAsset:1")
        assert len(responses.calls) == 0

    @pytest.mark.parametrize("upload_url", [
        "https://example.com/collect",
        "https://www.linkedin.com.evil.test/dms-uploads/test",
        "https://user@www.linkedin.com/dms-uploads/test",
        "http://www.linkedin.com/dms-uploads/test",
        "https://www.linkedin.com:8443/dms-uploads/test",
        "https://www.linkedin.com/oauth/collect",
    ])
    @responses.activate
    def test_untrusted_upload_url_is_rejected_before_sending_token(self, upload_url):
        from src.linkedin.client import LinkedInAPIError

        client = LinkedInClient(access_token="test-token")
        client.person_urn = "urn:li:person:abc"
        responses.add(
            responses.POST, "https://api.linkedin.com/v2/assets?action=registerUpload",
            json={"value": {
                "asset": "urn:li:digitalmediaAsset:image1",
                "uploadMechanism": {"com.linkedin.digitalmedia.uploading.MediaUploadHttpRequest": {
                    "uploadUrl": upload_url,
                }},
            }},
        )
        with pytest.raises(LinkedInAPIError, match="upload host"):
            client.upload_image(b"png")
        assert len(responses.calls) == 1

    @responses.activate
    def test_ambiguous_server_failure_is_not_retried(self):
        from src.linkedin.client import LinkedInAPIError

        client = LinkedInClient(access_token="test-token")
        client.person_urn = "urn:li:person:abc"
        responses.add(responses.POST, "https://api.linkedin.com/v2/ugcPosts", status=503)
        with pytest.raises(LinkedInAPIError, match="outcome is unknown"):
            client.create_post("Reviewed post", retry_ambiguous=False)
        assert len(responses.calls) == 1

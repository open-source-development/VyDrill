"""Tests for URL policy enforcement (architecture §16.2)."""

from __future__ import annotations

import pytest

from vydrill_engine.application.url_policy import UrlPolicyService
from vydrill_engine.domain.errors import InvalidUrlError


@pytest.fixture()
def policy() -> UrlPolicyService:
    # DNS resolution is disabled so these tests never touch the network.
    return UrlPolicyService(resolve_dns=False)


@pytest.mark.parametrize(
    "url,fragment",
    [
        ("http://youtube.com/watch?v=x", "not allowed"),
        ("file:///etc/passwd", "not allowed"),
        ("ftp://example.com/file", "not allowed"),
        ("gopher://example.com", "not allowed"),
        ("javascript:alert(1)", "not allowed"),
        ("data:text/html,<h1>x", "not allowed"),
        ("", "No URL"),
        ("not-a-url", "missing a scheme"),
        ("https://", "missing a hostname"),
    ],
)
def test_rejected_urls(policy: UrlPolicyService, url: str, fragment: str) -> None:
    result = policy.validate(url)
    assert not result.valid
    assert fragment.lower() in (result.reason or "").lower()


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/video",
        "https://localhost/video",
        "https://10.0.0.5/video",
        "https://192.168.1.1/video",
        "https://172.16.0.1/video",
        "https://169.254.1.1/video",
        "https://[::1]/video",
    ],
)
def test_private_addresses_are_blocked(policy: UrlPolicyService, url: str) -> None:
    result = policy.validate(url)
    assert not result.valid


def test_cloud_metadata_is_blocked(policy: UrlPolicyService) -> None:
    result = policy.validate("https://169.254.169.254/latest/meta-data/")
    assert not result.valid


def test_public_https_is_allowed(policy: UrlPolicyService) -> None:
    result = policy.validate("https://www.youtube.com/watch?v=abc")
    assert result.valid
    assert result.host == "www.youtube.com"


def test_validate_or_raise_raises(policy: UrlPolicyService) -> None:
    with pytest.raises(InvalidUrlError):
        policy.validate_or_raise("file:///etc/passwd")


def test_host_allowlist() -> None:
    policy = UrlPolicyService(host_allowlist=["youtube.com"], resolve_dns=False)
    assert policy.validate("https://www.youtube.com/watch?v=x").valid
    assert not policy.validate("https://vimeo.com/12345").valid


def test_overlong_url_is_rejected(policy: UrlPolicyService) -> None:
    result = policy.validate("https://example.com/" + "a" * 3000)
    assert not result.valid
    assert "too long" in (result.reason or "").lower()

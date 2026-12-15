from types import SimpleNamespace
from unittest.mock import patch

import pytest
from storages.backends.s3 import S3Storage

from apibase.preconditions import parse_if_match, version_matches
from apibase.storage_urls import signed_file_url


def test_strong_etags_compare_verbatim() -> None:
    expected = parse_if_match(' , W/"12", "a,b", "012", "13", ')
    assert expected.tags == {"a,b", "012", "13"}
    assert not version_matches(expected, 12)
    assert version_matches(expected, 13)
    assert version_matches(parse_if_match("*"), 12)
    assert not version_matches(parse_if_match(", "), 12)
    with pytest.raises(ValueError):
        parse_if_match('"12" extra')


def test_unsigned_and_expired_storage_never_issue_a_url() -> None:
    storage = S3Storage()
    file = SimpleNamespace(storage=storage, name="secret.pdf")
    with patch.object(storage, "url", return_value="signed") as url:
        storage.querystring_auth = False
        assert signed_file_url(file, content_type="application/pdf") is None
        storage.querystring_auth = True
        storage.querystring_expire = 0
        assert signed_file_url(file, content_type="application/pdf") is None
        storage.querystring_expire = 900
        storage.custom_domain = "example.org"
        storage.cloudfront_signer = None
        assert signed_file_url(file, content_type="application/pdf") is None
        url.assert_not_called()
        storage.custom_domain = None
        assert signed_file_url(file, content_type="application/pdf", inline=True) == "signed"
        assert url.call_args.kwargs == {
            "expire": 300,
            "parameters": {
                "ResponseCacheControl": "private, no-store",
                "ResponseContentType": "application/pdf",
                "ResponseContentDisposition": "inline",
            },
        }

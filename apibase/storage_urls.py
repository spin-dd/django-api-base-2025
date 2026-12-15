"""認可済みの帳票・添付から呼ぶ保存先の署名付き URL 発行."""

from typing import Any

from django.utils.http import content_disposition_header

from botocore import UNSIGNED
from storages.backends.s3 import S3Storage


def signed_file_url(
    file: Any, *, content_type: str | None = None, filename: str | None = None, inline: bool = False
) -> str | None:
    """署名を使う S3 の保存物に、有効期限300秒以内の URL を返す."""
    if not file or not file.name or not isinstance(file.storage, S3Storage):
        return None
    storage = file.storage
    if not storage.querystring_auth or storage.querystring_expire < 1:
        return None
    if storage.custom_domain and not storage.cloudfront_signer:
        return None
    if not storage.custom_domain and storage.client_config.signature_version is UNSIGNED:
        return None
    parameters = {
        "ResponseCacheControl": "private, no-store",
    }
    if content_type:
        parameters["ResponseContentType"] = content_type
    if filename is not None:
        parameters["ResponseContentDisposition"] = content_disposition_header(True, filename)
    elif inline:
        parameters["ResponseContentDisposition"] = "inline"
    return storage.url(file.name, expire=min(storage.querystring_expire, 300), parameters=parameters)

"""Store photo bytes independently of the database used for claim records."""

import mimetypes
import re
from pathlib import Path

from . import aws
from .config import evidence_bucket, evidence_prefix, local_data_dir

_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/heic": ".heic",
}


def save_customer_photo(session_id: str, index: int | str, data: bytes, mime_type: str) -> str:
    """Return a bucket URI or local absolute path for the stored image."""
    if not re.fullmatch(r"[\w-]+", session_id) or not re.fullmatch(r"[\w-]+", str(index)):
        raise ValueError("Invalid evidence session or image ID")
    ext = _EXTENSIONS.get(mime_type) or mimetypes.guess_extension(mime_type)
    if not mime_type.startswith("image/") or not ext:
        raise ValueError("Evidence must have a supported image MIME type")
    relative = f"photos/{session_id}/{index}{ext}"
    bucket = evidence_bucket()
    if aws.aws_mode():
        aws.validate_storage()
        if mime_type not in _EXTENSIONS:
            raise ValueError("Unsupported evidence image")
        key = "/".join(part for part in (evidence_prefix(), relative) if part)
        # Honor the bucket encryption policy, including a customer-managed key.
        aws.client("s3").put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=mime_type,
        )
        return f"s3://{bucket}/{key}"
    if bucket:
        from google.cloud import storage

        name = "/".join(part for part in (evidence_prefix(), relative) if part)
        storage.Client().bucket(bucket).blob(name).upload_from_string(data, content_type=mime_type)
        return f"gs://{bucket}/{name}"
    path = local_data_dir() / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def load_photo(ref: str) -> bytes:
    """Read stored evidence from the configured bucket or local photo directory."""
    if aws.aws_mode():
        key = s3_photo_key(ref)
        client = aws.client("s3")
        try:
            body = client.get_object(Bucket=evidence_bucket(), Key=key)["Body"]
        except client.exceptions.NoSuchKey:
            raise FileNotFoundError("Missing photo") from None
        try:
            return body.read()
        finally:
            body.close()
    if ref.startswith("gs://"):
        from google.cloud import storage

        bucket, separator, name = ref[5:].partition("/")
        prefix = "/".join(part for part in (evidence_prefix(), "photos/") if part)
        if not separator or bucket != evidence_bucket() or not name.startswith(prefix):
            raise ValueError("Photo reference is outside the configured evidence bucket/prefix")
        return storage.Client().bucket(bucket).blob(name).download_as_bytes()
    path = Path(ref).resolve()
    if not path.is_relative_to((local_data_dir() / "photos").resolve()):
        raise ValueError("Photo reference is outside the local evidence directory")
    return path.read_bytes()


def s3_photo_key(ref: str, session_id: str | None = None, mime_type: str | None = None) -> str:
    """Reject other buckets, sessions, paths and unsupported file types."""
    aws.validate_storage()
    prefix = "/".join(part for part in (evidence_prefix(), "photos") if part)
    root = f"s3://{evidence_bucket()}/{prefix}/"
    match = re.fullmatch(r"([\w-]+)/[\w-]+(\.[a-z]+)", ref.removeprefix(root))
    if (
        not ref.startswith(root)
        or not match
        or (session_id is not None and match[1] != session_id)
        or match[2] not in _EXTENSIONS.values()
        or (mime_type is not None and _EXTENSIONS.get(mime_type) != match[2])
    ):
        raise ValueError("Invalid S3 photo reference")
    return ref.split("/", 3)[3]

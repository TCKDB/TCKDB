"""An in-memory S3 client: the part of boto3's surface the storage code uses, and a log of every mutating call."""

from __future__ import annotations

import io

from botocore.exceptions import ClientError


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._buf = io.BytesIO(data)
        self.largest_read = 0

    def read(self, amt=None) -> bytes:
        data = self._buf.read() if amt is None else self._buf.read(amt)
        self.largest_read = max(self.largest_read, len(data))
        return data

    def iter_chunks(self, chunk_size):
        while True:
            chunk = self.read(chunk_size)
            if not chunk:
                return
            yield chunk


def _client_error(code: str, op: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, op)


class FakeS3:
    """In-memory buckets. ``writes`` records every mutating call.

    Like a real transfer manager, ``upload_fileobj`` reads the whole stream
    before anything becomes an object, so an exception raised by the reader
    leaves the destination untouched.
    """

    def __init__(self, buckets: dict[str, dict[str, bytes]] | None = None, *, page_size: int = 2):
        self.buckets = {name: dict(objs) for name, objs in (buckets or {}).items()}
        self.page_size = page_size
        self.writes: list[tuple[str, str]] = []
        self.bodies: list[_FakeBody] = []
        #: Applied to bytes on upload, to model a store that damages them.
        self.on_upload = lambda data: data
        #: Keys that list, but answer 404 to a GET.
        self.unreadable: set[str] = set()
        #: Called with ``(operation, key)`` before each mutating call; may raise to model a crash.
        self.before_write = lambda operation, key: None

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return self

    def paginate(self, Bucket):
        if Bucket not in self.buckets:
            raise _client_error("NoSuchBucket", "ListObjectsV2")
        keys = sorted(self.buckets[Bucket])
        if not keys:
            yield {}
        for i in range(0, len(keys), self.page_size):
            yield {
                "Contents": [
                    {"Key": k, "Size": len(self.buckets[Bucket][k])}
                    for k in keys[i:i + self.page_size]
                ]
            }

    def head_bucket(self, Bucket):
        if Bucket not in self.buckets:
            raise _client_error("404", "HeadBucket")

    def create_bucket(self, Bucket):
        self.writes.append(("create_bucket", Bucket))
        self.buckets[Bucket] = {}

    def head_object(self, Bucket, Key):
        if Bucket not in self.buckets or Key not in self.buckets[Bucket]:
            raise _client_error("404", "HeadObject")
        return {"ContentLength": len(self.buckets[Bucket][Key])}

    def put_object(self, Bucket, Key, Body, **_extra):
        self.before_write("put_object", Key)
        self.writes.append(("put_object", Key))
        self.buckets[Bucket][Key] = Body

    def copy_object(self, Bucket, Key, CopySource):
        source = self.buckets[CopySource["Bucket"]].get(CopySource["Key"])
        if source is None:
            raise _client_error("NoSuchKey", "CopyObject")
        self.before_write("copy_object", Key)
        self.writes.append(("copy_object", Key))
        self.buckets[Bucket][Key] = source

    def delete_object(self, Bucket, Key):
        self.before_write("delete_object", Key)
        self.writes.append(("delete_object", Key))
        self.buckets[Bucket].pop(Key, None)

    def get_object(self, Bucket, Key):
        if Key in self.unreadable:
            raise _client_error("NoSuchKey", "GetObject")
        try:
            data = self.buckets[Bucket][Key]
        except KeyError:
            raise _client_error("NoSuchKey", "GetObject") from None
        body = _FakeBody(data)
        self.bodies.append(body)
        return {
            "Body": body,
            "ContentLength": len(data),
            "ContentType": "application/octet-stream",
            "Metadata": {},
        }

    def upload_fileobj(self, fileobj, Bucket, Key, ExtraArgs=None, Config=None):
        self.before_write("upload_fileobj", Key)
        self.writes.append(("upload_fileobj", Key))
        chunks = []
        while True:
            chunk = fileobj.read(Config.multipart_chunksize)
            if not chunk:
                break
            chunks.append(chunk)
        self.buckets[Bucket][Key] = self.on_upload(b"".join(chunks))

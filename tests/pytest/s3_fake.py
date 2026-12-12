"""内存版 S3 客户端桩：只实现 state_sync 用到的三个方法，分页大小为 2 以覆盖翻页。"""

import hashlib
import io

from botocore.exceptions import ClientError


class FakeS3:
    PAGE = 2

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.get_calls = []
        self.put_calls = []

    @staticmethod
    def etag(body: bytes) -> str:
        return hashlib.md5(body).hexdigest()

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None):
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start : start + self.PAGE]
        truncated = start + self.PAGE < len(keys)
        response = {"IsTruncated": truncated}
        if page:
            response["Contents"] = [
                {"Key": k, "ETag": f'"{self.etag(self.objects[k])}"'} for k in page
            ]
        if truncated:
            response["NextContinuationToken"] = str(start + self.PAGE)
        return response

    def get_object(self, Bucket, Key):
        self.get_calls.append(Key)
        if Key not in self.objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "GetObject"
            )
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body):
        self.put_calls.append(Key)
        self.objects[Key] = Body

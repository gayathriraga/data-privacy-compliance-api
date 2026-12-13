import boto3
from botocore.config import Config
from flask import current_app


class ObjectStore:
    def __init__(self, config):
        self.bucket = config["S3_BUCKET"]
        self.client = boto3.client(
            "s3",
            endpoint_url=config["S3_ENDPOINT"],
            aws_access_key_id=config["S3_ACCESS_KEY"],
            aws_secret_access_key=config["S3_SECRET_KEY"],
            region_name=config["S3_REGION"],
            config=Config(
                connect_timeout=5,
                read_timeout=15,
                retries={"max_attempts": 2},
                s3={"addressing_style": "path"},
            ),
        )

    def put(self, key, content):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=content, ContentType="text/csv")

    def get(self, key):
        body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def delete_prefix(self, prefix):
        for page in self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        ):
            objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if objects:
                result = self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": objects})
                if result.get("Errors"):
                    raise OSError("Object deletion incomplete")


def store():
    return current_app.extensions["objects"]

import os

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("PAPERS_BUCKET", "test-bucket")
os.environ.setdefault("EXTRACT_QUEUE_URL", "https://sqs.us-east-1.amazonaws.com/123/extract")

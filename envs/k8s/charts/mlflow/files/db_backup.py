"""
Keep a copy of mlflow's SQLite registry in S3

Modes:
    restore: in a init container download the last copy if there is none
    backup:  in a sidecar every few seconds take a copy with SQLite's backup API and upload
             it if it changed.   
"""

import hashlib
import os
import signal
import sqlite3
import sys
import time

import boto3
from botocore.exceptions import ClientError

DB = os.environ.get("DB_PATH", "/mlflow/mlflow.db")
BUCKET = os.environ["BUCKET"]
KEY = os.environ.get("DB_KEY", "backend/mlflow.db")
INTERVAL = int(os.environ.get("BACKUP_INTERVAL_SECONDS", "30"))

s3 = boto3.client("s3")

def restore():
    tmp = DB + ".download"

    try:
        s3.download_file(BUCKET, KEY, tmp)
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey"):
            print(f"no copy at s3://{BUCKET}/{KEY} yet, MLFlow starts empty", flush=True)
            return
        raise # this is AccessDenied so the pod should stop

    os.replace(tmp, DB)
    print(f"restored {DB} from s3://{BUCKET}/{KEY}", flush=True)

def snapshot():
    """Copy the real DB to a side file. Returns the path and its sha256"""
    
    copy = DB + ".backup"
    src = sqlite3.connect(DB)
    dst = sqlite3.connect(copy)

    try:
        src.backup(dst)
        digest = hashlib.sha256("\n".join(dst.iterdump()).encode()).hexdigest()
    finally:
        dst.close()
        src.close()

    return copy, digest

def upload_if_changed(last):
    if not os.path.exists(DB):
        return last

    try:
        copy, digest = snapshot()
        if digest != last:
            s3.upload_file(copy, BUCKET, KEY)
            print(f"uploaded {digest[:12]} to s3://{BUCKET}/{KEY}", flush=True)

        return digest
    except Exception as e:
        print(f"backup skipped: {type(e).__name__}: {e}", flush=True)
        return last


def backup():
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(True))
    last = None

    while True:
        last = upload_if_changed(last)
        if stop:
            print("last copy done, exiting", flush=True)
            return

        deadline = time.monotonic() + INTERVAL
        while not stop and time.monotonic() < deadline:
            time.sleep(1)

if __name__ == "__main__":
    {"restore": restore, "backup": backup}[sys.argv[1]]()
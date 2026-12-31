"""Garage のバケットごとの使用量を Prometheus の形式で出す小さなエクスポーター。

Garage の /metrics にはバケット別の値が無いので、管理 API（v2）の ListBuckets と
GetBucketInfo を読んで出す。スクレイプのたびに読みに行く（バケット数は数個なので軽い）。
標準ライブラリだけで動く（公式の python slim イメージをそのまま使う）。

環境変数:
  GARAGE_ADMIN_URL    管理 API の URL（例 http://garage-admin.garage.svc:3903）
  GARAGE_TOKEN_FILE   管理トークンのファイル（Secret をマウントしたもの）
  LISTEN_PORT         待ち受けポート（既定 9878）
"""

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ADMIN_URL = os.environ.get("GARAGE_ADMIN_URL", "http://garage-admin.garage.svc:3903").rstrip("/")
TOKEN_FILE = os.environ.get("GARAGE_TOKEN_FILE", "/var/run/secrets/garage-admin/token")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "9878"))
TIMEOUT = float(os.environ.get("GARAGE_TIMEOUT_SECONDS", "10"))

# (メトリクス名, GetBucketInfo のキー, 説明)
GAUGES = [
    ("garage_bucket_bytes", "bytes", "Total bytes used by objects in the bucket."),
    ("garage_bucket_objects", "objects", "Number of objects in the bucket."),
    ("garage_bucket_unfinished_uploads", "unfinishedUploads", "Number of unfinished uploads in the bucket."),
    ("garage_bucket_unfinished_multipart_uploads", "unfinishedMultipartUploads",
     "Number of unfinished multipart uploads in the bucket."),
    ("garage_bucket_unfinished_multipart_upload_bytes", "unfinishedMultipartUploadBytes",
     "Bytes used by unfinished multipart uploads in the bucket."),
]
QUOTAS = [
    ("garage_bucket_quota_max_bytes", "maxSize", "Bucket quota on size in bytes (only when set)."),
    ("garage_bucket_quota_max_objects", "maxObjects", "Bucket quota on number of objects (only when set)."),
]


def read_token():
    # 毎回読む（Secret を作り直したときに再起動しなくても反映される）
    with open(TOKEN_FILE, encoding="utf-8") as f:
        return f.read().strip()


def admin_get(path, token, params=None):
    url = f"{ADMIN_URL}/v2/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
        return json.load(res)


def bucket_name(info):
    # グローバルエイリアスがあればそれ、無ければローカルエイリアス、どちらも無ければ ID
    if info.get("globalAliases"):
        return info["globalAliases"][0]
    for key in info.get("keys", []):
        if key.get("bucketLocalAliases"):
            return key["bucketLocalAliases"][0]
    return info["id"]


def escape(value):
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def collect():
    lines = []
    started = time.monotonic()
    ok = 1
    buckets = []
    try:
        token = read_token()
        for item in admin_get("ListBuckets", token):
            buckets.append(admin_get("GetBucketInfo", token, {"id": item["id"]}))
    except Exception as e:  # noqa: BLE001 - 失敗は success=0 で出し、ログに残す
        print(f"collect failed: {e!r}", file=sys.stderr, flush=True)
        ok = 0
        buckets = []

    for name, key, help_text in GAUGES:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        for b in buckets:
            labels = f'bucket="{escape(bucket_name(b))}",bucket_id="{b["id"][:16]}"'
            lines.append(f"{name}{{{labels}}} {b.get(key, 0)}")
    for name, key, help_text in QUOTAS:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        for b in buckets:
            value = (b.get("quotas") or {}).get(key)
            if value is not None:
                labels = f'bucket="{escape(bucket_name(b))}",bucket_id="{b["id"][:16]}"'
                lines.append(f"{name}{{{labels}}} {value}")

    lines.append("# HELP garage_bucket_exporter_up 1 if the last read of the Garage admin API succeeded.")
    lines.append("# TYPE garage_bucket_exporter_up gauge")
    lines.append(f"garage_bucket_exporter_up {ok}")
    lines.append("# HELP garage_bucket_exporter_scrape_duration_seconds Time spent reading the Garage admin API.")
    lines.append("# TYPE garage_bucket_exporter_scrape_duration_seconds gauge")
    lines.append(f"garage_bucket_exporter_scrape_duration_seconds {time.monotonic() - started:.3f}")
    return "\n".join(lines) + "\n"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/metrics":
            body = collect().encode()
            content_type = "text/plain; version=0.0.4; charset=utf-8"
        elif self.path == "/healthz":
            body, content_type = b"ok\n", "text/plain"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # スクレイプのたびのアクセスログは出さない


if __name__ == "__main__":
    print(f"listening on :{LISTEN_PORT}, admin API {ADMIN_URL}", flush=True)
    ThreadingHTTPServer(("", LISTEN_PORT), Handler).serve_forever()

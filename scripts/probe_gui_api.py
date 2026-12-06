"""Drive the running Gradio app over HTTP the same way the browser does.

1) upload the file to /gradio_api/upload (Gradio only accepts files it uploaded)
2) call /gradio_api/call/summarize with the returned FileData
3) stream the SSE result and print it

    python scripts/probe_gui_api.py [--port 7860] [--file <path>]
"""

import argparse
import json
import mimetypes
import urllib.error
import urllib.request
import uuid
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, default=7860)
parser.add_argument("--file", default="")
args = parser.parse_args()

source = Path(args.file) if args.file else Path(__file__).resolve().parent.parent / "samples" / "sample_paper_text.pdf"
source = source.resolve()
base = f"http://127.0.0.1:{args.port}"
print("file:", source)


def upload(path: Path) -> str:
    boundary = f"----dsh{uuid.uuid4().hex}"
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    body = b"".join(
        [
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="files"; filename="{path.name}"\r\n'.encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode(),
            path.read_bytes(),
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    request = urllib.request.Request(
        f"{base}/gradio_api/upload?upload_id={uuid.uuid4().hex}",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        uploaded = json.loads(response.read().decode("utf-8"))
    print("uploaded:", uploaded)
    return uploaded[0]


try:
    remote_path = upload(source)
except Exception as exc:  # noqa: BLE001
    print("upload failed:", exc)
    raise SystemExit(1)

payload = json.dumps(
    {
        "data": [
            {"path": remote_path, "meta": {"_type": "gradio.FileData"}},
            "sapi:huihui",
        ]
    }
).encode("utf-8")
request = urllib.request.Request(
    f"{base}/gradio_api/call/summarize",
    data=payload,
    headers={"content-type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    print("POST failed:", exc.code, exc.read().decode("utf-8", "replace")[:600])
    raise SystemExit(1)

event_id = body.get("event_id")
print("event_id:", event_id)

with urllib.request.urlopen(f"{base}/gradio_api/call/summarize/{event_id}", timeout=900) as stream:
    print("streaming result (this runs the whole pipeline)...")
    current_event = None
    for raw in stream:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line.startswith("event:"):
            current_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and current_event in ("complete", "error"):
            data = json.loads(line.split(":", 1)[1].strip())
            print(f"\n== {current_event} ==")
            if current_event == "error":
                print(data)
                raise SystemExit(1)
            labels = [
                "status",
                "markdown",
                "summary",
                "keys",
                "audio",
                "stats",
                "audio_info",
                "doc_state",
                "search",
            ]
            for label, value in zip(labels, data):
                if label == "doc_state":
                    if isinstance(value, dict):
                        paragraphs = value.get("paragraphs", [])
                        print(f"[{label}] dict: paragraphs={len(paragraphs)} title={value.get('title', '')!r}")
                    else:
                        print(f"[{label}] {type(value).__name__}: {str(value)[:100]}")
                    continue
                text = "" if value is None else str(value)
                print(f"[{label}] {type(value).__name__}: {text[:180].replace(chr(10), ' | ')}")
            ok = str(data[0]).startswith("✅")
            print("\nRESULT:", "PASS" if ok else "FAIL")
            raise SystemExit(0 if ok else 1)

print("stream ended without a complete/error event")
raise SystemExit(1)

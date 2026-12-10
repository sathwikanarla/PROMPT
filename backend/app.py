from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
import json
import mimetypes
import os
import re
import threading
import uuid


ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = Path(__file__).resolve().parent
DATA_DIR = BACKEND_DIR / "data"
UPLOAD_DIR = BACKEND_DIR / "uploads"
DATA_FILE = DATA_DIR / "items.json"
MAX_REQUEST_SIZE = 8 * 1024 * 1024
MAX_IMAGE_SIZE = 5 * 1024 * 1024
VALID_TYPES = {"lost", "found"}
CATEGORIES = ("electronics", "bags", "id-cards", "books", "accessories")
IMAGE_TYPES = {
    "image/jpeg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
    "image/png": (".png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    "image/gif": (".gif", lambda data: data.startswith((b"GIF87a", b"GIF89a"))),
    "image/webp": (".webp", lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP"),
}
DATA_LOCK = threading.Lock()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def sample_items():
    today = date.today()
    return [
        {
            "id": "sample-backpack",
            "type": "found",
            "name": "Blue Backpack",
            "description": "Medium-sized backpack with black straps.",
            "location": "Central Library",
            "date": today.isoformat(),
            "category": "bags",
            "photo": None,
            "created_at": now_iso(),
        },
        {
            "id": "sample-phone",
            "type": "found",
            "name": "Black Smartphone",
            "description": "Black phone found near a classroom.",
            "location": "Block A, Room 204",
            "date": (today - timedelta(days=1)).isoformat(),
            "category": "electronics",
            "photo": None,
            "created_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        },
        {
            "id": "sample-id-card",
            "type": "found",
            "name": "Student ID Card",
            "description": "Student identity card found on campus.",
            "location": "College Cafeteria",
            "date": (today - timedelta(days=2)).isoformat(),
            "category": "id-cards",
            "photo": None,
            "created_at": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
        },
    ]


def load_items():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    if not DATA_FILE.exists():
        save_items(sample_items())
    with DATA_FILE.open("r", encoding="utf-8") as data_file:
        return json.load(data_file)


def save_items(items):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temporary_file = DATA_FILE.with_suffix(".tmp")
    with temporary_file.open("w", encoding="utf-8") as data_file:
        json.dump(items, data_file, ensure_ascii=False, indent=2)
    os.replace(temporary_file, DATA_FILE)


def infer_category(name, description):
    text = f"{name} {description}".lower()
    keywords = {
        "electronics": ("phone", "laptop", "tablet", "computer", "charger", "headphone", "earbud", "camera"),
        "bags": ("bag", "backpack", "purse", "wallet", "suitcase"),
        "id-cards": ("id card", "identity card", "student card", "badge", "license"),
        "books": ("book", "notebook", "textbook", "journal"),
        "accessories": ("watch", "key", "keys", "jewelry", "glasses", "umbrella", "scarf"),
    }
    for category, words in keywords.items():
        if any(word in text for word in words):
            return category
    return "other"


def parse_multipart(content_type, body):
    message_bytes = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + body
    )
    message = BytesParser(policy=policy.default).parsebytes(message_bytes)
    if not message.is_multipart():
        raise ValueError("Expected a multipart form.")

    fields = {}
    image = None
    for part in message.iter_parts():
        field_name = part.get_param("name", header="content-disposition")
        if not field_name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename:
            if field_name == "item-photo" and payload:
                image = (part.get_content_type().lower(), payload)
        else:
            charset = part.get_content_charset() or "utf-8"
            fields[field_name] = payload.decode(charset, errors="replace").strip()
    return fields, image


class FindItHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, format_string, *args):
        print(f"[{self.log_date_time_string()}] {format_string % args}")

    def send_json(self, status, payload):
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Invalid content length.")
        if length < 0 or length > MAX_REQUEST_SIZE:
            raise OverflowError("Request must be smaller than 8 MB.")
        return self.rfile.read(length)

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.path == "/api/items":
            self.get_items(parse_qs(parsed.query))
            return
        if parsed.path == "/api/stats":
            self.get_stats()
            return
        if parsed.path.startswith("/api/") or parsed.path.startswith("/backend/"):
            self.send_json(404, {"error": "Not found."})
            return
        if parsed.path.startswith("/uploads/"):
            self.serve_upload(parsed.path)
            return
        super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path != "/api/items":
            self.send_json(404, {"error": "Not found."})
            return
        try:
            body = self.read_body()
            content_type = self.headers.get("Content-Type", "")
            if not content_type.lower().startswith("multipart/form-data"):
                self.send_json(415, {"error": "Submit the report as a multipart form."})
                return
            fields, image = parse_multipart(content_type, body)
            item = self.create_item(fields, image)
            self.send_json(201, {"item": item})
        except OverflowError as error:
            self.send_json(413, {"error": str(error)})
        except (ValueError, UnicodeError) as error:
            self.send_json(400, {"error": str(error)})
        except Exception as error:
            print(f"Failed to save report: {error}")
            self.send_json(500, {"error": "The report could not be saved."})

    def get_items(self, query):
        with DATA_LOCK:
            items = load_items()
        search = query.get("search", [""])[0].strip().casefold()
        category = query.get("category", [""])[0].strip().casefold()
        item_type = query.get("type", [""])[0].strip().casefold()
        if category and category not in CATEGORIES:
            self.send_json(400, {"error": "Unknown category."})
            return
        if item_type and item_type not in VALID_TYPES:
            self.send_json(400, {"error": "Type must be lost or found."})
            return
        if search:
            items = [
                item for item in items
                if search in " ".join((item["name"], item["description"], item["location"])).casefold()
            ]
        if category:
            items = [item for item in items if item["category"] == category]
        if item_type:
            items = [item for item in items if item["type"] == item_type]
        items.sort(key=lambda item: item["created_at"], reverse=True)
        self.send_json(200, {"items": items})

    def get_stats(self):
        with DATA_LOCK:
            items = load_items()
        reunited = sum(1 for item in items if item["type"] == "reunited")
        self.send_json(200, {"total": len(items), "reunited": reunited})

    def create_item(self, fields, image):
        item_type = fields.get("report-type", "").lower()
        name = fields.get("item-name", "")
        description = fields.get("description", "")
        location = fields.get("location", "")
        item_date = fields.get("item-date", "")
        if item_type not in VALID_TYPES:
            raise ValueError("Choose whether the item was lost or found.")
        if not name or len(name) > 120:
            raise ValueError("Item name is required and must be 120 characters or fewer.")
        if not description or len(description) > 1000:
            raise ValueError("Description is required and must be 1,000 characters or fewer.")
        if not location or len(location) > 160:
            raise ValueError("Location is required and must be 160 characters or fewer.")
        try:
            date.fromisoformat(item_date)
        except ValueError:
            raise ValueError("Enter a valid item date.")

        photo_url = None
        saved_photo = None
        if image:
            image_type, image_data = image
            image_spec = IMAGE_TYPES.get(image_type)
            if not image_spec or not image_spec[1](image_data):
                raise ValueError("Use a valid JPEG, PNG, GIF, or WebP image.")
            if len(image_data) > MAX_IMAGE_SIZE:
                raise OverflowError("Images must be 5 MB or smaller.")
            extension = image_spec[0]
            filename = f"{uuid.uuid4().hex}{extension}"
            saved_photo = UPLOAD_DIR / filename
            photo_url = f"/uploads/{filename}"

        item = {
            "id": uuid.uuid4().hex,
            "type": item_type,
            "name": name,
            "description": description,
            "location": location,
            "date": item_date,
            "category": infer_category(name, description),
            "photo": photo_url,
            "created_at": now_iso(),
        }
        if saved_photo:
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            saved_photo.write_bytes(image_data)
        with DATA_LOCK:
            items = load_items()
            items.append(item)
            save_items(items)
        return item

    def serve_upload(self, request_path):
        filename = unquote(request_path.removeprefix("/uploads/"))
        if not re.fullmatch(r"[a-f0-9]{32}\.(jpg|png|gif|webp)", filename):
            self.send_json(404, {"error": "Not found."})
            return
        path = UPLOAD_DIR / filename
        if not path.is_file():
            self.send_json(404, {"error": "Not found."})
            return
        payload = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 8000), FindItHandler)
    print("FindIt is running at http://127.0.0.1:8000")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nFindIt server stopped.")
    finally:
        server.server_close()

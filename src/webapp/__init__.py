import secrets
from pathlib import Path

from flask import Flask

from . import db, jobs

DEFAULT_DATA_DIR = Path("data/web")
MAX_UPLOAD_SIZE = 300 * 1024 * 1024  # 300 MB


def create_app(data_dir: Path = DEFAULT_DATA_DIR) -> Flask:
    data_dir = data_dir.resolve()
    uploads_dir = data_dir / "uploads"
    output_dir = data_dir / "output"
    db_path = data_dir / "library.db"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    app = Flask(__name__)
    app.secret_key = secrets.token_hex(16)  # nur für Flash-Meldungen (lokal, Neustart-fest nicht nötig)
    app.config["DB_PATH"] = db_path
    app.config["UPLOADS_DIR"] = uploads_dir
    app.config["OUTPUT_DIR"] = output_dir
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_SIZE
    # Werkzeug begrenzt Formularfelder (ohne Dateien) auf 500 kB; das Markdown eines großen Dokuments
    # (Bearbeiten-Seite) ist größer ("Request Entity Too Large")
    app.config["MAX_FORM_MEMORY_SIZE"] = MAX_UPLOAD_SIZE

    db.init_db(db_path)

    from .routes import bp

    app.register_blueprint(bp)

    jobs.start_worker(db_path, uploads_dir, output_dir)

    return app

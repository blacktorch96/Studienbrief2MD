from pathlib import Path

from flask import Flask

from . import db, jobs

DEFAULT_DATA_DIR = Path("webapp_data")
MAX_UPLOAD_SIZE = 300 * 1024 * 1024  # 300 MB


def create_app(data_dir: Path = DEFAULT_DATA_DIR) -> Flask:
    data_dir = data_dir.resolve()
    uploads_dir = data_dir / "uploads"
    output_dir = data_dir / "output"
    db_path = data_dir / "library.db"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    app = Flask(__name__)
    app.config["DB_PATH"] = db_path
    app.config["UPLOADS_DIR"] = uploads_dir
    app.config["OUTPUT_DIR"] = output_dir
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_SIZE

    db.init_db(db_path)

    from .routes import bp

    app.register_blueprint(bp)

    jobs.start_worker(db_path, uploads_dir, output_dir)

    return app

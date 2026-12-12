"""ChessLab FastAPI REST API package (`/api/v1`)."""

from chesslab.api.app import create_app, get_default_app

__all__ = ["create_app", "get_default_app"]

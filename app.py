"""Vercel WSGI entrypoint for the MATRIX frontend."""

from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
from http import HTTPStatus
from io import BytesIO
from urllib.parse import parse_qs
from typing import Callable

from frontend_matrix.server import (
    BASE_DIR,
    obtener_estado,
    obtener_reportes,
    obtener_wikis,
    procesar_pregunta,
)

MIN_PASSWORD_LENGTH = 16
MAX_REQUEST_BYTES = 10000
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def _authorized(environ: dict, expected_password: str) -> bool:
    authorization = environ.get("HTTP_AUTHORIZATION", "")
    scheme, separator, credentials = authorization.partition(" ")
    if not separator or scheme.lower() != "basic":
        return False
    try:
        decoded = base64.b64decode(credentials.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    username, separator, password = decoded.partition(":")
    return (
        bool(separator)
        and username == "matrix"
        and hmac.compare_digest(password, expected_password)
    )


def _respond(
    start_response: Callable,
    status: int,
    body: bytes,
    content_type: str,
    extra_headers: list[tuple[str, str]] | None = None,
) -> list[bytes]:
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "private, no-store"),
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "no-referrer"),
        (
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self'; img-src 'self' data:; "
            "style-src 'self'; script-src 'self'; object-src 'none'; "
            "base-uri 'self'; frame-ancestors 'none'",
        ),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [body]


def _respond_json(start_response: Callable, payload: dict, status: int = 200) -> list[bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return _respond(start_response, status, body, "application/json; charset=utf-8")


def _read_request_body(environ: dict) -> tuple[bytes | None, dict | None, int]:
    raw_length = environ.get("CONTENT_LENGTH", "")
    if raw_length:
        try:
            length = int(raw_length)
        except ValueError:
            return None, {"error": "Content-Length inválido."}, 400
        if length < 0:
            return None, {"error": "Content-Length inválido."}, 400
        if length > MAX_REQUEST_BYTES:
            return None, {"error": "La pregunta excede el límite permitido."}, 413
    else:
        length = MAX_REQUEST_BYTES + 1

    body = environ.get("wsgi.input", BytesIO()).read(min(length, MAX_REQUEST_BYTES + 1))
    if len(body) > MAX_REQUEST_BYTES:
        return None, {"error": "La pregunta excede el límite permitido."}, 413
    return body, None, 200


def application(environ: dict, start_response: Callable) -> list[bytes]:
    password = os.environ.get("APP_PASSWORD", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        return _respond_json(
            start_response,
            {"error": "Configura APP_PASSWORD con al menos 16 caracteres en Vercel."},
            503,
        )
    if not _authorized(environ, password):
        return _respond(
            start_response,
            401,
            b"Autenticacion requerida.",
            "text/plain; charset=utf-8",
            [("WWW-Authenticate", 'Basic realm="MATRIX", charset="UTF-8"')],
        )

    method = environ.get("REQUEST_METHOD", "GET").upper()
    path = environ.get("PATH_INFO", "/")
    query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)

    if method == "GET":
        if path in STATIC_FILES:
            filename, content_type = STATIC_FILES[path]
            asset = BASE_DIR / filename
            try:
                body = asset.read_bytes()
            except OSError:
                return _respond_json(
                    start_response, {"error": "Archivo no encontrado."}, 404
                )
            return _respond(start_response, 200, body, content_type)
        if path == "/api/estado":
            return _respond_json(start_response, obtener_estado())
        if path == "/api/reportes":
            payload, status = obtener_reportes(query)
            return _respond_json(start_response, payload, status)
        if path == "/api/wikis":
            payload, status = obtener_wikis(query)
            return _respond_json(start_response, payload, status)
        return _respond_json(start_response, {"error": "Ruta no encontrada."}, 404)

    if method == "POST" and path == "/api/ask":
        body, error, status = _read_request_body(environ)
        if error is not None:
            return _respond_json(start_response, error, status)
        payload, status = procesar_pregunta(body or b"")
        return _respond_json(start_response, payload, status)

    if method == "POST":
        return _respond_json(start_response, {"error": "Ruta no encontrada."}, 404)
    return _respond(
        start_response,
        405,
        b"Metodo no permitido.",
        "text/plain; charset=utf-8",
        [("Allow", "GET, POST")],
    )

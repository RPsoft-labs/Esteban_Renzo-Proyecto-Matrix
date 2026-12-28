import base64
import json
import os
import unittest
from io import BytesIO
from unittest.mock import patch

from app import application


class TestVercelWsgi(unittest.TestCase):
    password = "matrix-test-password-123"

    def request(self, path="/", method="GET", body=b"", password=None):
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path.split("?", 1)[0],
            "QUERY_STRING": path.partition("?")[2],
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": BytesIO(body),
        }
        if password is not None:
            credentials = base64.b64encode(f"matrix:{password}".encode()).decode()
            environ["HTTP_AUTHORIZATION"] = f"Basic {credentials}"

        result = {}

        def start_response(status, headers):
            result["status"] = status
            result["headers"] = dict(headers)

        with patch.dict(os.environ, {"APP_PASSWORD": self.password}):
            response_body = b"".join(application(environ, start_response))
        return result, response_body

    def test_requires_password_for_static_files_and_api(self):
        for path in ("/", "/api/estado"):
            result, _ = self.request(path)
            self.assertTrue(result["status"].startswith("401"))
            self.assertIn("WWW-Authenticate", result["headers"])

    def test_missing_password_fails_closed(self):
        environ = {
            "REQUEST_METHOD": "GET",
            "PATH_INFO": "/",
            "QUERY_STRING": "",
            "wsgi.input": BytesIO(),
        }
        result = {}

        def start_response(status, headers):
            result["status"] = status

        with patch.dict(os.environ, {}, clear=True):
            body = b"".join(application(environ, start_response))
        self.assertTrue(result["status"].startswith("503"))
        self.assertIn(b"APP_PASSWORD", body)

    def test_authenticated_static_page_is_served(self):
        result, body = self.request("/", password=self.password)
        self.assertTrue(result["status"].startswith("200"))
        self.assertIn(b"MATRIX", body)
        self.assertEqual(result["headers"]["Cache-Control"], "private, no-store")

    def test_wiki_endpoint_returns_bounded_page(self):
        result, body = self.request(
            "/api/wikis?page=1&limit=10", password=self.password
        )
        self.assertTrue(result["status"].startswith("200"))
        self.assertLess(len(body), 4_500_000)
        self.assertIn(b'"hay_mas": true', body)

    def test_ask_rejects_invalid_json_without_external_calls(self):
        result, _ = self.request(
            "/api/ask", method="POST", body=b"{", password=self.password
        )
        self.assertTrue(result["status"].startswith("400"))

    def test_authenticated_ask_reaches_backend(self):
        body = json.dumps({"pregunta": "consulta"}).encode()
        with patch(
            "frontend_matrix.server.responder_con_gemini",
            return_value={"respuesta": "respuesta de prueba"},
        ):
            result, response_body = self.request(
                "/api/ask", method="POST", body=body, password=self.password
            )
        self.assertTrue(result["status"].startswith("200"))
        self.assertEqual(
            json.loads(response_body), {"respuesta": "respuesta de prueba"}
        )


if __name__ == "__main__":
    unittest.main()

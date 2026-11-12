"""Ephemeral bootstrap, same-origin session and CSRF tokens."""
from http.cookies import SimpleCookie
import secrets
import threading


class LocalAuth:
    def __init__(self):
        self.bootstrap = secrets.token_urlsafe(32)
        self._used = False
        self._sessions = {}
        self._lock = threading.Lock()

    def exchange(self, token):
        with self._lock:
            if not isinstance(token, str) or self._used or not secrets.compare_digest(token, self.bootstrap):
                raise PermissionError("invalid or consumed local entry token")
            self._used = True
            session, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self._sessions[session] = csrf
            return session, csrf

    def session(self, cookie):
        try:
            parsed = SimpleCookie(cookie or "")
            return self._sessions.get(parsed["aci_session"].value)
        except (KeyError, ValueError):
            return None

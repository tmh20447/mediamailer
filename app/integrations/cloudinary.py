"""Minimal Cloudinary uploader (same service Tautulli uses for newsletter images).

Posters are fetched from Tautulli on the LAN, uploaded once to Cloudinary,
and the public CDN URL is used in emails + the hosted newsletter archive.
"""
import base64
import hashlib
import time

import httpx


class Cloudinary:
    def __init__(self, cloud_name: str, api_key: str, api_secret: str,
                 timeout: float = 30.0):
        self.cloud_name = (cloud_name or "").strip()
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.cloud_name and self.api_key and self.api_secret)

    def ping(self) -> bool:
        try:
            r = httpx.get(
                f"https://api.cloudinary.com/v1_1/{self.cloud_name}/resources/image",
                params={"max_results": 1},
                auth=(self.api_key, self.api_secret),
                timeout=self.timeout)
            return r.status_code == 200
        except Exception:
            return False

    def upload(self, data: bytes, public_id: str) -> str | None:
        """Signed upload; returns the https URL or None."""
        ts = str(int(time.time()))
        to_sign = f"public_id={public_id}&timestamp={ts}{self.api_secret}"
        signature = hashlib.sha1(to_sign.encode()).hexdigest()
        b64 = base64.b64encode(data).decode()
        try:
            r = httpx.post(
                f"https://api.cloudinary.com/v1_1/{self.cloud_name}/image/upload",
                data={
                    "file": f"data:image/jpeg;base64,{b64}",
                    "public_id": public_id,
                    "timestamp": ts,
                    "api_key": self.api_key,
                    "signature": signature,
                },
                timeout=self.timeout)
            r.raise_for_status()
            return r.json().get("secure_url")
        except Exception:
            return None

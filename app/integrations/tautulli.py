"""Tautulli API v2 client."""
import httpx


class Tautulli:
    def __init__(self, url: str, api_key: str, timeout: float = 15.0):
        self.base = (url or "").rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.base and self.api_key)

    def _cmd(self, cmd: str, **params):
        r = httpx.get(
            f"{self.base}/api/v2",
            params={"apikey": self.api_key, "cmd": cmd, **params},
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()["response"]
        if data.get("result") != "success":
            raise RuntimeError(f"Tautulli {cmd} failed: {data.get('message')}")
        return data.get("data")

    def ping(self) -> bool:
        try:
            self._cmd("status")
            return True
        except Exception:
            return False

    def server_info(self):
        return self._cmd("get_server_info")

    def users(self):
        """List of users with username, friendly_name, email, is_active."""
        users = self._cmd("get_users") or []
        return [u for u in users if u.get("username") not in (None, "Local")]

    def users_table(self):
        """Includes last_seen (epoch) per user."""
        data = self._cmd("get_users_table", length=1000)
        return data.get("data", []) if isinstance(data, dict) else []

    def recently_added(self, count: int = 50):
        data = self._cmd("get_recently_added", count=count)
        return data.get("recently_added", []) if isinstance(data, dict) else []

    def activity(self):
        return self._cmd("get_activity")

    def libraries(self):
        return self._cmd("get_libraries") or []

    def library_counts(self):
        return self.libraries()

    def history(self, length: int = 1000, start: int = 0, **params):
        """Watch history rows.

        Useful params: user_id, section_id, media_type, after ("YYYY-MM-DD"),
        order_column ("date"), order_dir ("desc").  Each row carries user,
        full_title, duration (seconds actually watched), percent_complete,
        stopped (epoch) and transcode_decision.
        """
        data = self._cmd("get_history", length=length, start=start, **params)
        return data.get("data", []) if isinstance(data, dict) else []

    def library_media_info(self, section_id, length: int = 5000,
                           order_column: str = "added_at", **params):
        """Per-item library rows including added_at, last_played, play_count
        and file_size — the basis for forgotten / never-watched reporting.

        Tautulli only fills last_played and play_count when the library has
        been through a "media info" refresh, so rows can legitimately come
        back with those fields empty on a fresh install.
        """
        data = self._cmd("get_library_media_info", section_id=section_id,
                         length=length, order_column=order_column,
                         refresh="false", **params)
        return data.get("data", []) if isinstance(data, dict) else []

    def home_stats(self, time_range: int = 30, stats_count: int = 10):
        """Tautulli's own home-page aggregates (top users, top media, ...)."""
        return self._cmd("get_home_stats", time_range=time_range,
                         stats_count=stats_count, stats_type="plays") or []

    def image_url(self, thumb: str, width: int = 300, height: int = 450) -> str:
        """Proxy image URL through Tautulli (works if Tautulli is reachable by the mail client — usually only on LAN)."""
        return (f"{self.base}/api/v2?apikey={self.api_key}&cmd=pms_image_proxy"
                f"&img={thumb}&width={width}&height={height}&fallback=poster")

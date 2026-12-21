"""Several connections behaving like one client.

Members are (id, name, client); the main connection has id "". Anything that
is only unique within one server (Plex rating keys, library and session ids,
artwork paths, user ids) is tagged "<id>~<value>" for the additional ones, so
two servers never get mixed up, and the tag routes follow-up calls back.

A member that errors is left out. If all of them error, the error is raised.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

KEYS = ("rating_key", "parent_rating_key", "grandparent_rating_key")
THUMBS = ("thumb", "parent_thumb", "grandparent_thumb")


def tag(iid: str, value):
    return f"{iid}~{value}" if iid and value not in (None, "") else value


def untag(value) -> tuple[str, str]:
    iid, sep, rest = str(value or "").partition("~")
    return (iid, rest) if sep else ("", str(value or ""))


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


class _Fan:
    def __init__(self, members):
        self.members = members

    @property
    def configured(self) -> bool:
        return bool(self.members)

    def _each(self, fn) -> list[tuple[str, str, object]]:
        def one(m):
            try:
                return m[0], m[1], fn(m[2]), None
            except Exception as e:  # noqa: BLE001
                return m[0], m[1], None, e
        with ThreadPoolExecutor(min(8, len(self.members))) as ex:
            rows = list(ex.map(one, self.members))
        good = [r[:3] for r in rows if r[3] is None]
        if not good:
            raise rows[0][3]
        return good

    def _client(self, iid: str):
        return next((c for i, _n, c in self.members if i == iid), None)

    def ping(self) -> bool:
        return any(ok for _i, _n, ok in self._each(lambda c: c.ping()))


class MultiList(_Fan):
    """Lists are joined, dicts merged (the main connection wins), numbers added."""

    @property
    def label(self) -> str:
        return getattr(self.members[0][2], "label", "")

    def monitors(self):
        return [{**m, "name": f"{m['name']} · {n}" if n else m["name"]}
                for _i, n, rows in self._each(lambda c: c.monitors()) for m in rows]

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*a, **kw):
            results = [r for _i, _n, r in self._each(lambda c: getattr(c, name)(*a, **kw))]
            if all(isinstance(r, list) for r in results):
                return [x for r in results for x in r]
            if all(isinstance(r, dict) for r in results):
                out: dict = {}
                for r in reversed(results):
                    out.update(r)
                return out
            return results[0]
        return call


class MultiSeerr(_Fan):
    def __init__(self, members, links: dict | None = None):
        super().__init__(members)
        self.links = links or {}    # which media server each Seerr adds to

    def users(self):
        return [u for _i, _n, rows in self._each(lambda c: c.users()) for u in rows]

    def user_email_map(self):
        out: dict = {}
        for _i, _n, m in reversed(self._each(lambda c: c.user_email_map())):
            out.update(m)
        return out

    def requests(self, limit: int = 2000, filter_: str = "all"):
        out = []
        for iid, _n, rows in self._each(lambda c: c.requests(limit=limit, filter_=filter_)):
            for r in rows:
                media = dict(r.get("media") or {})
                if media.get("ratingKey"):
                    media["ratingKey"] = tag(self.links.get(iid, ""), media["ratingKey"])
                out.append({**r, "media": media})
        out.sort(key=lambda r: r.get("createdAt") or "", reverse=True)
        return out[:limit]

    def _get(self, path: str, **params):
        if path == "/request/count":
            total: Counter = Counter()
            for _i, _n, d in self._each(lambda c: c._get(path)):
                total.update({k: v for k, v in d.items() if isinstance(v, int)})
            return dict(total)
        if path == "/request":
            rows = [r for _i, _n, d in self._each(lambda c: c._get(path, **params)) for r in d.get("results") or []]
            rows.sort(key=lambda r: r.get("createdAt") or "", reverse=True)
            return {"results": rows[:int(params.get("take") or len(rows) or 1)]}
        return self._each(lambda c: c._get(path, **params))[0][2]   # title lookups: any of them knows TMDB


class MultiMedia(_Fan):
    """Tautulli's methods over several media servers or watch history sources."""

    def __init__(self, members, plex: set[str], since: dict[str, float] | None = None):
        super().__init__(members)
        self.plex = plex            # ids whose rating keys are plain numbers and could clash
        self.since = since or {}    # when each additional server was connected

    def _tag_row(self, iid: str, name: str, row: dict) -> dict:
        if not iid:
            return row
        row = dict(row, _server=name, _since=self.since.get(iid, 0))
        for k in KEYS if iid in self.plex else ():
            if row.get(k):
                row[k] = tag(iid, row[k])
        for k in THUMBS:
            if row.get(k):
                row[k] = tag(iid, row[k])
        return row

    def _rows(self, fn) -> list[dict]:
        return [self._tag_row(i, n, r) for i, n, rows in self._each(fn) for r in rows or []]

    # ---- people
    def users(self):
        """One row per user name; user_id lists that person's id on each server."""
        out: dict[str, dict] = {}
        for iid, _n, rows in self._each(lambda c: c.users()):
            for u in rows:
                name = u.get("username") or ""
                uid = tag(iid, u.get("user_id"))
                got = out.setdefault(name.lower(), dict(u, user_id=None))
                got["user_id"] = uid if got["user_id"] is None else f"{got['user_id']},{uid}"
                got["email"] = got.get("email") or u.get("email") or ""
                got["is_active"] = bool(got.get("is_active", 1)) or bool(u.get("is_active", 1))
        return list(out.values())

    def users_table(self):
        out: dict[str, dict] = {}
        for _i, _n, rows in self._each(lambda c: c.users_table()):
            for u in rows:
                key = (u.get("username") or "").lower()
                old = out.get(key)
                if not old:
                    out[key] = dict(u)
                    continue
                new = dict(u) if _num(u.get("last_seen")) > _num(old.get("last_seen")) else old
                new["plays"] = int(_num(u.get("plays")) + _num(old.get("plays")))
                new["duration"] = int(_num(u.get("duration")) + _num(old.get("duration")))
                out[key] = new
        return list(out.values())

    # ---- library
    def recently_added(self, count: int = 50):
        """The same title on two servers is listed once, from when it first landed."""
        best: dict[tuple, dict] = {}
        for r in self._rows(lambda c: c.recently_added(count)):
            key = (r.get("media_type"), str(r.get("grandparent_title") or r.get("parent_title") or "").lower(),
                   str(r.get("title") or "").lower(), str(r.get("year") or ""), str(r.get("parent_media_index") or ""),
                   str(r.get("media_index") or ""))
            if key not in best or _num(r.get("added_at")) < _num(best[key].get("added_at")):
                best[key] = r
        return sorted(best.values(), key=lambda r: _num(r.get("added_at")), reverse=True)[:count]

    def _libs(self, fn):
        groups = self._each(fn)
        seen = Counter(lib.get("section_name") for _i, _n, rows in groups for lib in rows or [])
        return [lib if not iid else dict(
            lib, section_id=tag(iid, lib.get("section_id")),
            section_name=f"{lib.get('section_name')} · {name}" if seen[lib.get("section_name")] > 1 else lib.get("section_name"))
            for iid, name, rows in groups for lib in rows or []]

    def libraries(self):
        return self._libs(lambda c: c.libraries())

    def library_counts(self):
        return self._libs(lambda c: c.library_counts())

    def library_media_info(self, section_id, length: int = 5000, **kw):
        iid, section = untag(section_id)
        c = self._client(iid)
        name = next((n for i, n, _c in self.members if i == iid), "")
        return [self._tag_row(iid, name, r) for r in c.library_media_info(section, length=length, **kw)] if c else []

    def image_request(self, thumb: str, width: int = 300, height: int = 450) -> tuple[str, dict]:
        iid, rest = untag(thumb)
        c = self._client(iid)
        return image_request(c, rest, width, height) if c else ("", {})

    def image_url(self, thumb: str, width: int = 300, height: int = 450) -> str:
        return self.image_request(thumb, width, height)[0]

    # ---- plays
    def history(self, length: int = 1000, start: int = 0, user_id=None, **params):
        length, start = int(length), int(start)
        if user_id not in (None, ""):
            rows = []
            for part in str(user_id).split(","):
                iid, uid = untag(part)
                c = self._client(iid)
                if c:
                    name = next(n for i, n, _c in self.members if i == iid)
                    rows += [self._tag_row(iid, name, r) for r in c.history(length=length + start, user_id=uid, **params)]
        else:
            rows = self._rows(lambda c: c.history(length=length + start, **params))
        rows.sort(key=lambda r: _num(r.get("stopped") or r.get("date") or r.get("started")), reverse=True)
        return rows[start:start + length]

    def home_stats(self, time_range: int = 30, stats_count: int = 10, **_):
        merged: dict[str, dict[str, dict]] = {}
        for _i, _n, stats in self._each(lambda c: c.home_stats(time_range=time_range, stats_count=max(25, int(stats_count)))):
            for s in stats or []:
                rows = merged.setdefault(s.get("stat_id"), {})
                for r in s.get("rows") or []:
                    key = str(r.get("friendly_name") or r.get("user") if s.get("stat_id") == "top_users"
                              else r.get("platform") if s.get("stat_id") == "top_platforms" else r.get("title")).lower()
                    old = rows.get(key)
                    if not old:
                        rows[key] = dict(r)
                    elif s.get("stat_id") == "most_concurrent":
                        old["count"] = max(_num(old.get("count")), _num(r.get("count")))
                    else:
                        old["total_plays"] = int(_num(old.get("total_plays")) + _num(r.get("total_plays")))
        return [{"stat_id": sid, "rows": (list(rows.values()) if sid == "most_concurrent" else sorted(
            rows.values(), key=lambda r: _num(r.get("total_plays")), reverse=True))[:int(stats_count)]}
            for sid, rows in merged.items()]

    def activity(self):
        out: dict = {"sessions": []}
        for iid, name, a in self._each(lambda c: c.activity() or {}):
            for s in a.get("sessions") or []:
                s = self._tag_row(iid, name, s)
                out["sessions"].append(dict(s, session_key=tag(iid, s.get("session_key"))) if iid else s)
            for k, v in a.items():
                if k.startswith(("stream_count", "total_bandwidth", "wan_bandwidth", "lan_bandwidth")):
                    out[k] = int(_num(out.get(k)) + _num(v))
        return out

    def _cmd(self, cmd: str, **params):
        """The Tautulli commands the jobs call by name."""
        if cmd == "get_history":
            return {"data": self.history(**params)}
        if cmd == "get_home_stats":
            return self.home_stats(params.get("time_range", 30), params.get("stats_count", 10))
        if cmd == "get_metadata":
            iid, key = untag(params.get("rating_key"))
            c = self._client(iid)
            return c._cmd(cmd, rating_key=key) if c else {}
        return self._each(lambda c: c._cmd(cmd, **params))[0][2]


def image_request(client, thumb: str, width: int = 300, height: int = 450) -> tuple[str, dict]:
    """(url, headers) for artwork, whichever kind of client it is."""
    if isinstance(client, MultiMedia):
        return client.image_request(thumb, width, height)
    return client.image_url(thumb, width, height), getattr(client, "_headers", dict)()

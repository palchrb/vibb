"""Follow-profile sections, synced by the server (the box skips its own
once linked): every VIBB_PROFILE_SYNC_S (6 h) and whenever kicked (a
follow-section added or changed, Spotify API credentials arrived).

Network first, without the store's lock; then Store.apply_profiles
re-reads the document under the lock and applies (the box's rule)."""

import threading

import srvconfig as cfg
from vibb import spotify_web


class ProfileSync:
    def __init__(self, store):
        self.store = store
        self._ev = threading.Event()
        self._thread = None

    def kick(self):
        self._ev.set()

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="profile-sync")
        self._thread.start()
        self.kick()     # once at start: the document may have changed

    def _run(self):
        while True:
            self._ev.wait(cfg.PROFILE_SYNC_S)
            self._ev.clear()
            try:
                self.sync_once()
            except Exception as e:  # never let the thread die
                cfg.log(f"profile sync failed: {type(e).__name__}")

    def sync_once(self):
        users = self.store.follow_users()
        if not users or not spotify_web.configured():
            return False
        fetched = {}
        for user in users:
            try:
                fetched[user] = spotify_web.user_playlists(user)
            except Exception as e:
                # the reason in a few words; never the request (it holds
                # the app token)
                code = getattr(e, "code", None)
                cfg.log(f"profile sync: {user}: "
                        f"{('HTTP %d' % code) if isinstance(code, int) else type(e).__name__}")
        return self.store.apply_profiles(fetched) if fetched else False

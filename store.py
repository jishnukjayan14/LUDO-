"""
Server-side persistent DataStore for Ludo India (SQLite default + optional PostgreSQL).
Automatically migrates legacy data/store.json on first startup and persists user profiles,
coins, chat quotas, friendships, direct messages, email OTP challenges, and auth config.
"""
import os
import json
import time
import hmac
import hashlib
import secrets
import sqlite3
import datetime
import threading
from typing import Dict, List, Any, Optional, Tuple

DATA_DIR = os.environ.get("LUDO_DATA_DIR", "").strip() or os.path.join(os.path.dirname(__file__), "data")
DEFAULT_DB_PATH = os.path.join(DATA_DIR, "ludo.db")
LEGACY_JSON_PATH = os.path.join(DATA_DIR, "store.json")

DAILY_FRIEND_TEXT_LIMIT = 20
DAILY_FRIEND_VOICE_LIMIT = 5
INITIAL_COINS = 500
INITIAL_FREE_VOICE = 3
INITIAL_FREE_TEXT = 5
VOICE_UNLOCK_COST = 50
VOICE_UNLOCK_SESSIONS = 3
INGAME_TEXT_COST = 10
DAILY_STREAK_REWARDS = [100, 150, 200, 300, 400, 500, 1000]
SPIN_WHEEL_SLICES = [50, 100, 200, 500, 75, 150, 300, 1000]
SPIN_WHEEL_WEIGHTS = [22, 22, 18, 8, 12, 10, 6, 2]


def _today_str() -> str:
    return datetime.date.today().isoformat()


def _yesterday_str() -> str:
    return (datetime.date.today() - datetime.timedelta(days=1)).isoformat()


def _make_thread_key(id1: str, id2: str) -> str:
    return "::".join(sorted([id1, id2]))


def _hash_otp(email: str, otp_code: str, salt: str) -> str:
    payload = f"{email.strip().lower()}:{otp_code.strip()}".encode("utf-8")
    return hmac.new(salt.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def _default_stats() -> Dict[str, int]:
    return {
        "matches": 0,
        "wins": 0,
        "podiums": 0,
        "captures": 0,
        "winStreak": 0,
        "bestStreak": 0,
        "coinsWon": 0,
    }


def compute_rank_tier(wins: int, coins: int = 0) -> Dict[str, str]:
    if wins >= 50:
        return {"label": "Grandmaster", "icon": "👑"}
    if wins >= 25:
        return {"label": "Diamond", "icon": "💎"}
    if wins >= 10:
        return {"label": "Gold", "icon": "🥇"}
    if wins >= 3 or coins >= 5000:
        return {"label": "Silver", "icon": "🥈"}
    return {"label": "Bronze", "icon": "🥉"}


class DataStore:
    def __init__(self, path: Optional[str] = None, database_url: Optional[str] = None):
        self._lock = threading.RLock()
        self.database_url = database_url if database_url is not None else (
            os.environ.get("DATABASE_URL", "").strip() if path is None else ""
        )
        if self.database_url.startswith("postgres://"):
            self.database_url = "postgresql://" + self.database_url[len("postgres://"):]
        self.use_postgres = bool(
            self.database_url and self.database_url.startswith("postgresql://")
        )

        if path is None:
            self.db_path = DEFAULT_DB_PATH
            self.legacy_json_path = LEGACY_JSON_PATH
        elif path.endswith(".json"):
            self.legacy_json_path = path
            self.db_path = os.path.splitext(path)[0] + ".db"
        else:
            self.db_path = path
            self.legacy_json_path = os.path.splitext(path)[0] + ".json"

        self.path = self.db_path
        self.backend_name = "postgres" if self.use_postgres else "sqlite"
        self.users: Dict[str, Dict[str, Any]] = {}
        self.messages: Dict[str, List[Dict[str, Any]]] = {}
        self._pg_driver = None

        if self.use_postgres:
            self._pg_driver = self._load_pg_driver()

        self._init_schema()
        self.load()

    @staticmethod
    def _load_pg_driver():
        try:
            import psycopg  # type: ignore
            return ("psycopg3", psycopg)
        except ImportError:
            try:
                import psycopg2  # type: ignore
                return ("psycopg2", psycopg2)
            except ImportError as exc:
                raise RuntimeError(
                    "DATABASE_URL is set to PostgreSQL, but neither 'psycopg' nor 'psycopg2' is installed."
                ) from exc

    def _connect(self):
        if self.use_postgres:
            _, mod = self._pg_driver
            return mod.connect(self.database_url)
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        return sqlite3.connect(self.db_path, timeout=15.0)

    def _sql(self, query: str) -> str:
        if self.use_postgres:
            return query.replace("?", "%s")
        return query

    def _init_schema(self):
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        account_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        state TEXT NOT NULL DEFAULT 'All India',
                        email TEXT NOT NULL DEFAULT '',
                        auth_provider TEXT NOT NULL DEFAULT 'guest',
                        coins INTEGER NOT NULL DEFAULT 500,
                        free_voice_left INTEGER NOT NULL DEFAULT 3,
                        free_text_left INTEGER NOT NULL DEFAULT 5,
                        daily_quota_json TEXT NOT NULL,
                        daily_bonus_json TEXT NOT NULL,
                        last_spin_date TEXT,
                        friends_json TEXT NOT NULL,
                        incoming_requests_json TEXT NOT NULL,
                        outgoing_requests_json TEXT NOT NULL,
                        stats_json TEXT NOT NULL DEFAULT '{}',
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL
                    )
                    """
                )
                try:
                    cur.execute("ALTER TABLE users ADD COLUMN stats_json TEXT NOT NULL DEFAULT '{}'")
                except Exception:
                    conn.rollback()
                    cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS messages (
                        id TEXT PRIMARY KEY,
                        thread_key TEXT NOT NULL,
                        from_id TEXT NOT NULL,
                        from_name TEXT NOT NULL,
                        to_id TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        text TEXT NOT NULL DEFAULT '',
                        audio_data TEXT NOT NULL DEFAULT '',
                        timestamp INTEGER NOT NULL
                    )
                    """
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_messages_thread_ts ON messages (thread_key, timestamp)"
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS email_otps (
                        email TEXT PRIMARY KEY,
                        otp_hash TEXT NOT NULL,
                        salt TEXT NOT NULL,
                        expires_at INTEGER NOT NULL,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        last_sent_at INTEGER NOT NULL,
                        sent_count INTEGER NOT NULL DEFAULT 1,
                        window_start INTEGER NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS app_config (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def _hydrate_user_row(self, row) -> Dict[str, Any]:
        (
            account_id,
            name,
            state,
            email,
            auth_provider,
            coins,
            free_voice,
            free_text,
            dq_json,
            db_json,
            last_spin_date,
            friends_json,
            inc_json,
            out_json,
            stats_json,
            created_at,
            updated_at,
        ) = row
        raw_stats = json.loads(stats_json) if stats_json else {}
        stats = _default_stats()
        if isinstance(raw_stats, dict):
            for k in stats:
                stats[k] = int(raw_stats.get(k, 0) or 0)
        return {
            "accountId": account_id,
            "name": name,
            "state": state or "All India",
            "email": email or "",
            "authProvider": auth_provider or "guest",
            "coins": int(coins),
            "freeVoiceLeft": int(free_voice),
            "freeTextLeft": int(free_text),
            "dailyQuota": json.loads(dq_json) if dq_json else {"date": _today_str(), "textsSent": 0, "voicesSent": 0},
            "dailyBonus": json.loads(db_json) if db_json else {"lastClaimDate": None, "streakDay": 0},
            "lastSpinDate": last_spin_date,
            "friends": json.loads(friends_json) if friends_json else [],
            "incomingRequests": json.loads(inc_json) if inc_json else [],
            "outgoingRequests": json.loads(out_json) if out_json else [],
            "stats": stats,
            "createdAt": int(created_at or 0),
            "updatedAt": int(updated_at or 0),
        }

    def load(self):
        with self._lock:
            self.users = {}
            self.messages = {}
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT account_id, name, state, email, auth_provider,
                           coins, free_voice_left, free_text_left,
                           daily_quota_json, daily_bonus_json, last_spin_date,
                           friends_json, incoming_requests_json, outgoing_requests_json,
                           COALESCE(stats_json, '{}'), created_at, updated_at
                    FROM users
                    """
                )
                for row in cur.fetchall():
                    u = self._hydrate_user_row(row)
                    self.users[u["accountId"]] = u

                cur.execute(
                    """
                    SELECT id, thread_key, from_id, from_name, to_id, kind, text, audio_data, timestamp
                    FROM messages
                    ORDER BY timestamp ASC
                    """
                )
                for row in cur.fetchall():
                    mid, tkey, from_id, from_name, to_id, kind, text, audio_data, ts = row
                    thread = self.messages.setdefault(tkey, [])
                    thread.append({
                        "id": mid,
                        "fromId": from_id,
                        "fromName": from_name,
                        "toId": to_id,
                        "kind": kind,
                        "text": text or "",
                        "audioData": audio_data or "",
                        "timestamp": int(ts),
                    })
                for tkey, thread in list(self.messages.items()):
                    if len(thread) > 50:
                        self.messages[tkey] = thread[-50:]
            finally:
                conn.close()

            # One-time migration from legacy store.json if DB has no users yet
            if not self.users and self.legacy_json_path and os.path.exists(self.legacy_json_path):
                try:
                    with open(self.legacy_json_path, "r", encoding="utf-8") as f:
                        raw = json.load(f)
                    raw_users = raw.get("users", {})
                    raw_msgs = raw.get("messages", {})
                    now = int(time.time())
                    for acc_id, u in raw_users.items():
                        u.setdefault("accountId", acc_id)
                        u.setdefault("email", "")
                        u.setdefault("authProvider", "guest")
                        u.setdefault("coins", INITIAL_COINS)
                        u.setdefault("freeVoiceLeft", INITIAL_FREE_VOICE)
                        u.setdefault("freeTextLeft", INITIAL_FREE_TEXT)
                        u.setdefault("dailyQuota", {"date": _today_str(), "textsSent": 0, "voicesSent": 0})
                        u.setdefault("dailyBonus", {"lastClaimDate": None, "streakDay": 0})
                        u.setdefault("lastSpinDate", None)
                        u.setdefault("friends", [])
                        u.setdefault("incomingRequests", [])
                        u.setdefault("outgoingRequests", [])
                        u.setdefault("stats", _default_stats())
                        u.setdefault("createdAt", now)
                        u.setdefault("updatedAt", now)
                        self.users[acc_id] = u
                    self.messages = raw_msgs if isinstance(raw_msgs, dict) else {}
                    if self.users or self.messages:
                        self.save()
                except Exception:
                    pass

    def save(self):
        with self._lock:
            now = int(time.time())
            conn = self._connect()
            try:
                cur = conn.cursor()
                for acc_id, u in self.users.items():
                    created_at = int(u.get("createdAt") or now)
                    u["createdAt"] = created_at
                    u["updatedAt"] = now
                    cur.execute(
                        self._sql(
                            """
                            INSERT INTO users (
                                account_id, name, state, email, auth_provider,
                                coins, free_voice_left, free_text_left,
                                daily_quota_json, daily_bonus_json, last_spin_date,
                                friends_json, incoming_requests_json, outgoing_requests_json,
                                stats_json, created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(account_id) DO UPDATE SET
                                name = excluded.name,
                                state = excluded.state,
                                email = excluded.email,
                                auth_provider = excluded.auth_provider,
                                coins = excluded.coins,
                                free_voice_left = excluded.free_voice_left,
                                free_text_left = excluded.free_text_left,
                                daily_quota_json = excluded.daily_quota_json,
                                daily_bonus_json = excluded.daily_bonus_json,
                                last_spin_date = excluded.last_spin_date,
                                friends_json = excluded.friends_json,
                                incoming_requests_json = excluded.incoming_requests_json,
                                outgoing_requests_json = excluded.outgoing_requests_json,
                                stats_json = excluded.stats_json,
                                updated_at = excluded.updated_at
                            """
                        ),
                        (
                            acc_id,
                            u["name"],
                            u.get("state", "All India"),
                            u.get("email", ""),
                            u.get("authProvider", "guest"),
                            int(u["coins"]),
                            int(u["freeVoiceLeft"]),
                            int(u["freeTextLeft"]),
                            json.dumps(u.get("dailyQuota", {})),
                            json.dumps(u.get("dailyBonus", {})),
                            u.get("lastSpinDate"),
                            json.dumps(u.get("friends", [])),
                            json.dumps(u.get("incomingRequests", [])),
                            json.dumps(u.get("outgoingRequests", [])),
                            json.dumps(u.get("stats", _default_stats())),
                            created_at,
                            now,
                        ),
                    )

                for tkey, thread in self.messages.items():
                    trimmed = thread[-50:]
                    self.messages[tkey] = trimmed
                    for m in trimmed:
                        cur.execute(
                            self._sql(
                                """
                                INSERT INTO messages (
                                    id, thread_key, from_id, from_name, to_id, kind, text, audio_data, timestamp
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(id) DO NOTHING
                                """
                            ),
                            (
                                m["id"],
                                tkey,
                                m["fromId"],
                                m["fromName"],
                                m["toId"],
                                m["kind"],
                                m.get("text", ""),
                                m.get("audioData", ""),
                                int(m["timestamp"]),
                            ),
                        )
                conn.commit()
            finally:
                conn.close()

    def get_or_create_auth_secret(self) -> str:
        env_secret = os.environ.get("AUTH_SECRET", "").strip()
        if env_secret:
            return env_secret
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(self._sql("SELECT value FROM app_config WHERE key = ?"), ("auth_secret",))
                row = cur.fetchone()
                if row and row[0]:
                    return str(row[0])
                secret = secrets.token_hex(32)
                cur.execute(
                    self._sql(
                        "INSERT INTO app_config (key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING"
                    ),
                    ("auth_secret", secret),
                )
                conn.commit()
                cur.execute(self._sql("SELECT value FROM app_config WHERE key = ?"), ("auth_secret",))
                row = cur.fetchone()
                return str(row[0]) if row else secret
            finally:
                conn.close()

    def _ensure_daily_quota(self, user: Dict[str, Any]):
        today = _today_str()
        dq = user.setdefault("dailyQuota", {"date": today, "textsSent": 0, "voicesSent": 0})
        if dq.get("date") != today:
            dq["date"] = today
            dq["textsSent"] = 0
            dq["voicesSent"] = 0

    def find_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        clean = (email or "").strip().lower()
        if not clean:
            return None
        for u in self.users.values():
            if (u.get("email") or "").strip().lower() == clean:
                return u
        return None

    def upsert_user(
        self,
        account_id: str,
        name: str,
        state: str = "All India",
        email: Optional[str] = None,
        auth_provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            now = int(time.time())
            if account_id not in self.users:
                self.users[account_id] = {
                    "accountId": account_id,
                    "name": name or "Player",
                    "state": state or "All India",
                    "email": (email or "").strip().lower(),
                    "authProvider": auth_provider or "guest",
                    "coins": INITIAL_COINS,
                    "freeVoiceLeft": INITIAL_FREE_VOICE,
                    "freeTextLeft": INITIAL_FREE_TEXT,
                    "friends": [],
                    "incomingRequests": [],
                    "outgoingRequests": [],
                    "dailyQuota": {"date": _today_str(), "textsSent": 0, "voicesSent": 0},
                    "dailyBonus": {"lastClaimDate": None, "streakDay": 0},
                    "lastSpinDate": None,
                    "stats": _default_stats(),
                    "createdAt": now,
                    "updatedAt": now,
                }
            else:
                u = self.users[account_id]
                if name:
                    u["name"] = name
                if state:
                    u["state"] = state
                if email:
                    u["email"] = email.strip().lower()
                if auth_provider and u.get("authProvider", "guest") == "guest":
                    u["authProvider"] = auth_provider
                elif auth_provider:
                    u["authProvider"] = auth_provider
                self._ensure_daily_quota(u)
            self.save()
            return self.get_profile_summary(account_id)

    def get_user(self, account_id: str) -> Optional[Dict[str, Any]]:
        u = self.users.get(account_id)
        if u:
            self._ensure_daily_quota(u)
        return u

    def get_profile_summary(self, account_id: str) -> Optional[Dict[str, Any]]:
        u = self.get_user(account_id)
        if not u:
            return None
        dq = u["dailyQuota"]
        rewards = self.get_rewards_status(account_id)
        stats = dict(_default_stats(), **(u.get("stats") or {}))
        matches = int(stats["matches"])
        wins = int(stats["wins"])
        stats["winRate"] = round((wins / matches) * 100) if matches > 0 else 0
        tier = compute_rank_tier(wins, int(u["coins"]))
        return {
            "accountId": u["accountId"],
            "name": u["name"],
            "state": u["state"],
            "email": u.get("email", ""),
            "authProvider": u.get("authProvider", "guest"),
            "coins": u["coins"],
            "freeVoiceLeft": u["freeVoiceLeft"],
            "freeTextLeft": u["freeTextLeft"],
            "dailyTextsLeft": max(0, DAILY_FRIEND_TEXT_LIMIT - dq["textsSent"]),
            "dailyVoicesLeft": max(0, DAILY_FRIEND_VOICE_LIMIT - dq["voicesSent"]),
            "dailyTextLimit": DAILY_FRIEND_TEXT_LIMIT,
            "dailyVoiceLimit": DAILY_FRIEND_VOICE_LIMIT,
            "canClaimDaily": rewards["canClaimDaily"],
            "canSpin": rewards["canSpin"],
            "rewards": rewards,
            "stats": stats,
            "rankTier": tier,
        }

    # ---------------- GLOBAL LEADERBOARD & STATS ---------------- #

    def record_match_result(
        self,
        account_id: str,
        rank: int,
        coins_earned: int = 0,
        captures: int = 0,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            u = self.get_user(account_id)
            if not u:
                return None
            stats = u.setdefault("stats", _default_stats())
            stats["matches"] = int(stats.get("matches", 0)) + 1
            stats["captures"] = int(stats.get("captures", 0)) + max(0, int(captures))
            stats["coinsWon"] = int(stats.get("coinsWon", 0)) + max(0, int(coins_earned))
            if rank == 1:
                stats["wins"] = int(stats.get("wins", 0)) + 1
                stats["podiums"] = int(stats.get("podiums", 0)) + 1
                stats["winStreak"] = int(stats.get("winStreak", 0)) + 1
                if stats["winStreak"] > int(stats.get("bestStreak", 0)):
                    stats["bestStreak"] = stats["winStreak"]
            else:
                if rank in (2, 3):
                    stats["podiums"] = int(stats.get("podiums", 0)) + 1
                stats["winStreak"] = 0
            self.save()
            return self.get_profile_summary(account_id)

    def get_global_leaderboard(
        self,
        limit: int = 20,
        current_account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        entries = []
        for acc_id, u in self.users.items():
            stats = u.get("stats") or _default_stats()
            wins = int(stats.get("wins", 0))
            matches = int(stats.get("matches", 0))
            captures = int(stats.get("captures", 0))
            best_streak = int(stats.get("bestStreak", 0))
            coins = int(u.get("coins", 0))
            win_rate = round((wins / matches) * 100) if matches > 0 else 0
            entries.append({
                "accountId": acc_id,
                "name": u["name"],
                "state": u.get("state", "All India"),
                "coins": coins,
                "wins": wins,
                "matches": matches,
                "winRate": win_rate,
                "captures": captures,
                "bestStreak": best_streak,
                "tier": compute_rank_tier(wins, coins),
            })

        entries.sort(
            key=lambda e: (-e["wins"], -e["coins"], -e["captures"], -e["bestStreak"], e["name"].lower())
        )

        my_rank = None
        for idx, entry in enumerate(entries, start=1):
            entry["position"] = idx
            if current_account_id and entry["accountId"] == current_account_id:
                my_rank = entry

        return {
            "leaderboard": entries[:limit],
            "myRank": my_rank,
            "totalPlayers": len(entries),
        }

    # ---------------- EMAIL OTP CHALLENGES ---------------- #

    def store_email_otp(
        self,
        email: str,
        otp_code: str,
        ttl_seconds: int = 600,
        cooldown_seconds: int = 30,
        window_seconds: int = 900,
        max_per_window: int = 5,
    ) -> Tuple[bool, str]:
        clean_email = (email or "").strip().lower()
        now = int(time.time())
        salt = secrets.token_hex(16)
        otp_hash = _hash_otp(clean_email, otp_code, salt)
        expires_at = now + ttl_seconds

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    self._sql("SELECT last_sent_at, sent_count, window_start FROM email_otps WHERE email = ?"),
                    (clean_email,),
                )
                row = cur.fetchone()
                sent_count = 1
                window_start = now
                if row:
                    last_sent_at, prev_count, prev_window = int(row[0]), int(row[1]), int(row[2])
                    if now - last_sent_at < cooldown_seconds:
                        wait_s = cooldown_seconds - (now - last_sent_at)
                        return False, f"Please wait {wait_s}s before requesting another OTP."
                    if now - prev_window < window_seconds:
                        if prev_count >= max_per_window:
                            return False, "Too many OTP requests. Please try again in a few minutes."
                        sent_count = prev_count + 1
                        window_start = prev_window

                cur.execute(
                    self._sql(
                        """
                        INSERT INTO email_otps (email, otp_hash, salt, expires_at, attempts, last_sent_at, sent_count, window_start)
                        VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                        ON CONFLICT(email) DO UPDATE SET
                            otp_hash = excluded.otp_hash,
                            salt = excluded.salt,
                            expires_at = excluded.expires_at,
                            attempts = 0,
                            last_sent_at = excluded.last_sent_at,
                            sent_count = excluded.sent_count,
                            window_start = excluded.window_start
                        """
                    ),
                    (clean_email, otp_hash, salt, expires_at, now, sent_count, window_start),
                )
                conn.commit()
                return True, "OTP stored"
            finally:
                conn.close()

    def verify_email_otp(self, email: str, otp_code: str, max_attempts: int = 5) -> Tuple[bool, str]:
        clean_email = (email or "").strip().lower()
        clean_otp = (otp_code or "").strip()
        now = int(time.time())

        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    self._sql("SELECT otp_hash, salt, expires_at, attempts FROM email_otps WHERE email = ?"),
                    (clean_email,),
                )
                row = cur.fetchone()
                if not row:
                    return False, "No active OTP found for this email. Please request a new code."

                stored_hash, salt, expires_at, attempts = row[0], row[1], int(row[2]), int(row[3])
                if now > expires_at:
                    cur.execute(self._sql("DELETE FROM email_otps WHERE email = ?"), (clean_email,))
                    conn.commit()
                    return False, "OTP code has expired. Please request a new code."

                if attempts >= max_attempts:
                    cur.execute(self._sql("DELETE FROM email_otps WHERE email = ?"), (clean_email,))
                    conn.commit()
                    return False, "Too many wrong attempts. Please request a new OTP."

                candidate_hash = _hash_otp(clean_email, clean_otp, salt)
                if not hmac.compare_digest(candidate_hash, stored_hash):
                    new_attempts = attempts + 1
                    if new_attempts >= max_attempts:
                        cur.execute(self._sql("DELETE FROM email_otps WHERE email = ?"), (clean_email,))
                        conn.commit()
                        return False, "Invalid OTP (max attempts reached). Please request a new code."
                    cur.execute(
                        self._sql("UPDATE email_otps SET attempts = ? WHERE email = ?"),
                        (new_attempts, clean_email),
                    )
                    conn.commit()
                    left = max_attempts - new_attempts
                    return False, f"Incorrect OTP code ({left} attempts left)."

                cur.execute(self._sql("DELETE FROM email_otps WHERE email = ?"), (clean_email,))
                conn.commit()
                return True, "Verified"
            finally:
                conn.close()

    # ---------------- DAILY LOGIN BONUS & LUCKY SPIN WHEEL ---------------- #

    def get_rewards_status(self, account_id: str) -> Dict[str, Any]:
        u = self.get_user(account_id)
        today = _today_str()
        yesterday = _yesterday_str()
        if not u:
            return {
                "canClaimDaily": False,
                "streakDay": 0,
                "nextDay": 1,
                "streakRewards": DAILY_STREAK_REWARDS,
                "canSpin": False,
                "spinSlices": SPIN_WHEEL_SLICES,
            }

        db = u.setdefault("dailyBonus", {"lastClaimDate": None, "streakDay": 0})
        last_claim = db.get("lastClaimDate")
        streak_day = int(db.get("streakDay") or 0)
        can_claim = last_claim != today

        if not can_claim:
            next_day = streak_day
        elif last_claim == yesterday and streak_day > 0:
            next_day = (streak_day % 7) + 1
        else:
            next_day = 1

        can_spin = u.get("lastSpinDate") != today
        return {
            "canClaimDaily": can_claim,
            "streakDay": streak_day,
            "nextDay": next_day,
            "streakRewards": DAILY_STREAK_REWARDS,
            "canSpin": can_spin,
            "spinSlices": SPIN_WHEEL_SLICES,
        }

    def claim_daily_bonus(self, account_id: str) -> Tuple[bool, str, int, Dict[str, Any]]:
        u = self.get_user(account_id)
        if not u:
            return False, "Please sign in to claim Daily Bonus!", 0, {}
        today = _today_str()
        yesterday = _yesterday_str()
        db = u.setdefault("dailyBonus", {"lastClaimDate": None, "streakDay": 0})
        if db.get("lastClaimDate") == today:
            return False, "Today's Daily Bonus already claimed! Come back tomorrow.", 0, self.get_profile_summary(account_id)

        prev_day = int(db.get("streakDay") or 0)
        new_day = (prev_day % 7) + 1 if (db.get("lastClaimDate") == yesterday and prev_day > 0) else 1
        reward = DAILY_STREAK_REWARDS[new_day - 1]
        db["lastClaimDate"] = today
        db["streakDay"] = new_day
        u["coins"] = int(u["coins"]) + reward
        self.save()
        return True, f"Day {new_day} Bonus claimed: +{reward} Coins!", reward, self.get_profile_summary(account_id)

    def spin_lucky_wheel(self, account_id: str) -> Tuple[bool, str, int, int, Dict[str, Any]]:
        u = self.get_user(account_id)
        if not u:
            return False, "Please sign in to spin the Lucky Wheel!", -1, 0, {}
        today = _today_str()
        if u.get("lastSpinDate") == today:
            return False, "Daily Free Spin already used! Come back tomorrow.", -1, 0, self.get_profile_summary(account_id)

        total_w = sum(SPIN_WHEEL_WEIGHTS)
        r = secrets.randbelow(total_w)
        upto = 0
        chosen_idx = 0
        for idx, w in enumerate(SPIN_WHEEL_WEIGHTS):
            upto += w
            if r < upto:
                chosen_idx = idx
                break

        prize = SPIN_WHEEL_SLICES[chosen_idx]
        u["lastSpinDate"] = today
        u["coins"] = int(u["coins"]) + prize
        self.save()
        return True, f"Lucky Spin won +{prize} Coins!", chosen_idx, prize, self.get_profile_summary(account_id)

    def adjust_coins(self, account_id: str, delta: int) -> int:
        u = self.get_user(account_id)
        if not u:
            return 0
        u["coins"] = max(0, int(u["coins"]) + int(delta))
        self.save()
        return u["coins"]

    def consume_ingame_voice(self, account_id: str, unlock_with_coins: bool = False) -> Tuple[bool, str, Dict[str, Any]]:
        u = self.get_user(account_id)
        if not u:
            return False, "Please sign in to use live voice chat.", {}

        if u["freeVoiceLeft"] > 0:
            u["freeVoiceLeft"] -= 1
            self.save()
            return True, f"Voice enabled ({u['freeVoiceLeft']} free left)", self.get_profile_summary(account_id)

        if unlock_with_coins:
            if u["coins"] >= VOICE_UNLOCK_COST:
                u["coins"] -= VOICE_UNLOCK_COST
                u["freeVoiceLeft"] += (VOICE_UNLOCK_SESSIONS - 1)
                self.save()
                return True, f"Unlocked {VOICE_UNLOCK_SESSIONS} voice sessions for {VOICE_UNLOCK_COST} coins!", self.get_profile_summary(account_id)
            return False, f"Not enough coins ({VOICE_UNLOCK_COST} needed). Watch an ad for +200 coins!", self.get_profile_summary(account_id)

        return False, "NEEDS_COIN_UNLOCK", self.get_profile_summary(account_id)

    def consume_ingame_text(self, account_id: str) -> Tuple[bool, str, Dict[str, Any]]:
        u = self.get_user(account_id)
        if not u:
            return True, "", {}

        if u["freeTextLeft"] > 0:
            u["freeTextLeft"] -= 1
            self.save()
            return True, "", self.get_profile_summary(account_id)

        if u["coins"] >= INGAME_TEXT_COST:
            u["coins"] -= INGAME_TEXT_COST
            self.save()
            return True, f"-{INGAME_TEXT_COST} coins", self.get_profile_summary(account_id)

        return False, f"Free text chats used! Need {INGAME_TEXT_COST} coins (or watch an ad).", self.get_profile_summary(account_id)

    # ---------------- FRIENDS SYSTEM ---------------- #

    def find_account_by_query(self, query: str, exclude_id: str) -> List[Dict[str, Any]]:
        q = query.strip().lower()
        results = []
        for acc_id, u in self.users.items():
            if acc_id == exclude_id:
                continue
            email_val = (u.get("email") or "").lower()
            if not q or q in acc_id.lower() or q in u["name"].lower() or (email_val and q in email_val):
                results.append({
                    "accountId": acc_id,
                    "name": u["name"],
                    "state": u["state"]
                })
        return results[:20]

    def send_friend_request(self, from_id: str, to_id: str) -> Tuple[bool, str]:
        if from_id == to_id:
            return False, "Cannot add yourself."
        sender = self.get_user(from_id)
        target = self.get_user(to_id)
        if not sender or not target:
            return False, "User account not found."
        if to_id in sender["friends"]:
            return False, "Already friends!"
        if to_id in sender["incomingRequests"]:
            return self.respond_friend_request(from_id, to_id, accept=True)
        if from_id in target["incomingRequests"]:
            return False, "Friend request already sent."

        target["incomingRequests"].append(from_id)
        sender["outgoingRequests"].append(to_id)
        self.save()
        return True, f"Friend request sent to {target['name']}!"

    def respond_friend_request(self, user_id: str, requester_id: str, accept: bool) -> Tuple[bool, str]:
        user = self.get_user(user_id)
        requester = self.get_user(requester_id)
        if not user or not requester:
            return False, "Account not found."

        if requester_id in user["incomingRequests"]:
            user["incomingRequests"].remove(requester_id)
        if user_id in requester["outgoingRequests"]:
            requester["outgoingRequests"].remove(user_id)

        if accept:
            if requester_id not in user["friends"]:
                user["friends"].append(requester_id)
            if user_id not in requester["friends"]:
                requester["friends"].append(user_id)
            self.save()
            return True, f"You and {requester['name']} are now friends!"

        self.save()
        return True, "Friend request declined."

    def get_friends_state(self, account_id: str, online_account_ids: set) -> Dict[str, Any]:
        u = self.get_user(account_id)
        if not u:
            return {"friends": [], "incomingRequests": [], "outgoingRequests": []}

        friends_list = []
        for fid in u["friends"]:
            fu = self.get_user(fid)
            if fu:
                thread_key = _make_thread_key(account_id, fid)
                thread = self.messages.get(thread_key, [])
                last_msg = thread[-1] if thread else None
                friends_list.append({
                    "accountId": fid,
                    "name": fu["name"],
                    "state": fu["state"],
                    "online": fid in online_account_ids,
                    "lastMessage": last_msg["text"] if last_msg and last_msg["kind"] == "text" else ("🎙️ Voice note" if last_msg else "")
                })

        incoming = []
        for rid in u["incomingRequests"]:
            ru = self.get_user(rid)
            if ru:
                incoming.append({"accountId": rid, "name": ru["name"], "state": ru["state"]})

        return {
            "friends": friends_list,
            "incomingRequests": incoming,
            "outgoingRequests": list(u["outgoingRequests"]),
            "quota": self.get_profile_summary(account_id)
        }

    # ---------------- FRIEND CHAT (20 TEXT / 5 VOICE PER DAY) ---------------- #

    def send_friend_message(
        self,
        from_id: str,
        to_id: str,
        kind: str,
        text: str = "",
        audio_data: str = ""
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        sender = self.get_user(from_id)
        target = self.get_user(to_id)
        if not sender or not target:
            return False, "User not found.", None
        if to_id not in sender["friends"]:
            return False, "You must be friends to send messages.", None

        self._ensure_daily_quota(sender)
        dq = sender["dailyQuota"]

        if kind == "text":
            clean_text = (text or "").strip()
            if not clean_text:
                return False, "Message cannot be empty.", None
            if len(clean_text) > 500:
                clean_text = clean_text[:500]
            if dq["textsSent"] >= DAILY_FRIEND_TEXT_LIMIT:
                return False, f"Daily limit reached! Max {DAILY_FRIEND_TEXT_LIMIT} text messages per day.", None
            dq["textsSent"] += 1
        elif kind == "voice":
            if not audio_data or len(audio_data) > 600_000:
                return False, "Invalid or too long voice clip (keep under 15 seconds).", None
            if dq["voicesSent"] >= DAILY_FRIEND_VOICE_LIMIT:
                return False, f"Daily limit reached! Max {DAILY_FRIEND_VOICE_LIMIT} voice notes per day.", None
            dq["voicesSent"] += 1
        else:
            return False, "Unsupported message type.", None

        msg = {
            "id": f"msg_{int(time.time() * 1000)}_{dq['textsSent']}_{dq['voicesSent']}",
            "fromId": from_id,
            "fromName": sender["name"],
            "toId": to_id,
            "kind": kind,
            "text": text.strip() if kind == "text" else "",
            "audioData": audio_data if kind == "voice" else "",
            "timestamp": int(time.time())
        }

        thread_key = _make_thread_key(from_id, to_id)
        thread = self.messages.setdefault(thread_key, [])
        thread.append(msg)
        if len(thread) > 50:
            self.messages[thread_key] = thread[-50:]

        self.save()
        return True, "Sent", msg

    def get_friend_messages(self, id1: str, id2: str) -> List[Dict[str, Any]]:
        thread_key = _make_thread_key(id1, id2)
        return list(self.messages.get(thread_key, []))

    # ---------------- GLOBAL OPEN LOBBY CHAT ---------------- #

    GLOBAL_CHAT_THREAD = "__GLOBAL_CHAT__"

    def add_global_chat_message(
        self,
        from_id: str,
        from_name: str,
        state: str,
        text: str,
        room_code: Optional[str] = None,
        pool: Optional[int] = None,
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        clean_text = (text or "").strip()
        if not clean_text:
            return False, "Message cannot be empty.", None
        if len(clean_text) > 220:
            clean_text = clean_text[:220]

        with self._lock:
            now_ms = int(time.time() * 1000)
            thread = self.messages.setdefault(self.GLOBAL_CHAT_THREAD, [])
            msg = {
                "id": f"gchat_{now_ms}_{len(thread)}",
                "fromId": from_id,
                "fromName": (from_name or "Player")[:24],
                "toId": room_code or "",
                "kind": "global",
                "text": clean_text,
                "audioData": json.dumps({"state": state or "All India", "pool": pool or 0}),
                "timestamp": int(time.time()),
            }
            thread.append(msg)
            if len(thread) > 50:
                self.messages[self.GLOBAL_CHAT_THREAD] = thread[-50:]
            self.save()
            return True, "Sent", self._format_global_chat_item(msg)

    @staticmethod
    def _format_global_chat_item(m: Dict[str, Any]) -> Dict[str, Any]:
        meta = {}
        try:
            if m.get("audioData", "").startswith("{"):
                meta = json.loads(m["audioData"])
        except Exception:
            meta = {}
        return {
            "id": m["id"],
            "fromId": m["fromId"],
            "fromName": m["fromName"],
            "state": meta.get("state", "All India"),
            "pool": meta.get("pool") or None,
            "roomCode": m.get("toId") or None,
            "text": m.get("text", ""),
            "timestamp": m.get("timestamp", 0),
        }

    def get_global_chat_messages(self, limit: int = 50) -> List[Dict[str, Any]]:
        thread = self.messages.get(self.GLOBAL_CHAT_THREAD, [])
        return [self._format_global_chat_item(m) for m in thread[-limit:]]

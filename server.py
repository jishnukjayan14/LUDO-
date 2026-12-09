"""
Indian Multiplayer Ludo Server
Tornado-based real-time WebSocket server with State Lobbies, Ready System,
Authoritative Ludo Game State Machine, and AI Bot Support.
"""
import os
import re
import json
import time
import secrets
import asyncio
import tornado.ioloop
import tornado.web
import tornado.websocket
from typing import Dict, List, Set, Any, Optional

from game_engine import LudoGame
from ai_bot import LudoBotAI
from store import DataStore
from auth_service import (
    load_env_file,
    get_auth_config,
    is_valid_email,
    issue_session_token,
    verify_session_token,
    verify_google_id_token,
    deliver_email_otp,
)

load_env_file()

PORT = int(os.environ.get("PORT", "8000"))
STATIC_PATH = os.path.join(os.path.dirname(__file__), "static")

# In-memory storage for active connections, lobbies, and games
connected_clients: Dict[str, "LudoSocketHandler"] = {}
lobbies: Dict[str, Dict[str, Any]] = {}
active_games: Dict[str, LudoGame] = {}
game_sockets: Dict[str, Set["LudoSocketHandler"]] = {}
active_account_games: Dict[str, str] = {}
store = DataStore()


def online_account_ids() -> Set[str]:
    return {c.account_id for c in connected_clients.values() if getattr(c, "account_id", None)}


def get_online_stats() -> Dict[str, int]:
    seen_accounts: Set[str] = set()
    guest_tabs = 0
    playing_count = 0
    waiting_lobbies = 0
    for c in list(connected_clients.values()):
        acc = getattr(c, "account_id", None)
        if acc:
            if acc in seen_accounts:
                continue
            seen_accounts.add(acc)
        else:
            guest_tabs += 1
        if getattr(c, "current_game_id", None):
            playing_count += 1
    for lob in list(lobbies.values()):
        if not lob.get("started") and len(lob.get("players", [])) > 0:
            waiting_lobbies += 1
    return {
        "onlineCount": len(seen_accounts) + guest_tabs,
        "playingCount": playing_count,
        "waitingLobbies": waiting_lobbies,
    }


def broadcast_online_stats():
    if not connected_clients:
        return
    payload = {"type": "ONLINE_STATS", **get_online_stats()}
    for c in list(connected_clients.values()):
        try:
            if hasattr(c, "send_json"):
                c.send_json(payload)
        except Exception:
            pass


def send_to_account(account_id: str, payload: Dict[str, Any]):
    for c in list(connected_clients.values()):
        if getattr(c, "account_id", None) == account_id:
            c.send_json(payload)


def settle_finished_players(game: LudoGame):
    if game.game_over:
        for p in game.players:
            if not p.is_bot and p.account_id:
                if active_account_games.get(p.account_id) == game.room_id:
                    active_account_games.pop(p.account_id, None)

    if game.room_id.startswith("guest_game_"):
        return

    synced_accounts: Set[str] = set()
    for p in game.players:
        if p.is_bot or not p.account_id:
            continue
        if p.coins_earned > 0 and not getattr(p, "_prize_paid", False):
            if p.rank > 0 and (p.has_won or game.game_over):
                p._prize_paid = True
                store.adjust_coins(p.account_id, p.coins_earned)
                synced_accounts.add(p.account_id)

        if game.game_over and not getattr(p, "_stats_recorded", False):
            p._stats_recorded = True
            store.record_match_result(
                p.account_id,
                rank=p.rank,
                coins_earned=p.coins_earned,
                captures=p.captures_count,
            )
            synced_accounts.add(p.account_id)

    for acc_id in synced_accounts:
        prof = store.get_profile_summary(acc_id)
        if prof:
            send_to_account(acc_id, {
                "type": "PROFILE_SYNC",
                "profile": prof,
            })

    if game.game_over:
        broadcast_online_stats()


def broadcast_game_state(game: LudoGame, roll_result=None, move_result=None, timeout_notice=None):
    settle_finished_players(game)
    sockets = game_sockets.get(game.room_id, set())
    payload = {
        "type": "GAME_UPDATE",
        "gameState": game.to_dict(),
        "rollResult": roll_result,
        "moveResult": move_result,
        "timeoutNotice": timeout_notice
    }
    for sock in list(sockets):
        sock.send_json(payload)


def schedule_bot_turn(game: LudoGame):
    if getattr(game, "_bot_turn_running", False):
        return
    game._bot_turn_running = True

    async def bot_play_coroutine():
        try:
            await asyncio.sleep(1.0)
            if game.game_over or not game.current_player.is_bot:
                return

            bot_id = game.current_player.player_id
            roll_res = game.roll_dice(bot_id)
            if "error" in roll_res:
                return
            broadcast_game_state(game, roll_result=roll_res)

            valid_tokens = roll_res.get("validTokens", [])
            dice_val = roll_res.get("dice", 0)

            if valid_tokens and not game.game_over:
                await asyncio.sleep(0.9)
                if game.game_over or game.current_player.player_id != bot_id:
                    return
                best_token = LudoBotAI.select_best_move(game, game.current_player, valid_tokens, dice_val)
                move_res = game.move_token(bot_id, best_token)
                if "error" not in move_res:
                    broadcast_game_state(game, move_result=move_res)
        finally:
            game._bot_turn_running = False
            if game.current_player.is_bot and not game.game_over:
                schedule_bot_turn(game)

    tornado.ioloop.IOLoop.current().spawn_callback(bot_play_coroutine)


def start_turn_watchdog(game: LudoGame):
    if getattr(game, "_watchdog_running", False):
        return
    game._watchdog_running = True

    async def watchdog_loop():
        try:
            while not game.game_over and game.room_id in active_games:
                await asyncio.sleep(1.0)
                if game.game_over or game.room_id not in active_games:
                    break
                if not game.current_player.is_bot and time.time() >= game.turn_deadline:
                    res = game.handle_turn_timeout(LudoBotAI.select_best_move)
                    if "error" in res:
                        continue
                    if res.get("kicked"):
                        kicked_pid = res["playerId"]
                        for sock in list(game_sockets.get(game.room_id, set())):
                            if sock.player_id == kicked_pid:
                                if sock.account_id and active_account_games.get(sock.account_id) == game.room_id:
                                    active_account_games.pop(sock.account_id, None)
                                sock._handle_voice_leave()
                                sock.current_game_id = None
                                game_sockets[game.room_id].discard(sock)
                                sock.send_json({
                                    "type": "KICKED_FROM_GAME",
                                    "reason": "Removed after missing 3 consecutive turns (60s each). Entry coins forfeited."
                                })
                        kicked_player = next((p for p in game.players if p.player_id == kicked_pid), None)
                        if kicked_player and kicked_player.account_id:
                            if active_account_games.get(kicked_player.account_id) == game.room_id:
                                active_account_games.pop(kicked_player.account_id, None)

                    notice = {
                        "kicked": bool(res.get("kicked")),
                        "timeoutAutoPlay": bool(res.get("timeoutAutoPlay")),
                        "playerName": res.get("playerName"),
                        "missedTurns": res.get("missedTurns"),
                        "reason": res.get("reason")
                    }
                    broadcast_game_state(
                        game,
                        roll_result=res.get("rollResult"),
                        move_result=res.get("moveResult"),
                        timeout_notice=notice
                    )
                    if game.current_player.is_bot and not game.game_over:
                        schedule_bot_turn(game)
        finally:
            game._watchdog_running = False

    tornado.ioloop.IOLoop.current().spawn_callback(watchdog_loop)


class LobbyManager:
    @staticmethod
    def get_or_create_lobby(state: str, pool: int, max_players: int = 4) -> Dict[str, Any]:
        lobby_key = f"{state.lower()}_{pool}_{max_players}"
        if lobby_key not in lobbies or lobbies[lobby_key].get("started", False):
            lobbies[lobby_key] = {
                "key": lobby_key,
                "state": state,
                "pool": pool,
                "max_players": max_players,
                "players": [],       # list of dicts: {id, name, state, isReady, socketId}
                "created_at": time.time(),
                "duration_seconds": 300, # 5 minutes wait window
                "started": False,
                "is_private": False,
                "room_code": None
            }
        return lobbies[lobby_key]

    @staticmethod
    def create_private_lobby(state: str, pool: int, max_players: int = 2, custom_code: Optional[str] = None) -> tuple:
        if custom_code:
            code = custom_code.strip().upper()
            if not (4 <= len(code) <= 8) or not code.isalnum():
                return None, "Room code/password must be 4 to 8 letters or numbers."
            lobby_key = f"private_{code}"
            existing = lobbies.get(lobby_key)
            if existing and not existing.get("started"):
                return None, f"Room code '{code}' is already active! Use Join Room or pick another code."
        else:
            code = None
            for _ in range(20):
                cand = str(secrets.randbelow(900000) + 100000)
                if f"private_{cand}" not in lobbies:
                    code = cand
                    break
            if not code:
                return None, "Could not allocate private room code. Try again."

        lobby_key = f"private_{code}"
        lobbies[lobby_key] = {
            "key": lobby_key,
            "state": state or "Private",
            "pool": pool,
            "max_players": max_players,
            "players": [],
            "created_at": time.time(),
            "duration_seconds": 300,
            "started": False,
            "is_private": True,
            "room_code": code
        }
        return lobbies[lobby_key], None


class LudoSocketHandler(tornado.websocket.WebSocketHandler):
    def check_origin(self, origin):
        return True

    def open(self):
        self.player_id = f"user_{id(self)}"
        self.account_id: Optional[str] = None
        self.player_name = "Player"
        self.state_region = "All India"
        self.current_room_key: Optional[str] = None
        self.current_game_id: Optional[str] = None
        self.voice_active = False
        self._last_global_chat_ts = 0.0
        connected_clients[self.player_id] = self

        self.send_json({
            "type": "CONNECTED",
            "playerId": self.player_id,
            "serverVersion": 4,
            "onlineStats": get_online_stats(),
            "globalChat": store.get_global_chat_messages(50),
        })
        broadcast_online_stats()

    def on_message(self, message):
        try:
            data = json.loads(message)
        except Exception:
            return

        msg_type = data.get("type")

        if msg_type == "SET_PROFILE":
            requested_name = data.get("name", self.player_name)
            requested_state = data.get("state", self.state_region)
            acc_id = data.get("accountId")
            session_token = data.get("sessionToken")

            verified_acc_id = None
            if session_token:
                payload = verify_session_token(session_token, store.get_or_create_auth_secret())
                if not payload:
                    self.send_json({"type": "SESSION_EXPIRED", "message": "Session expired. Please sign in again."})
                    return
                verified_acc_id = payload["sub"]
                acc_id = verified_acc_id

            if acc_id:
                existing = store.get_user(acc_id)
                if existing and existing.get("authProvider") in ("google", "email") and verified_acc_id != acc_id:
                    self.send_json({"type": "SESSION_EXPIRED", "message": "Please sign in to verify your account."})
                    return
                self.player_name = requested_name
                self.state_region = requested_state
                self.account_id = acc_id
                profile = store.upsert_user(acc_id, self.player_name, self.state_region)
                self.send_json({"type": "PROFILE_SYNC", "profile": profile})
                self._send_friends_state()
                self._try_reconnect_active_game(acc_id)
                broadcast_online_stats()

        elif msg_type == "LOGOUT_ACCOUNT":
            self.account_id = None
            broadcast_online_stats()

        elif msg_type == "GET_REWARDS_STATUS":
            if self.account_id:
                self.send_json({"type": "REWARDS_STATUS", "rewards": store.get_rewards_status(self.account_id)})

        elif msg_type == "GET_LEADERBOARD":
            self.send_json({
                "type": "LEADERBOARD_DATA",
                **store.get_global_leaderboard(20, self.account_id),
            })

        elif msg_type == "GET_GLOBAL_CHAT":
            self.send_json({
                "type": "GLOBAL_CHAT_HISTORY",
                "messages": store.get_global_chat_messages(50),
            })

        elif msg_type == "SEND_GLOBAL_CHAT":
            now = time.time()
            last_ts = getattr(self, "_last_global_chat_ts", 0.0)
            if now - last_ts < 1.5:
                self.send_json({"type": "TOAST_ERROR", "message": "Please wait a moment before sending another message."})
                return

            raw_text = (data.get("text") or "").strip()
            share_room = bool(data.get("shareCurrentRoom"))
            room_code = None
            pool = None
            if share_room and self.current_room_key and self.current_room_key in lobbies:
                lob = lobbies[self.current_room_key]
                pool = lob.get("pool")
                if lob.get("is_private") and lob.get("room_code"):
                    room_code = lob["room_code"]

            sender_id = self.account_id or self.player_id
            sender_name = self.player_name if (self.account_id or self.player_name != "Player") else f"Guest {self.player_id[-4:]}"
            ok, err, formatted = store.add_global_chat_message(
                sender_id,
                sender_name,
                self.state_region,
                raw_text,
                room_code=room_code,
                pool=pool,
            )
            if not ok or not formatted:
                self.send_json({"type": "TOAST_ERROR", "message": err or "Could not send message."})
                return

            self._last_global_chat_ts = now
            payload = {"type": "GLOBAL_CHAT_MESSAGE", "message": formatted}
            for c in list(connected_clients.values()):
                try:
                    if hasattr(c, "send_json"):
                        c.send_json(payload)
                except Exception:
                    pass

        elif msg_type == "CLAIM_DAILY_BONUS":
            if not self.account_id:
                self.send_json({"type": "TOAST_ERROR", "message": "Please sign in to claim your Daily Login Bonus!"})
            else:
                ok, msg, reward, profile = store.claim_daily_bonus(self.account_id)
                if not ok:
                    self.send_json({"type": "TOAST_ERROR", "message": msg})
                else:
                    self.send_json({"type": "DAILY_BONUS_CLAIMED", "message": msg, "reward": reward, "profile": profile})
                self.send_json({"type": "PROFILE_SYNC", "profile": profile})

        elif msg_type == "SPIN_LUCKY_WHEEL":
            if not self.account_id:
                self.send_json({"type": "TOAST_ERROR", "message": "Please sign in to spin the Lucky Wheel!"})
            else:
                ok, msg, slice_idx, prize, profile = store.spin_lucky_wheel(self.account_id)
                if not ok:
                    self.send_json({"type": "TOAST_ERROR", "message": msg})
                    self.send_json({"type": "PROFILE_SYNC", "profile": profile})
                else:
                    self.send_json({
                        "type": "SPIN_RESULT",
                        "message": msg,
                        "sliceIndex": slice_idx,
                        "prize": prize,
                        "profile": profile
                    })

        elif msg_type == "CLAIM_AD_REWARD":
            if self.account_id:
                store.adjust_coins(self.account_id, 200)
                self.send_json({"type": "PROFILE_SYNC", "profile": store.get_profile_summary(self.account_id)})

        elif msg_type == "START_GUEST_GAME":
            # Instant Single-Player vs AI Bots
            mode = data.get("playerCount", 4) # 2 or 4 players
            pool = data.get("pool", 100)
            self._start_guest_game(mode, pool)

        elif msg_type == "JOIN_STATE_LOBBY":
            # State-wise Multiplayer Lobby
            state = data.get("state", "All India")
            pool = int(data.get("pool", 100))
            max_players = int(data.get("maxPlayers", 4))
            self._join_state_lobby(state, pool, max_players)

        elif msg_type == "CREATE_PRIVATE_ROOM":
            pool = int(data.get("pool", 100))
            max_players = int(data.get("maxPlayers", 2))
            custom_code = data.get("roomCode") or None
            self._create_and_join_private_room(pool, max_players, custom_code)

        elif msg_type == "JOIN_PRIVATE_ROOM":
            code = str(data.get("roomCode", "")).strip().upper()
            self._join_private_room(code)

        elif msg_type == "INVITE_FRIEND_TO_GAME":
            self._invite_friend_to_game(
                data.get("friendAccountId", ""),
                int(data.get("pool", 100)),
                int(data.get("maxPlayers", 2))
            )

        elif msg_type == "DECLINE_GAME_INVITE":
            self._decline_game_invite(data.get("fromAccountId", ""))

        elif msg_type == "TOGGLE_READY":
            self._toggle_ready(data.get("ready", True))

        elif msg_type == "START_LOBBY_NOW":
            # User forces start with available players + bot fill
            self._start_lobby_game(fill_bots=True)

        elif msg_type == "LEAVE_LOBBY":
            self._leave_current_lobby()

        elif msg_type == "LEAVE_GAME":
            self._exit_game_voluntarily()

        elif msg_type == "ROLL_DICE":
            self._handle_roll_dice()

        elif msg_type == "MOVE_TOKEN":
            token_id = int(data.get("tokenId", -1))
            self._handle_move_token(token_id)

        elif msg_type == "SEND_CHAT":
            self._handle_chat(data.get("message", ""), data.get("preset", False))

        elif msg_type == "VOICE_JOIN_REQUEST":
            self._handle_voice_join(bool(data.get("unlockWithCoins", False)))

        elif msg_type == "VOICE_LEAVE":
            self._handle_voice_leave()

        elif msg_type == "VOICE_SIGNAL":
            self._handle_voice_signal(data.get("targetId"), data.get("signal"))

        elif msg_type == "VOICE_SPEAKING":
            self._handle_voice_speaking(bool(data.get("speaking", False)))

        elif msg_type == "VOICE_ACTION":
            self._handle_voice_speaking(True)

        elif msg_type == "GET_FRIENDS":
            self._send_friends_state()

        elif msg_type == "SEARCH_USERS":
            self._handle_search_users(data.get("query", ""))

        elif msg_type == "SEND_FRIEND_REQUEST":
            self._handle_send_friend_request(data.get("targetId", ""))

        elif msg_type == "RESPOND_FRIEND_REQUEST":
            self._handle_respond_friend_request(data.get("requesterId", ""), bool(data.get("accept", False)))

        elif msg_type == "GET_FRIEND_MESSAGES":
            self._handle_get_friend_messages(data.get("friendId", ""))

        elif msg_type == "SEND_FRIEND_MESSAGE":
            self._handle_send_friend_message(
                data.get("friendId", ""),
                data.get("kind", "text"),
                data.get("text", ""),
                data.get("audioData", "")
            )

    def _start_guest_game(self, player_count: int, pool: int):
        self._leave_current_game()
        game_id = f"guest_game_{id(self)}_{int(time.time() * 1000)}"
        players_data = [
            {
                "id": self.player_id,
                "account_id": self.account_id or self.player_id,
                "name": f"{self.player_name} (You)",
                "is_bot": False,
                "state": self.state_region
            }
        ]

        bot_names = {
            "All India": ["Bharat Champ", "Royal Striker", "Desi Master", "Metro Gamer"],
            "Kerala": ["Kochi King", "Cochin Star", "Calicut Tiger", "Malabar Pro"],
            "Tamil Nadu": ["Chennai Super", "Madurai Veeran", "Kovai King", "Tamil Titan"],
            "Karnataka": ["Bangalore Bull", "Mysore Warrior", "Hubli Pro", "Deccan Knight"],
            "Maharashtra": ["Mumbai Racer", "Pune Warrior", "Maratha Star", "Nagpur Tiger"],
            "Delhi NCR": ["Delhi Sultan", "Capital King", "Yamuna Star", "NCR Legend"],
            "Punjab": ["Punjab Lion", "Sher-e-Punjab", "Amritsar Pro", "Doaba Champ"]
        }
        names = bot_names.get(self.state_region, bot_names["All India"])

        needed_bots = player_count - 1
        for i in range(needed_bots):
            bot_name = names[i % len(names)] + " (AI)"
            players_data.append({
                "id": f"bot_{i}_{id(self)}",
                "name": bot_name,
                "is_bot": True,
                "state": self.state_region
            })

        game = LudoGame(room_id=game_id, players_data=players_data, pool_amount=pool)
        active_games[game_id] = game
        self.current_game_id = game_id
        game_sockets[game_id] = {self}
        start_turn_watchdog(game)

        self.send_json({
            "type": "GAME_STARTED",
            "gameId": game_id,
            "gameState": game.to_dict()
        })

    def _join_state_lobby(self, state: str, pool: int, max_players: int):
        self._leave_current_lobby()
        lobby = LobbyManager.get_or_create_lobby(state, pool, max_players)
        self._append_self_to_lobby(lobby)

    def _create_and_join_private_room(self, pool: int, max_players: int, custom_code: Optional[str] = None):
        entry_fee = pool // max(1, max_players)
        if self.account_id:
            u = store.get_user(self.account_id)
            if u and u["coins"] < entry_fee:
                self.send_json({"type": "TOAST_ERROR", "message": f"You need at least {entry_fee} coins to enter this room! Watch an ad to get free coins."})
                return

        lobby, err = LobbyManager.create_private_lobby("Friends Room", pool, max_players, custom_code)
        if err or not lobby:
            self.send_json({"type": "TOAST_ERROR", "message": err or "Could not create room."})
            return

        self._leave_current_lobby()
        self._append_self_to_lobby(lobby)

    def _join_private_room(self, code: str):
        if not code:
            self.send_json({"type": "TOAST_ERROR", "message": "Please enter a valid Room Code."})
            return
        lobby_key = f"private_{code}"
        lobby = lobbies.get(lobby_key)
        if not lobby or lobby.get("started"):
            self.send_json({"type": "TOAST_ERROR", "message": f"Private room '{code}' not found or already started."})
            return
        if len(lobby["players"]) >= lobby["max_players"]:
            self.send_json({"type": "TOAST_ERROR", "message": "This private room is already full."})
            return
        entry_fee = lobby["pool"] // max(1, lobby["max_players"])
        if self.account_id:
            u = store.get_user(self.account_id)
            if u and u["coins"] < entry_fee:
                self.send_json({"type": "TOAST_ERROR", "message": f"You need at least {entry_fee} coins to join this room! Watch an ad to get free coins."})
                return

        self._leave_current_lobby()
        self._append_self_to_lobby(lobby)

    def _append_self_to_lobby(self, lobby: Dict[str, Any]):
        self.current_room_key = lobby["key"]
        player_entry = {
            "id": self.player_id,
            "accountId": self.account_id or self.player_id,
            "name": self.player_name,
            "state": self.state_region,
            "isReady": False,
            "socketId": self.player_id
        }
        lobby["players"].append(player_entry)
        self._broadcast_lobby(lobby)

    def _invite_friend_to_game(self, friend_account_id: str, pool: int = 100, max_players: int = 2):
        if not self.account_id:
            self.send_json({"type": "TOAST_ERROR", "message": "Please sign in to invite friends!"})
            return
        user = store.get_user(self.account_id)
        if not user or friend_account_id not in user.get("friends", []):
            self.send_json({"type": "TOAST_ERROR", "message": "You can only invite accepted friends."})
            return
        if friend_account_id not in online_account_ids():
            self.send_json({"type": "TOAST_ERROR", "message": "Your friend is currently offline."})
            return

        # Reuse current private lobby if already inside one; otherwise create a new 2-player private lobby
        lobby = None
        if self.current_room_key and self.current_room_key in lobbies:
            existing = lobbies[self.current_room_key]
            if existing.get("is_private") and not existing.get("started") and len(existing["players"]) < existing["max_players"]:
                lobby = existing

        if not lobby:
            self._leave_current_lobby()
            lobby, err = LobbyManager.create_private_lobby("Friends Room", pool, max_players)
            if err or not lobby:
                self.send_json({"type": "TOAST_ERROR", "message": err or "Could not create room."})
                return
            self._append_self_to_lobby(lobby)

        send_to_account(friend_account_id, {
            "type": "GAME_INVITE_RECEIVED",
            "fromAccountId": self.account_id,
            "fromName": self.player_name,
            "roomCode": lobby["room_code"],
            "pool": lobby["pool"],
            "maxPlayers": lobby["max_players"]
        })
        self.send_json({"type": "ACTION_NOTICE", "message": f"🎮 Game invite sent! Room Code: {lobby['room_code']}"})

    def _decline_game_invite(self, from_account_id: str):
        if from_account_id:
            send_to_account(from_account_id, {
                "type": "ACTION_NOTICE",
                "message": f"❌ {self.player_name} declined your game invite."
            })

    def _toggle_ready(self, is_ready: bool):
        if not self.current_room_key or self.current_room_key not in lobbies:
            return
        lobby = lobbies[self.current_room_key]
        for p in lobby["players"]:
            if p["id"] == self.player_id:
                p["isReady"] = is_ready
                break

        self._broadcast_lobby(lobby)

        # Check if all players in lobby are ready and we have >= 2 players
        all_ready = len(lobby["players"]) >= 2 and all(p["isReady"] for p in lobby["players"])
        if all_ready and len(lobby["players"]) == lobby["max_players"]:
            self._start_lobby_game(fill_bots=False)

    def _start_lobby_game(self, fill_bots: bool = False):
        if not self.current_room_key or self.current_room_key not in lobbies:
            return
        lobby = lobbies[self.current_room_key]
        if lobby.get("started"):
            return

        lobby["started"] = True
        game_id = f"mp_game_{lobby['key']}_{int(time.time())}"

        players_data = []
        for p in lobby["players"]:
            players_data.append({
                "id": p["id"],
                "account_id": p.get("accountId", p["id"]),
                "name": p["name"],
                "is_bot": False,
                "state": p["state"]
            })

        # Fill with AI bots if needed
        needed = lobby["max_players"] - len(players_data)
        if fill_bots and needed > 0:
            for i in range(needed):
                players_data.append({
                    "id": f"bot_fill_{i}_{int(time.time())}",
                    "name": f"{lobby['state']} Bot {i+1} (AI)",
                    "is_bot": True,
                    "state": lobby["state"]
                })

        game = LudoGame(room_id=game_id, players_data=players_data, pool_amount=lobby["pool"])
        active_games[game_id] = game
        game_sockets[game_id] = set()
        start_turn_watchdog(game)

        entry_fee = lobby["pool"] // max(1, len(players_data))
        for p in lobby["players"]:
            client = connected_clients.get(p["id"])
            if client:
                client._exit_game_voluntarily()
                client.current_room_key = None
                client.current_game_id = game_id
                game_sockets[game_id].add(client)
                if client.account_id:
                    active_account_games[client.account_id] = game_id
                if client.account_id and entry_fee > 0:
                    store.adjust_coins(client.account_id, -entry_fee)
                    client.send_json({"type": "PROFILE_SYNC", "profile": store.get_profile_summary(client.account_id)})
                client.send_json({
                    "type": "GAME_STARTED",
                    "gameId": game_id,
                    "gameState": game.to_dict()
                })

        # Remove lobby
        del lobbies[lobby["key"]]
        broadcast_online_stats()

    def _leave_current_lobby(self):
        changed = False
        if self.current_room_key and self.current_room_key in lobbies:
            lobby = lobbies[self.current_room_key]
            lobby["players"] = [p for p in lobby["players"] if p["id"] != self.player_id]
            if not lobby["players"]:
                del lobbies[self.current_room_key]
                changed = True
            else:
                self._broadcast_lobby(lobby)
        self.current_room_key = None
        if changed:
            broadcast_online_stats()

    def _broadcast_lobby(self, lobby: Dict[str, Any]):
        remaining_time = max(0, int(lobby["duration_seconds"] - (time.time() - lobby["created_at"])))
        payload = {
            "type": "LOBBY_UPDATE",
            "lobby": {
                "key": lobby["key"],
                "state": lobby["state"],
                "pool": lobby["pool"],
                "maxPlayers": lobby["max_players"],
                "players": lobby["players"],
                "remainingSeconds": remaining_time,
                "allReady": len(lobby["players"]) >= 2 and all(p["isReady"] for p in lobby["players"]),
                "isPrivate": lobby.get("is_private", False),
                "roomCode": lobby.get("room_code"),
            }
        }
        for p in lobby["players"]:
            client = connected_clients.get(p["id"])
            if client:
                client.send_json(payload)
        broadcast_online_stats()

    def _handle_roll_dice(self):
        if not self.current_game_id or self.current_game_id not in active_games:
            return
        game = active_games[self.current_game_id]
        result = game.roll_dice(self.player_id)
        if "error" in result:
            return

        valid_tokens = result.get("validTokens", [])
        if len(valid_tokens) == 1 and not game.game_over and not game.current_player.is_bot:
            result["autoMove"] = True
            result["autoMoveTokenId"] = valid_tokens[0]
            self._broadcast_game_update(game, roll_result=result)
            self._schedule_auto_move(game, self.player_id, valid_tokens[0])
            return

        self._broadcast_game_update(game, roll_result=result)

        # If auto passed or turn shifted to a bot, schedule bot turn
        if game.current_player.is_bot and not game.game_over:
            self._schedule_bot_turn(game)

    def _schedule_auto_move(self, game: LudoGame, player_id: str, token_id: int):
        async def auto_move_coroutine():
            await asyncio.sleep(0.55)
            if game.game_over or not game.has_rolled:
                return
            if game.current_player.player_id != player_id:
                return
            move_res = game.move_token(player_id, token_id)
            if "error" in move_res:
                return
            self._broadcast_game_update(game, move_result=move_res)
            if game.current_player.is_bot and not game.game_over:
                self._schedule_bot_turn(game)

        tornado.ioloop.IOLoop.current().spawn_callback(auto_move_coroutine)

    def _handle_move_token(self, token_id: int):
        if not self.current_game_id or self.current_game_id not in active_games:
            return
        game = active_games[self.current_game_id]
        result = game.move_token(self.player_id, token_id)
        if "error" in result:
            return
        self._broadcast_game_update(game, move_result=result)

        # If it's a bot's turn now, schedule bot play
        if game.current_player.is_bot and not game.game_over:
            self._schedule_bot_turn(game)

    def _schedule_bot_turn(self, game: LudoGame):
        schedule_bot_turn(game)

    def _settle_finished_players(self, game: LudoGame):
        settle_finished_players(game)

    def _broadcast_game_update(self, game: LudoGame, roll_result=None, move_result=None, timeout_notice=None):
        broadcast_game_state(game, roll_result=roll_result, move_result=move_result, timeout_notice=timeout_notice)

    def _handle_chat(self, text: str, preset: bool):
        if not self.current_game_id:
            return
        clean_text = (text or "").strip()
        if not clean_text:
            return
        if len(clean_text) > 200:
            clean_text = clean_text[:200]

        if not preset and self.account_id:
            ok, err_msg, profile = store.consume_ingame_text(self.account_id)
            if not ok:
                self.send_json({"type": "TOAST_ERROR", "message": err_msg})
                return
            self.send_json({"type": "PROFILE_SYNC", "profile": profile})

        sender_color = "red"
        game = active_games.get(self.current_game_id)
        if game:
            for p in game.players:
                if p.player_id == self.player_id:
                    sender_color = p.color_name
                    break

        sockets = game_sockets.get(self.current_game_id, set())
        payload = {
            "type": "CHAT_MESSAGE",
            "sender": self.player_name,
            "senderId": self.player_id,
            "color": sender_color,
            "text": clean_text,
            "isPreset": preset,
            "timestamp": int(time.time())
        }
        for sock in list(sockets):
            sock.send_json(payload)

    def _handle_voice_join(self, unlock_with_coins: bool = False):
        if not self.current_game_id:
            return
        if not self.account_id:
            # Allow Guest Mode preview if single player, or prompt login for multiplayer
            self.send_json({
                "type": "VOICE_ACCESS_DENIED",
                "reason": "Sign in to use live multiplayer Voice Chat!",
                "requiresLogin": True
            })
            return

        if not self.voice_active:
            ok, msg, profile = store.consume_ingame_voice(self.account_id, unlock_with_coins=unlock_with_coins)
            if not ok:
                self.send_json({
                    "type": "VOICE_ACCESS_DENIED",
                    "reason": msg,
                    "profile": profile
                })
                return
            self.voice_active = True
            self.send_json({"type": "PROFILE_SYNC", "profile": profile})
        else:
            msg = "Voice already active"
            profile = store.get_profile_summary(self.account_id)

        sockets = game_sockets.get(self.current_game_id, set())
        active_peers = []
        for sock in list(sockets):
            if sock.player_id != self.player_id and sock.voice_active:
                active_peers.append({"peerId": sock.player_id, "peerName": sock.player_name})
                sock.send_json({
                    "type": "VOICE_PEER_JOINED",
                    "peerId": self.player_id,
                    "peerName": self.player_name
                })

        self.send_json({
            "type": "VOICE_AUTHORIZED",
            "message": msg,
            "profile": profile,
            "peers": active_peers
        })

    def _handle_voice_leave(self):
        if not self.voice_active:
            return
        self.voice_active = False
        if not self.current_game_id:
            return
        sockets = game_sockets.get(self.current_game_id, set())
        for sock in list(sockets):
            if sock.player_id != self.player_id:
                sock.send_json({
                    "type": "VOICE_PEER_LEFT",
                    "peerId": self.player_id
                })

    def _handle_voice_signal(self, target_id: Optional[str], signal: Any):
        if not self.current_game_id or not target_id or not signal:
            return
        sockets = game_sockets.get(self.current_game_id, set())
        for sock in list(sockets):
            if sock.player_id == target_id:
                sock.send_json({
                    "type": "VOICE_SIGNAL",
                    "fromId": self.player_id,
                    "fromName": self.player_name,
                    "signal": signal
                })
                break

    def _handle_voice_speaking(self, speaking: bool):
        if not self.current_game_id:
            return
        sockets = game_sockets.get(self.current_game_id, set())
        payload = {
            "type": "VOICE_STATUS",
            "sender": self.player_name,
            "senderId": self.player_id,
            "speaking": speaking
        }
        for sock in list(sockets):
            sock.send_json(payload)

    # ---------------- FRIENDS & DIRECT CHAT ---------------- #

    def _send_friends_state(self, target_account_id: Optional[str] = None):
        acc_id = target_account_id or self.account_id
        if not acc_id:
            self.send_json({
                "type": "FRIENDS_STATE",
                "friends": [],
                "incomingRequests": [],
                "outgoingRequests": [],
                "onlineUsers": []
            })
            return
        online_ids = online_account_ids()
        state = store.get_friends_state(acc_id, online_ids)
        online_users = []
        seen = set()
        for c in connected_clients.values():
            if c.account_id and c.account_id != acc_id and c.account_id not in seen:
                seen.add(c.account_id)
                online_users.append({
                    "accountId": c.account_id,
                    "name": c.player_name,
                    "state": c.state_region
                })
        payload = {"type": "FRIENDS_STATE", **state, "onlineUsers": online_users}
        if target_account_id:
            send_to_account(target_account_id, payload)
        else:
            self.send_json(payload)

    def _handle_search_users(self, query: str):
        if not self.account_id:
            self.send_json({"type": "USER_SEARCH_RESULTS", "users": []})
            return
        users = store.find_account_by_query(query, self.account_id)
        self.send_json({"type": "USER_SEARCH_RESULTS", "users": users})

    def _handle_send_friend_request(self, target_id: str):
        if not self.account_id:
            self.send_json({"type": "TOAST_ERROR", "message": "Please sign in to add friends!"})
            return
        # Resolve socket player_id -> account_id if needed
        resolved_target = target_id
        if resolved_target not in store.users and resolved_target in connected_clients:
            acc = getattr(connected_clients[resolved_target], "account_id", None)
            if acc:
                resolved_target = acc

        ok, msg = store.send_friend_request(self.account_id, resolved_target)
        if not ok:
            self.send_json({"type": "TOAST_ERROR", "message": msg})
            return
        self.send_json({"type": "ACTION_NOTICE", "message": msg})
        self._send_friends_state()
        self._send_friends_state(resolved_target)
        send_to_account(resolved_target, {
            "type": "FRIEND_REQUEST_RECEIVED",
            "fromId": self.account_id,
            "fromName": self.player_name,
            "fromState": self.state_region
        })

    def _handle_respond_friend_request(self, requester_id: str, accept: bool):
        if not self.account_id:
            return
        ok, msg = store.respond_friend_request(self.account_id, requester_id, accept)
        self.send_json({"type": "ACTION_NOTICE", "message": msg})
        self._send_friends_state()
        self._send_friends_state(requester_id)
        if accept:
            send_to_account(requester_id, {"type": "ACTION_NOTICE", "message": f"🤝 {self.player_name} accepted your friend request!"})

    def _handle_get_friend_messages(self, friend_id: str):
        if not self.account_id or not friend_id:
            return
        msgs = store.get_friend_messages(self.account_id, friend_id)
        self.send_json({
            "type": "FRIEND_MESSAGES",
            "friendId": friend_id,
            "messages": msgs
        })

    def _handle_send_friend_message(self, friend_id: str, kind: str, text: str, audio_data: str):
        if not self.account_id:
            self.send_json({"type": "TOAST_ERROR", "message": "Please sign in to chat with friends."})
            return
        ok, err_or_ok, msg = store.send_friend_message(self.account_id, friend_id, kind, text, audio_data)
        if not ok or not msg:
            self.send_json({"type": "TOAST_ERROR", "message": err_or_ok})
            self.send_json({"type": "PROFILE_SYNC", "profile": store.get_profile_summary(self.account_id)})
            return

        self.send_json({"type": "PROFILE_SYNC", "profile": store.get_profile_summary(self.account_id)})
        self.send_json({"type": "FRIEND_MESSAGE_RECEIVED", "friendId": friend_id, "message": msg})
        self._send_friends_state()
        send_to_account(friend_id, {"type": "FRIEND_MESSAGE_RECEIVED", "friendId": self.account_id, "message": msg})
        self._send_friends_state(friend_id)

    def send_json(self, data: Dict[str, Any]):
        try:
            self.write_message(json.dumps(data))
        except Exception:
            pass

    def _try_reconnect_active_game(self, acc_id: str):
        game_id = active_account_games.get(acc_id)
        if not game_id:
            return
        game = active_games.get(game_id)
        if not game or game.game_over:
            active_account_games.pop(acc_id, None)
            return

        rebound = game.rebind_player_socket(acc_id, self.player_id)
        if not rebound:
            active_account_games.pop(acc_id, None)
            return

        self.current_game_id = game_id
        game_sockets.setdefault(game_id, set()).add(self)
        game.logs.append(f"🔄 {rebound.name} reconnected!")
        self.send_json({
            "type": "GAME_RECONNECTED",
            "gameId": game_id,
            "gameState": game.to_dict()
        })
        broadcast_game_state(game, timeout_notice={
            "reconnected": True,
            "playerName": rebound.name
        })

    def _exit_game_voluntarily(self):
        self._handle_voice_leave()
        game_id = self.current_game_id
        self.current_game_id = None
        if self.account_id and active_account_games.get(self.account_id) == game_id:
            active_account_games.pop(self.account_id, None)
        if not game_id:
            return
        if game_id in game_sockets:
            game_sockets[game_id].discard(self)
            remaining_sockets = game_sockets[game_id]
        else:
            remaining_sockets = set()

        game = active_games.get(game_id)
        if not game:
            return

        if not game.game_over:
            res = game.eliminate_player(self.player_id, reason="exited the match")
            if remaining_sockets:
                broadcast_game_state(game, timeout_notice={
                    "eliminated": True,
                    "playerName": self.player_name,
                    "reason": "exited the match"
                })
                if game.current_player.is_bot and not game.game_over:
                    schedule_bot_turn(game)

        if not remaining_sockets:
            game.game_over = True
            active_games.pop(game_id, None)
            game_sockets.pop(game_id, None)

    def _leave_current_game(self):
        self._exit_game_voluntarily()

    def _disconnect_from_game(self):
        self._handle_voice_leave()
        game_id = self.current_game_id
        self.current_game_id = None
        if not game_id:
            return
        if game_id in game_sockets:
            game_sockets[game_id].discard(self)
            remaining_sockets = game_sockets[game_id]
        else:
            remaining_sockets = set()

        game = active_games.get(game_id)
        if not game:
            return

        # Guest games end immediately if the single human disconnects
        if game_id.startswith("guest_game_") or game.game_over:
            if not remaining_sockets:
                game.game_over = True
                active_games.pop(game_id, None)
                game_sockets.pop(game_id, None)
            return

        # Multiplayer accidental disconnect: keep seat alive for Reconnect!
        for p in game.players:
            if p.player_id == self.player_id and not p.is_bot and not p.is_eliminated:
                p.is_disconnected = True
                if p.account_id:
                    active_account_games[p.account_id] = game_id
                game.logs.append(f"📡 {p.name} disconnected (waiting for reconnect...)")
                break

        if remaining_sockets:
            broadcast_game_state(game, timeout_notice={
                "disconnected": True,
                "playerName": self.player_name
            })

    def on_close(self):
        if self.player_id in connected_clients:
            del connected_clients[self.player_id]
        self._leave_current_lobby()
        self._disconnect_from_game()
        broadcast_online_stats()


class BaseJsonHandler(tornado.web.RequestHandler):
    def _read_json(self) -> Dict[str, Any]:
        try:
            return json.loads(self.request.body.decode("utf-8") or "{}")
        except Exception:
            return {}

    def _write_json(self, status_code: int, payload: Dict[str, Any]):
        self.set_status(status_code)
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.finish(json.dumps(payload))


class AuthConfigHandler(BaseJsonHandler):
    def get(self):
        cfg = get_auth_config()
        cfg["storageBackend"] = store.backend_name
        self._write_json(200, cfg)


class GoogleAuthHandler(BaseJsonHandler):
    async def post(self):
        data = self._read_json()
        id_token = (data.get("idToken") or "").strip()
        state = (data.get("state") or "All India").strip() or "All India"
        cfg = get_auth_config()

        ok, msg, info = await verify_google_id_token(id_token, cfg["googleClientId"])
        if not ok or not info:
            self._write_json(400, {"ok": False, "error": msg})
            return

        existing = store.find_user_by_email(info["email"])
        account_id = existing["accountId"] if existing else f"google_{info['sub']}"
        display_name = existing["name"] if existing else info["name"]
        profile = store.upsert_user(
            account_id,
            display_name,
            existing.get("state", state) if existing else state,
            email=info["email"],
            auth_provider="google",
        )
        token = issue_session_token(
            account_id,
            "google",
            info["email"],
            store.get_or_create_auth_secret(),
        )
        self._write_json(200, {
            "ok": True,
            "profile": profile,
            "sessionToken": token,
            "message": f"Welcome, {profile['name']}! Signed in with Google.",
        })


class EmailRequestOtpHandler(BaseJsonHandler):
    async def post(self):
        data = self._read_json()
        email = (data.get("email") or "").strip().lower()
        if not is_valid_email(email):
            self._write_json(400, {"ok": False, "error": "Please enter a valid email address."})
            return

        otp_code = f"{secrets.randbelow(1_000_000):06d}"
        ok, msg = store.store_email_otp(email, otp_code)
        if not ok:
            self._write_json(429, {"ok": False, "error": msg})
            return

        sent, mode, delivery_msg = await deliver_email_otp(email, otp_code)
        if not sent:
            self._write_json(500, {"ok": False, "error": delivery_msg})
            return

        self._write_json(200, {
            "ok": True,
            "message": delivery_msg,
            "deliveryMode": mode,
            "cooldownSeconds": 30,
        })


class EmailVerifyOtpHandler(BaseJsonHandler):
    def post(self):
        data = self._read_json()
        email = (data.get("email") or "").strip().lower()
        otp = (data.get("otp") or "").strip()
        custom_name = (data.get("name") or "").strip()
        state = (data.get("state") or "All India").strip() or "All India"

        if not is_valid_email(email) or len(otp) != 6 or not otp.isdigit():
            self._write_json(400, {"ok": False, "error": "Enter a valid email and 6-digit OTP code."})
            return

        ok, msg = store.verify_email_otp(email, otp)
        if not ok:
            self._write_json(400, {"ok": False, "error": msg})
            return

        existing = store.find_user_by_email(email)
        account_id = existing["accountId"] if existing else f"email_{re.sub(r'[^a-z0-9]', '_', email)}"
        raw_prefix = email.split("@")[0]
        fallback_name = raw_prefix.capitalize() or "Player"
        display_name = custom_name or (existing["name"] if existing else fallback_name)
        user_state = existing.get("state", state) if existing else state

        profile = store.upsert_user(
            account_id,
            display_name,
            user_state,
            email=email,
            auth_provider="email",
        )
        token = issue_session_token(
            account_id,
            "email",
            email,
            store.get_or_create_auth_secret(),
        )
        self._write_json(200, {
            "ok": True,
            "profile": profile,
            "sessionToken": token,
            "message": f"Verified! Welcome, {profile['name']}.",
        })


class SessionCheckHandler(BaseJsonHandler):
    def post(self):
        data = self._read_json()
        token = (data.get("sessionToken") or "").strip()
        payload = verify_session_token(token, store.get_or_create_auth_secret())
        if not payload:
            self._write_json(401, {"ok": False, "error": "Session expired. Please sign in again."})
            return
        profile = store.get_profile_summary(payload["sub"])
        if not profile:
            self._write_json(401, {"ok": False, "error": "Account not found."})
            return
        self._write_json(200, {"ok": True, "profile": profile})


class LeaderboardHandler(BaseJsonHandler):
    def get(self):
        acc_id = (self.get_argument("accountId", "") or "").strip() or None
        self._write_json(200, {
            "ok": True,
            **store.get_global_leaderboard(20, acc_id),
        })


class HealthHandler(BaseJsonHandler):
    def get(self):
        self._write_json(200, {
            "ok": True,
            "db": store.backend_name,
            "activeGames": len(active_games),
            **get_online_stats(),
        })

    def head(self):
        self.set_status(200)
        self.finish()


class MainHandler(tornado.web.RequestHandler):
    def get(self):
        self.render(os.path.join(STATIC_PATH, "index.html"))

    def head(self):
        self.set_status(200)
        self.finish()


def make_app():
    return tornado.web.Application([
        (r"/", MainHandler),
        (r"/health", HealthHandler),
        (r"/api/leaderboard", LeaderboardHandler),
        (r"/api/auth/config", AuthConfigHandler),
        (r"/api/auth/google", GoogleAuthHandler),
        (r"/api/auth/email/request-otp", EmailRequestOtpHandler),
        (r"/api/auth/email/verify-otp", EmailVerifyOtpHandler),
        (r"/api/auth/session", SessionCheckHandler),
        (r"/ws", LudoSocketHandler),
        (r"/(.*)", tornado.web.StaticFileHandler, {"path": STATIC_PATH}),
    ], debug=os.environ.get("LUDO_ENV", "development").lower() != "production")


if __name__ == "__main__":
    app = make_app()
    app.listen(PORT, address="0.0.0.0")
    print(f"==================================================")
    print(f"  🇮🇳 Indian Multiplayer Ludo Server Running!     ")
    print(f"  Local URL: http://localhost:{PORT}             ")
    print(f"  Database : {store.backend_name} ({store.db_path if not store.use_postgres else 'PostgreSQL'})")
    print(f"==================================================")
    tornado.ioloop.IOLoop.current().start()

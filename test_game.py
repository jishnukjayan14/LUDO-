"""
Comprehensive Test Suite for Desi Ludo
"""
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import patch
import tornado.testing
from game_engine import LudoGame, SAFE_CELLS, HOME_CELL_STEP
from ai_bot import LudoBotAI
from store import DataStore
import server


class TestLudoEngine(unittest.TestCase):
    def setUp(self):
        self.game = LudoGame("test_room", [
            {"id": "p1", "name": "Player 1", "state": "All India"},
            {"id": "p2", "name": "Player 2", "state": "All India"}
        ], pool_amount=200)

    def test_initial_state(self):
        self.assertEqual(len(self.game.players), 2)
        self.assertEqual(self.game.current_player_idx, 0)
        self.assertFalse(self.game.has_rolled)
        # All tokens in base
        for p in self.game.players:
            for t in p.tokens:
                self.assertTrue(t.is_in_base)

    def test_dice_roll_and_valid_moves(self):
        curr_id = self.game.current_player.player_id
        res = self.game.roll_dice(curr_id)
        self.assertTrue(1 <= res["dice"] <= 6)
        if res["dice"] == 6:
            self.assertTrue(self.game.has_rolled)
            self.assertEqual(len(res["validTokens"]), 4) # All 4 tokens can leave base
        else:
            self.assertTrue(res.get("autoPassed", False))

    def test_safe_cells_constant(self):
        # 8 safe cells in standard Indian Ludo
        self.assertEqual(len(SAFE_CELLS), 8)
        self.assertIn(0, SAFE_CELLS)   # Red start
        self.assertIn(8, SAFE_CELLS)   # Star 1
        self.assertIn(13, SAFE_CELLS)  # Green start
        self.assertIn(21, SAFE_CELLS)  # Star 2
        self.assertIn(26, SAFE_CELLS)  # Yellow start
        self.assertIn(34, SAFE_CELLS)  # Star 3
        self.assertIn(39, SAFE_CELLS)  # Blue start
        self.assertIn(47, SAFE_CELLS)  # Star 4

    def test_bot_ai_selection(self):
        bot = self.game.players[0]
        # When rolled 6 and tokens in base, should pick valid token to bring out
        token_choice = LudoBotAI.select_best_move(self.game, bot, [0, 1, 2, 3], 6)
        self.assertIn(token_choice, [0, 1, 2, 3])

    def test_exact_count_for_home(self):
        p1 = self.game.players[0]
        p1.tokens[0].step = 53 # 3 steps away from 56
        # Roll 4 -> cannot overshoot 56
        valid_4 = self.game._get_valid_tokens_for_roll(p1, 4)
        self.assertNotIn(0, valid_4)
        # Roll 3 -> exact count reaches 56
        valid_3 = self.game._get_valid_tokens_for_roll(p1, 3)
        self.assertIn(0, valid_3)

    def test_third_player_winner_tracking(self):
        game4 = LudoGame("room4", [
            {"id": "p1", "name": "H1", "is_bot": False},
            {"id": "p2", "name": "H2", "is_bot": False},
            {"id": "p3", "name": "B1", "is_bot": True},
            {"id": "p4", "name": "B2", "is_bot": True},
        ])
        # Mark p1 and p2 as already won (rank 2, 3) or simulate p3 winning rank 1
        p3 = game4.players[2]
        for t in p3.tokens[:3]:
            t.step = HOME_CELL_STEP
        p3.tokens[3].step = 54
        game4.current_player_idx = 2
        with patch("game_engine.secrets.randbelow", return_value=1): # rolls 2
            game4.roll_dice("p3")
        res = game4.move_token("p3", 3)
        self.assertTrue(p3.has_won)
        self.assertEqual(p3.rank, 1)

        # Finish p1 and p2 so game ends
        game4.players[0].has_won = True
        game4.players[0].rank = 2
        game4.winners_rank = 3
        p2 = game4.players[1]
        for t in p2.tokens[:3]:
            t.step = HOME_CELL_STEP
        p2.tokens[3].step = 54
        game4.current_player_idx = 1
        with patch("game_engine.secrets.randbelow", return_value=1):
            game4.roll_dice("p2")
        res = game4.move_token("p2", 3)
        self.assertTrue(game4.game_over)
        self.assertEqual(game4.winner.player_id, "p3")

    def test_move_result_reports_actual_mover_after_turn_switch(self):
        # Regression test: when non-6 roll ends turn, moveResult must still report mover's id/color
        p1 = self.game.players[0]
        p1.tokens[0].step = 0
        with patch("game_engine.secrets.randbelow", return_value=2): # rolls 3
            self.game.roll_dice("p1")
        res = self.game.move_token("p1", 0)
        self.assertEqual(res["playerId"], "p1")
        self.assertEqual(res["color"], "red")
        self.assertEqual(res["fromStep"], 0)
        self.assertEqual(res["toStep"], 3)
        self.assertEqual(self.game.current_player.player_id, "p2")

    def test_leaderboard_and_rank_prizes(self):
        game4 = LudoGame("lb_room", [
            {"id": "p1", "name": "Aarav", "is_bot": False},
            {"id": "p2", "name": "Rahul", "is_bot": False},
            {"id": "p3", "name": "Priya", "is_bot": False},
            {"id": "p4", "name": "Vikram", "is_bot": False},
        ], pool_amount=1000)

        # Finish p1 (1st), p2 (2nd), p3 (3rd)
        for idx, pid in enumerate(["p1", "p2", "p3"]):
            player = game4.players[idx]
            for t in player.tokens[:3]:
                t.step = HOME_CELL_STEP
            player.tokens[3].step = 54
            game4.current_player_idx = idx
            game4.has_rolled = False
            with patch("game_engine.secrets.randbelow", return_value=1): # rolls 2 -> reaches 56
                game4.roll_dice(pid)
            game4.move_token(pid, 3)

            # Finished player should immediately advance turn (no bonus roll with 0 tokens left)
            if not game4.game_over:
                self.assertNotEqual(game4.current_player.player_id, pid)

        self.assertTrue(game4.game_over)
        state = game4.to_dict()
        lb = state["leaderboard"]
        self.assertEqual([p["rank"] for p in lb], [1, 2, 3, 4])
        self.assertEqual([p["coinsEarned"] for p in lb], [650, 250, 100, 0])


class TestBotTurnScheduling(tornado.testing.AsyncTestCase):
    @tornado.testing.gen_test(timeout=10)
    async def test_bot1_autopass_advances_to_bot2_and_back_to_human(self):
        # 2 humans + 2 bots: Bot 1 rolls non-6 (autoPassed), Bot 2 must still play and pass to Human 1!
        game = LudoGame("bot_sched_test", [
            {"id": "h1", "name": "Human 1", "is_bot": False},
            {"id": "h2", "name": "Human 2", "is_bot": False},
            {"id": "b1", "name": "All India Bot 1 (AI)", "is_bot": True},
            {"id": "b2", "name": "All India Bot 2 (AI)", "is_bot": True},
        ])
        server.active_games[game.room_id] = game
        server.game_sockets[game.room_id] = set()

        # Start at Bot 1's turn
        game.current_player_idx = 2

        handler = object.__new__(server.LudoSocketHandler)

        # Patch asyncio.sleep to be instant and force non-6 rolls (secrets.randbelow returns 2 -> roll 3)
        real_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await real_sleep(0.01)

        with patch("server.asyncio.sleep", side_effect=fast_sleep), \
             patch("game_engine.secrets.randbelow", return_value=2):
            handler._schedule_bot_turn(game)
            # Wait enough for both bots to roll and pass back to Human 1
            for _ in range(30):
                await real_sleep(0.02)
                if game.current_player_idx == 0 and not getattr(game, "_bot_turn_running", False):
                    break

        self.assertEqual(game.current_player_idx, 0)
        self.assertFalse(getattr(game, "_bot_turn_running", False))
        self.assertIn("No valid moves for All India Bot 1 (AI).", game.logs)
        self.assertIn("No valid moves for All India Bot 2 (AI).", game.logs)

        server.active_games.pop(game.room_id, None)
        server.game_sockets.pop(game.room_id, None)

    @tornado.testing.gen_test(timeout=10)
    async def test_human_single_valid_token_automoves_and_multi_choice_waits(self):
        game = LudoGame("automove_test", [
            {"id": "h1", "name": "Human 1", "is_bot": False},
            {"id": "h2", "name": "Human 2", "is_bot": False},
        ])
        server.active_games[game.room_id] = game
        server.game_sockets[game.room_id] = set()

        sent_msgs = []
        h = object.__new__(server.LudoSocketHandler)
        h.player_id = "h1"
        h.player_name = "Human 1"
        h.state_region = "All India"
        h.current_room_key = None
        h.current_game_id = game.room_id
        h.write_message = lambda msg: sent_msgs.append(msg)
        server.game_sockets[game.room_id].add(h)

        # Case 1: Only 1 token on board (token 0 at step 5), rolls 3 -> should auto-move to step 8!
        game.players[0].tokens[0].step = 5
        real_sleep = asyncio.sleep

        async def fast_sleep(_delay):
            await real_sleep(0.01)

        with patch("server.asyncio.sleep", side_effect=fast_sleep), \
             patch("game_engine.secrets.randbelow", return_value=2): # rolls 3
            h._handle_roll_dice()
            for _ in range(30):
                await real_sleep(0.01)
                if game.players[0].tokens[0].step == 8:
                    break

        self.assertEqual(game.players[0].tokens[0].step, 8)
        self.assertEqual(game.current_player.player_id, "h2")

        # Case 2: 2 tokens on board for h1, rolls 3 -> must NOT auto-move, wait for click!
        game.current_player_idx = 0
        game.has_rolled = False
        game.players[0].tokens[1].step = 10
        with patch("server.asyncio.sleep", side_effect=fast_sleep), \
             patch("game_engine.secrets.randbelow", return_value=2): # rolls 3
            h._handle_roll_dice()
            await real_sleep(0.05)

        self.assertEqual(game.players[0].tokens[0].step, 8)
        self.assertEqual(game.players[0].tokens[1].step, 10)
        self.assertTrue(game.has_rolled)
        self.assertEqual(len(game.valid_tokens_to_move), 2)

        server.active_games.pop(game.room_id, None)
        server.game_sockets.pop(game.room_id, None)


class TestSocialVoiceStore(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.store_file = os.path.join(self.tmp_dir.name, "store.json")
        self.store = DataStore(self.store_file)
        self.store.upsert_user("acc_a", "Aarav", "All India")
        self.store.upsert_user("acc_b", "Rahul", "Kerala")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_ingame_voice_and_text_quotas(self):
        # 3 free voice sessions
        for _ in range(3):
            ok, _, _ = self.store.consume_ingame_voice("acc_a")
            self.assertTrue(ok)
        # 4th requires coin unlock
        ok, msg, _ = self.store.consume_ingame_voice("acc_a", unlock_with_coins=False)
        self.assertFalse(ok)
        self.assertEqual(msg, "NEEDS_COIN_UNLOCK")
        # Unlock with 50 coins (500 -> 450, grants 3 sessions: 1 used + 2 left)
        ok, _, prof = self.store.consume_ingame_voice("acc_a", unlock_with_coins=True)
        self.assertTrue(ok)
        self.assertEqual(prof["coins"], 450)
        self.assertEqual(prof["freeVoiceLeft"], 2)

        # 5 free custom text chats, then 10 coins each
        for _ in range(5):
            ok, _, _ = self.store.consume_ingame_text("acc_a")
            self.assertTrue(ok)
        ok, _, prof = self.store.consume_ingame_text("acc_a")
        self.assertTrue(ok)
        self.assertEqual(prof["coins"], 440)

    def test_friends_and_daily_limits_20_text_5_voice(self):
        ok, _ = self.store.send_friend_request("acc_a", "acc_b")
        self.assertTrue(ok)
        ok, _ = self.store.respond_friend_request("acc_b", "acc_a", accept=True)
        self.assertTrue(ok)

        # 20 text messages/day allowed
        for i in range(20):
            ok, _, msg = self.store.send_friend_message("acc_a", "acc_b", "text", f"Hi {i}")
            self.assertTrue(ok)
            self.assertEqual(msg["text"], f"Hi {i}")
        # 21st blocked
        ok, err, _ = self.store.send_friend_message("acc_a", "acc_b", "text", "Over limit")
        self.assertFalse(ok)
        self.assertIn("20", err)

        # 5 voice notes/day allowed
        for i in range(5):
            ok, _, _ = self.store.send_friend_message("acc_a", "acc_b", "voice", audio_data=f"data:audio/webm;base64,AAA{i}")
            self.assertTrue(ok)
        # 6th blocked
        ok, err, _ = self.store.send_friend_message("acc_a", "acc_b", "voice", audio_data="data:audio/webm;base64,BBB")
        self.assertFalse(ok)
        self.assertIn("5", err)

        # Next day resets quota automatically
        self.store.users["acc_a"]["dailyQuota"]["date"] = "2000-01-01"
        ok, _, _ = self.store.send_friend_message("acc_a", "acc_b", "text", "New day!")
        self.assertTrue(ok)

    def test_webrtc_voice_signaling_relay(self):
        game = LudoGame("voice_room", [
            {"id": "p1", "account_id": "acc_a", "name": "Aarav"},
            {"id": "p2", "account_id": "acc_b", "name": "Rahul"},
        ])
        server.active_games[game.room_id] = game
        msgs1, msgs2 = [], []

        s1 = object.__new__(server.LudoSocketHandler)
        s1.player_id, s1.account_id, s1.player_name = "p1", "acc_a", "Aarav"
        s1.current_game_id, s1.voice_active = game.room_id, False
        s1.write_message = lambda m: msgs1.append(json.loads(m))

        s2 = object.__new__(server.LudoSocketHandler)
        s2.player_id, s2.account_id, s2.player_name = "p2", "acc_b", "Rahul"
        s2.current_game_id, s2.voice_active = game.room_id, False
        s2.write_message = lambda m: msgs2.append(json.loads(m))

        server.game_sockets[game.room_id] = {s1, s2}
        with patch.object(server, "store", self.store):
            s1._handle_voice_join()
            s2._handle_voice_join()
            s2._handle_voice_signal("p1", {"sdp": {"type": "offer", "sdp": "v=0"}})

        self.assertTrue(any(m["type"] == "VOICE_AUTHORIZED" for m in msgs1))
        self.assertTrue(any(m["type"] == "VOICE_PEER_JOINED" and m["peerId"] == "p2" for m in msgs1))
        self.assertTrue(any(m["type"] == "VOICE_SIGNAL" and m["fromId"] == "p2" for m in msgs1))

        server.active_games.pop(game.room_id, None)
        server.game_sockets.pop(game.room_id, None)

    def test_friend_request_realtime_notification_and_accept(self):
        msgs_a, msgs_b = [], []

        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_a", "acc_a", "Aarav", "All India"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, None, False
        sa.write_message = lambda m: msgs_a.append(json.loads(m))

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_b", "acc_b", "Rahul", "Kerala"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, None, False
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        server.connected_clients["sock_a"] = sa
        server.connected_clients["sock_b"] = sb
        try:
            with patch.object(server, "store", self.store):
                # Even if client passes socket player_id, server resolves to account_id
                sa._handle_send_friend_request("sock_b")
                self.assertTrue(any(m["type"] == "FRIEND_REQUEST_RECEIVED" and m["fromId"] == "acc_a" for m in msgs_b))
                self.assertTrue(any(m["type"] == "FRIENDS_STATE" and len(m["incomingRequests"]) == 1 for m in msgs_b))

                # Recipient accepts
                sb._handle_respond_friend_request("acc_a", True)
                self.assertTrue(any(m["type"] == "FRIENDS_STATE" and len(m["friends"]) == 1 for m in msgs_a))
                self.assertTrue(any(m["type"] == "FRIENDS_STATE" and len(m["friends"]) == 1 for m in msgs_b))
        finally:
            server.connected_clients.pop("sock_a", None)
            server.connected_clients.pop("sock_b", None)

    def test_private_room_invite_and_ready_starts_1v1(self):
        self.store.send_friend_request("acc_a", "acc_b")
        self.store.respond_friend_request("acc_b", "acc_a", accept=True)

        msgs_a, msgs_b = [], []
        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_a", "acc_a", "Aarav", "All India"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, None, False
        sa.write_message = lambda m: msgs_a.append(json.loads(m))

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_b", "acc_b", "Rahul", "Kerala"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, None, False
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        server.connected_clients["sock_a"] = sa
        server.connected_clients["sock_b"] = sb
        try:
            with patch.object(server, "store", self.store):
                sa._invite_friend_to_game("acc_b", pool=100, max_players=2)
                invite = next(m for m in msgs_b if m["type"] == "GAME_INVITE_RECEIVED")
                room_code = invite["roomCode"]
                self.assertEqual(len(room_code), 6)

                sb._join_private_room(room_code)
                sa._toggle_ready(True)
                sb._toggle_ready(True)

                started_a = next(m for m in msgs_a if m["type"] == "GAME_STARTED")
                started_b = next(m for m in msgs_b if m["type"] == "GAME_STARTED")
                self.assertEqual(started_a["gameId"], started_b["gameId"])
                self.assertEqual(len(started_a["gameState"]["players"]), 2)

                # Test chat message includes color & timestamp
                sa._handle_chat("Hi Rahul!", preset=False)
                chat_b = next(m for m in msgs_b if m["type"] == "CHAT_MESSAGE")
                self.assertEqual(chat_b["sender"], "Aarav")
                self.assertEqual(chat_b["color"], "red")
                self.assertIn("timestamp", chat_b)
        finally:
            if sa.current_game_id:
                server.active_games.pop(sa.current_game_id, None)
                server.game_sockets.pop(sa.current_game_id, None)
            server.lobbies.clear()
            server.connected_clients.pop("sock_a", None)
            server.connected_clients.pop("sock_b", None)

    def test_custom_password_private_room_create_and_join(self):
        msgs_a, msgs_b = [], []
        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_a", "acc_a", "Aarav", "All India"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, None, False
        sa.write_message = lambda m: msgs_a.append(json.loads(m))

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_b", "acc_b", "Rahul", "Kerala"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, None, False
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        server.connected_clients["sock_a"] = sa
        server.connected_clients["sock_b"] = sb
        try:
            with patch.object(server, "store", self.store):
                sa._create_and_join_private_room(pool=1000, max_players=2, custom_code="654321")
                lobby_a = next(m["lobby"] for m in msgs_a if m["type"] == "LOBBY_UPDATE")
                self.assertTrue(lobby_a["isPrivate"])
                self.assertEqual(lobby_a["roomCode"], "654321")

                # Second user joins with the same 6-digit password
                sb._join_private_room("654321")
                lobby_b = next(m["lobby"] for m in msgs_b if m["type"] == "LOBBY_UPDATE")
                self.assertEqual(len(lobby_b["players"]), 2)
                self.assertEqual(lobby_b["roomCode"], "654321")
        finally:
            server.lobbies.clear()
            server.connected_clients.pop("sock_a", None)
            server.connected_clients.pop("sock_b", None)

    def test_turn_timeout_autoplay_and_three_miss_removal(self):
        game = LudoGame("timeout_room", [
            {"id": "p1", "name": "Alice", "accountId": "acc1", "state": "Kerala"},
            {"id": "p2", "name": "Bob", "accountId": "acc2", "state": "All India"},
        ], pool_amount=200)
        p1, p2 = game.players[0], game.players[1]
        self.assertEqual(game.turn_timeout_seconds, 60)

        # Trigger 3 consecutive missed turns for Alice
        res1 = game.handle_turn_timeout(LudoBotAI.select_best_move)
        self.assertTrue(res1["timeoutAutoPlay"])
        self.assertFalse(res1["kicked"])
        self.assertEqual(p1.missed_turns, 1)

        # Force turn back to Alice to test 2nd and 3rd consecutive missed turns
        game.current_player_idx = 0
        game.has_rolled = False
        res2 = game.handle_turn_timeout(LudoBotAI.select_best_move)
        self.assertTrue(res2["timeoutAutoPlay"])
        self.assertFalse(res2["kicked"])
        self.assertEqual(p1.missed_turns, 2)

        game.current_player_idx = 0
        game.has_rolled = False
        res3 = game.handle_turn_timeout(LudoBotAI.select_best_move)
        self.assertTrue(res3["kicked"])
        self.assertTrue(res3["eliminated"])
        self.assertTrue(p1.is_eliminated)
        self.assertTrue(game.game_over)
        self.assertEqual(p2.rank, 1)

    def test_voluntary_exit_forfeits_coins_and_eliminates(self):
        self.store.upsert_user("acc_exit_1", "Alice", "Kerala")
        self.store.upsert_user("acc_exit_2", "Bob", "All India")
        coins_before_exit = self.store.get_user("acc_exit_1")["coins"]

        game = LudoGame("exit_room", [
            {"id": "sock_a", "name": "Alice", "accountId": "acc_exit_1", "state": "Kerala"},
            {"id": "sock_b", "name": "Bob", "accountId": "acc_exit_2", "state": "All India"},
        ], pool_amount=200)
        server.active_games["exit_room"] = game
        server.active_account_games["acc_exit_1"] = "exit_room"
        server.active_account_games["acc_exit_2"] = "exit_room"

        msgs_b = []
        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_a", "acc_exit_1", "Alice", "Kerala"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, "exit_room", False
        sa.write_message = lambda m: None

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_b", "acc_exit_2", "Bob", "All India"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, "exit_room", False
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        server.game_sockets["exit_room"] = {sa, sb}
        try:
            with patch.object(server, "store", self.store):
                sa._exit_game_voluntarily()
                self.assertNotIn("acc_exit_1", server.active_account_games)
                self.assertEqual(self.store.get_user("acc_exit_1")["coins"], coins_before_exit)
                self.assertTrue(game.players[0].is_eliminated)
                self.assertTrue(game.game_over)
                self.assertEqual(game.players[1].rank, 1)
                upd = next(m for m in msgs_b if m["type"] == "GAME_UPDATE")
                self.assertTrue(upd["timeoutNotice"]["eliminated"])
        finally:
            server.active_games.pop("exit_room", None)
            server.game_sockets.pop("exit_room", None)
            server.active_account_games.pop("acc_exit_1", None)
            server.active_account_games.pop("acc_exit_2", None)

    def test_disconnect_preserves_seat_and_reconnect_restores(self):
        game = LudoGame("reconn_room", [
            {"id": "sock_a", "name": "Alice", "account_id": "acc_a", "state": "Kerala"},
            {"id": "sock_b", "name": "Bob", "account_id": "acc_b", "state": "All India"},
        ], pool_amount=200)
        p1 = game.players[0]
        server.active_games["reconn_room"] = game

        msgs_b, msgs_a2 = [], []
        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_a", "acc_a", "Alice", "Kerala"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, "reconn_room", False
        sa.write_message = lambda m: None

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_b", "acc_b", "Bob", "All India"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, "reconn_room", False
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        sa2 = object.__new__(server.LudoSocketHandler)
        sa2.player_id, sa2.account_id, sa2.player_name, sa2.state_region = "sock_a2", "acc_a", "Alice", "Kerala"
        sa2.current_room_key, sa2.current_game_id, sa2.voice_active = None, None, False
        sa2.write_message = lambda m: msgs_a2.append(json.loads(m))

        server.game_sockets["reconn_room"] = {sa, sb}
        try:
            sa._disconnect_from_game()
            self.assertTrue(p1.is_disconnected)
            self.assertFalse(p1.is_eliminated)
            self.assertEqual(server.active_account_games.get("acc_a"), "reconn_room")
            self.assertTrue(any(m.get("timeoutNotice", {}).get("disconnected") for m in msgs_b if m["type"] == "GAME_UPDATE"))

            sa2._try_reconnect_active_game("acc_a")
            self.assertEqual(sa2.current_game_id, "reconn_room")
            self.assertEqual(p1.player_id, "sock_a2")
            self.assertFalse(p1.is_disconnected)
            self.assertTrue(any(m["type"] == "GAME_RECONNECTED" and m["gameId"] == "reconn_room" for m in msgs_a2))
            self.assertTrue(any(m.get("timeoutNotice", {}).get("reconnected") for m in msgs_b if m["type"] == "GAME_UPDATE"))
        finally:
            server.active_games.pop("reconn_room", None)
            server.game_sockets.pop("reconn_room", None)
            server.active_account_games.pop("acc_a", None)
            server.active_account_games.pop("acc_b", None)

    def test_daily_bonus_streak_and_lucky_spin(self):
        from datetime import datetime, timezone, timedelta
        user = self.store.upsert_user("acc_lucky", "LuckyPlayer", "Kerala")
        acc_id = user["accountId"]
        start_coins = user["coins"]

        status = self.store.get_rewards_status(acc_id)
        self.assertTrue(status["canClaimDaily"])
        self.assertEqual(status["nextDay"], 1)
        self.assertTrue(status["canSpin"])

        ok, _, reward1, _ = self.store.claim_daily_bonus(acc_id)
        self.assertTrue(ok)
        self.assertEqual(reward1, 100)
        self.assertEqual(self.store.get_user(acc_id)["coins"], start_coins + 100)

        # Cannot claim twice on the same day
        ok_dup, _, _, _ = self.store.claim_daily_bonus(acc_id)
        self.assertFalse(ok_dup)

        # Simulate yesterday claim to advance streak to Day 2 (+150)
        yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        self.store.get_user(acc_id)["dailyBonus"]["lastClaimDate"] = yesterday
        ok2, _, reward2, _ = self.store.claim_daily_bonus(acc_id)
        self.assertTrue(ok2)
        self.assertEqual(reward2, 150)
        self.assertEqual(self.store.get_rewards_status(acc_id)["streakDay"], 2)

        # Lucky Spin
        ok_spin, _, idx, prize, _ = self.store.spin_lucky_wheel(acc_id)
        self.assertTrue(ok_spin)
        self.assertGreaterEqual(idx, 0)
        self.assertGreater(prize, 0)
        self.assertEqual(self.store.get_user(acc_id)["coins"], start_coins + 100 + 150 + prize)

        ok_spin_dup, _, _, _, _ = self.store.spin_lucky_wheel(acc_id)
        self.assertFalse(ok_spin_dup)

    def test_sqlite_migration_from_legacy_json_and_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            legacy_json = os.path.join(d, "legacy_store.json")
            with open(legacy_json, "w", encoding="utf-8") as f:
                json.dump({
                    "users": {
                        "old_u1": {
                            "accountId": "old_u1",
                            "name": "Meera",
                            "state": "Kerala",
                            "coins": 2400,
                            "freeVoiceLeft": 3,
                            "freeTextLeft": 5,
                            "friends": ["old_u2"],
                            "incomingRequests": [],
                            "outgoingRequests": [],
                        }
                    },
                    "messages": {
                        "old_u1::old_u2": [
                            {
                                "id": "m1",
                                "fromId": "old_u1",
                                "fromName": "Meera",
                                "toId": "old_u2",
                                "kind": "text",
                                "text": "Namaskaram!",
                                "audioData": "",
                                "timestamp": 1700000000,
                            }
                        ]
                    },
                }, f)

            migrated_store = DataStore(legacy_json)
            self.assertEqual(migrated_store.backend_name, "sqlite")
            self.assertTrue(os.path.exists(os.path.join(d, "legacy_store.db")))
            self.assertEqual(migrated_store.get_user("old_u1")["coins"], 2400)
            self.assertEqual(migrated_store.get_friend_messages("old_u1", "old_u2")[0]["text"], "Namaskaram!")

            # Reload from SQLite directly
            reloaded = DataStore(os.path.join(d, "legacy_store.db"))
            self.assertEqual(reloaded.get_user("old_u1")["name"], "Meera")
            self.assertEqual(reloaded.get_user("old_u1")["coins"], 2400)

    def test_email_otp_hash_verification_attempts_and_rate_limit(self):
        ok, _ = self.store.store_email_otp("player@example.com", "482910", cooldown_seconds=30)
        self.assertTrue(ok)

        # Immediate resend hits cooldown
        ok_cd, msg_cd = self.store.store_email_otp("player@example.com", "111222", cooldown_seconds=30)
        self.assertFalse(ok_cd)
        self.assertIn("wait", msg_cd.lower())

        # Wrong OTP fails and decrements attempts
        ok_bad, msg_bad = self.store.verify_email_otp("player@example.com", "000000")
        self.assertFalse(ok_bad)
        self.assertIn("attempts left", msg_bad)

        # Correct OTP verifies and deletes challenge (no replay)
        ok_good, _ = self.store.verify_email_otp("player@example.com", "482910")
        self.assertTrue(ok_good)
        ok_replay, _ = self.store.verify_email_otp("player@example.com", "482910")
        self.assertFalse(ok_replay)

    def test_signed_session_tokens_and_websocket_impersonation_guard(self):
        from auth_service import issue_session_token, verify_session_token

        secret = self.store.get_or_create_auth_secret()
        prof = self.store.upsert_user(
            "email_vikram_test_com", "Vikram", "Kerala", email="vikram@test.com", auth_provider="email"
        )
        token = issue_session_token(prof["accountId"], "email", "vikram@test.com", secret)
        payload = verify_session_token(token, secret)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["sub"], "email_vikram_test_com")
        self.assertIsNone(verify_session_token(token + "tamper", secret))

        msgs_bad, msgs_ok = [], []
        s_bad = object.__new__(server.LudoSocketHandler)
        s_bad.player_id, s_bad.account_id, s_bad.player_name, s_bad.state_region = "s1", None, "Attacker", "All India"
        s_bad.current_room_key, s_bad.current_game_id, s_bad.voice_active = None, None, False
        s_bad.write_message = lambda m: msgs_bad.append(json.loads(m))

        s_ok = object.__new__(server.LudoSocketHandler)
        s_ok.player_id, s_ok.account_id, s_ok.player_name, s_ok.state_region = "s2", None, "Vikram", "Kerala"
        s_ok.current_room_key, s_ok.current_game_id, s_ok.voice_active = None, None, False
        s_ok.write_message = lambda m: msgs_ok.append(json.loads(m))

        with patch.object(server, "store", self.store):
            # Missing sessionToken cannot claim verified email/google account
            s_bad.on_message(json.dumps({"type": "SET_PROFILE", "accountId": "email_vikram_test_com", "name": "Attacker"}))
            self.assertIsNone(s_bad.account_id)
            self.assertEqual(msgs_bad[0]["type"], "SESSION_EXPIRED")

            # Valid sessionToken succeeds
            s_ok.on_message(json.dumps({
                "type": "SET_PROFILE",
                "accountId": "email_vikram_test_com",
                "sessionToken": token,
                "name": "Vikram",
                "state": "Kerala"
            }))
            self.assertEqual(s_ok.account_id, "email_vikram_test_com")
            self.assertTrue(any(m["type"] == "PROFILE_SYNC" and m["profile"]["email"] == "vikram@test.com" for m in msgs_ok))

    def test_http_auth_endpoints_and_google_verification(self):
        from unittest.mock import AsyncMock

        def make_handler(cls, body=None):
            h = object.__new__(cls)
            status_box = [200]
            res_box = [None]
            h.request = type("Req", (), {"body": json.dumps(body or {}).encode("utf-8")})()
            h.set_status = lambda code: status_box.__setitem__(0, code)
            h.set_header = lambda k, v: None
            h.finish = lambda raw: res_box.__setitem__(0, json.loads(raw))
            return h, status_box, res_box

        async def run_http_flow():
            with patch.object(server, "store", self.store):
                # 1. Config endpoint
                h_cfg, st_cfg, out_cfg = make_handler(server.AuthConfigHandler)
                h_cfg.get()
                self.assertEqual(st_cfg[0], 200)
                self.assertEqual(out_cfg[0]["storageBackend"], "sqlite")
                self.assertTrue(out_cfg[0]["emailOtpEnabled"])

                # 2. Email OTP request + verify
                captured_otp = []
                async def fake_deliver(email, otp):
                    captured_otp.append(otp)
                    return True, "smtp", "Sent"

                with patch.object(server, "deliver_email_otp", side_effect=fake_deliver):
                    h_req, st_req, out_req = make_handler(server.EmailRequestOtpHandler, {"email": "arjun@india.in"})
                    await h_req.post()
                    self.assertEqual(st_req[0], 200)
                    self.assertTrue(out_req[0]["ok"])
                    self.assertEqual(len(captured_otp), 1)

                h_ver, st_ver, out_ver = make_handler(server.EmailVerifyOtpHandler, {
                    "email": "arjun@india.in",
                    "otp": captured_otp[0],
                    "name": "Arjun K",
                    "state": "Kerala",
                })
                h_ver.post()
                self.assertEqual(st_ver[0], 200)
                self.assertTrue(out_ver[0]["ok"])
                self.assertEqual(out_ver[0]["profile"]["name"], "Arjun K")
                self.assertEqual(out_ver[0]["profile"]["email"], "arjun@india.in")
                token = out_ver[0]["sessionToken"]

                # 3. Session check endpoint
                h_sess, st_sess, out_sess = make_handler(server.SessionCheckHandler, {"sessionToken": token})
                h_sess.post()
                self.assertEqual(st_sess[0], 200)
                self.assertEqual(out_sess[0]["profile"]["accountId"], out_ver[0]["profile"]["accountId"])

                # 4. Google Auth endpoint (mocking Google token verification)
                fake_google_info = (True, "Verified", {
                    "sub": "g_sub_999",
                    "email": "priya@gmail.com",
                    "name": "Priya Nair",
                    "picture": ""
                })
                with patch.object(server, "verify_google_id_token", new=AsyncMock(return_value=fake_google_info)):
                    h_g, st_g, out_g = make_handler(server.GoogleAuthHandler, {"idToken": "dummy_google_jwt_token_value", "state": "Kerala"})
                    await h_g.post()
                    self.assertEqual(st_g[0], 200)
                    self.assertTrue(out_g[0]["ok"])
                    self.assertEqual(out_g[0]["profile"]["accountId"], "google_g_sub_999")
                    self.assertEqual(out_g[0]["profile"]["authProvider"], "google")

        asyncio.run(run_http_flow())

    def test_player_stats_rank_tiers_and_global_leaderboard(self):
        self.store.upsert_user("acc_top", "TopChamp", "Kerala")
        for _ in range(3):
            self.store.record_match_result("acc_top", rank=1, coins_earned=200, captures=2)
        self.store.record_match_result("acc_top", rank=2, coins_earned=0, captures=1)
        self.store.record_match_result("acc_a", rank=1, coins_earned=200, captures=1)

        prof_top = self.store.get_profile_summary("acc_top")
        self.assertEqual(prof_top["stats"]["matches"], 4)
        self.assertEqual(prof_top["stats"]["wins"], 3)
        self.assertEqual(prof_top["stats"]["winRate"], 75)
        self.assertEqual(prof_top["stats"]["captures"], 7)
        self.assertEqual(prof_top["stats"]["bestStreak"], 3)
        self.assertEqual(prof_top["stats"]["winStreak"], 0)
        self.assertEqual(prof_top["rankTier"]["label"], "Silver")

        lb = self.store.get_global_leaderboard(limit=20, current_account_id="acc_a")
        self.assertEqual(lb["leaderboard"][0]["accountId"], "acc_top")
        self.assertEqual(lb["leaderboard"][0]["position"], 1)
        self.assertIsNotNone(lb["myRank"])
        self.assertEqual(lb["myRank"]["accountId"], "acc_a")

        # Verify HTTP GET /api/leaderboard & WS GET_LEADERBOARD
        status_box, res_box = [200], [None]
        h = object.__new__(server.LeaderboardHandler)
        h.get_argument = lambda name, default="": "acc_a" if name == "accountId" else default
        h.set_status = lambda code: status_box.__setitem__(0, code)
        h.set_header = lambda k, v: None
        h.finish = lambda raw: res_box.__setitem__(0, json.loads(raw))

        ws_msgs = []
        sock = object.__new__(server.LudoSocketHandler)
        sock.player_id, sock.account_id, sock.player_name, sock.state_region = "s_lb", "acc_a", "Aarav", "All India"
        sock.current_room_key, sock.current_game_id, sock.voice_active = None, None, False
        sock.write_message = lambda m: ws_msgs.append(json.loads(m))

        with patch.object(server, "store", self.store):
            h.get()
            self.assertEqual(status_box[0], 200)
            self.assertTrue(res_box[0]["ok"])
            self.assertEqual(res_box[0]["leaderboard"][0]["accountId"], "acc_top")

            sock.on_message(json.dumps({"type": "GET_LEADERBOARD"}))
            self.assertEqual(ws_msgs[0]["type"], "LEADERBOARD_DATA")
            self.assertEqual(ws_msgs[0]["myRank"]["accountId"], "acc_a")

    def test_capture_tracking_and_match_settlement_stats(self):
        game = LudoGame("stats_room", [
            {"id": "p1", "name": "Aarav", "account_id": "acc_a", "state": "All India"},
            {"id": "p2", "name": "Rahul", "account_id": "acc_b", "state": "Kerala"},
        ], pool_amount=200)
        game.players[0].captures_count = 3
        game.eliminate_player("p2", reason="exited the match")
        self.assertTrue(game.game_over)
        self.assertEqual(game.players[0].rank, 1)

        with patch.object(server, "store", self.store):
            server.settle_finished_players(game)
            prof_a = self.store.get_profile_summary("acc_a")
            prof_b = self.store.get_profile_summary("acc_b")
            self.assertEqual(prof_a["stats"]["wins"], 1)
            self.assertEqual(prof_a["stats"]["matches"], 1)
            self.assertEqual(prof_a["stats"]["captures"], 3)
            self.assertEqual(prof_b["stats"]["wins"], 0)
            self.assertEqual(prof_b["stats"]["matches"], 1)

    def test_online_player_count_privacy_and_broadcast(self):
        msgs_a, msgs_b = [], []
        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_cnt_a", "acc_a", "Aarav", "All India"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, None, False
        sa.write_message = lambda m: msgs_a.append(json.loads(m))

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_cnt_b", None, "Guest", "Kerala"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, None, False
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        server.connected_clients["sock_cnt_a"] = sa
        server.connected_clients["sock_cnt_b"] = sb
        try:
            stats = server.get_online_stats()
            self.assertEqual(stats["onlineCount"], 2)
            self.assertEqual(stats["playingCount"], 0)

            server.broadcast_online_stats()
            last_msg = [m for m in msgs_a if m["type"] == "ONLINE_STATS"][-1]
            self.assertEqual(last_msg["onlineCount"], 2)
            # Privacy check: never expose individual identities in ONLINE_STATS
            self.assertNotIn("players", last_msg)
            self.assertNotIn("accounts", last_msg)

            sa._join_state_lobby("All India", 100, 4)
            stats_after = server.get_online_stats()
            self.assertEqual(stats_after["waitingLobbies"], 1)
        finally:
            sa._leave_current_lobby()
            server.lobbies.clear()
            server.connected_clients.pop("sock_cnt_a", None)
            server.connected_clients.pop("sock_cnt_b", None)

    def test_global_open_lobby_chat_and_room_share(self):
        msgs_a, msgs_b = [], []
        sa = object.__new__(server.LudoSocketHandler)
        sa.player_id, sa.account_id, sa.player_name, sa.state_region = "sock_g_a", "acc_a", "Aarav", "Kerala"
        sa.current_room_key, sa.current_game_id, sa.voice_active = None, None, False
        sa._last_global_chat_ts = 0.0
        sa.write_message = lambda m: msgs_a.append(json.loads(m))

        sb = object.__new__(server.LudoSocketHandler)
        sb.player_id, sb.account_id, sb.player_name, sb.state_region = "sock_g_b", None, "Guest", "All India"
        sb.current_room_key, sb.current_game_id, sb.voice_active = None, None, False
        sb._last_global_chat_ts = 0.0
        sb.write_message = lambda m: msgs_b.append(json.loads(m))

        server.connected_clients["sock_g_a"] = sa
        server.connected_clients["sock_g_b"] = sb
        try:
            with patch.object(server, "store", self.store):
                # Guest says Hi before joining any game
                sb.on_message(json.dumps({"type": "SEND_GLOBAL_CHAT", "text": "Hi everyone! Anyone playing?"}))
                g_a = next(m["message"] for m in msgs_a if m["type"] == "GLOBAL_CHAT_MESSAGE")
                self.assertEqual(g_a["text"], "Hi everyone! Anyone playing?")
                self.assertIn("Guest", g_a["fromName"])

                # Rate limit blocks immediate second spam message
                sb.on_message(json.dumps({"type": "SEND_GLOBAL_CHAT", "text": "Spam"}))
                self.assertTrue(any(m["type"] == "TOAST_ERROR" for m in msgs_b))

                # User A creates private room and calls players in Global Chat
                sa._create_and_join_private_room(pool=100, max_players=2, custom_code="778899")
                sa.on_message(json.dumps({
                    "type": "SEND_GLOBAL_CHAT",
                    "text": "Join my room!",
                    "shareCurrentRoom": True
                }))
                shared = [m["message"] for m in msgs_b if m["type"] == "GLOBAL_CHAT_MESSAGE"][-1]
                self.assertEqual(shared["roomCode"], "778899")

                # Persisted across DataStore reload
                reloaded = DataStore(self.store.db_path)
                hist = reloaded.get_global_chat_messages(50)
                self.assertEqual(len(hist), 2)
                self.assertEqual(hist[1]["roomCode"], "778899")
        finally:
            sa._leave_current_lobby()
            server.lobbies.clear()
            server.connected_clients.pop("sock_g_a", None)
            server.connected_clients.pop("sock_g_b", None)


if __name__ == '__main__':
    unittest.main()

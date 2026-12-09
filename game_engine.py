"""
Authoritative Ludo Game State Machine & Rules Engine
Secure, server-side validated, anti-cheat compliant.
"""
import time
import secrets
from typing import List, Dict, Optional, Tuple, Any

# Safe track cells where tokens cannot be captured
# Standard Indian Ludo: 4 Start cells (0, 13, 26, 39) + 4 Star cells (8, 21, 34, 47)
SAFE_CELLS = {0, 8, 13, 21, 26, 34, 39, 47}

COLOR_NAMES = ["red", "green", "yellow", "blue"]
START_CELLS = [0, 13, 26, 39]
TOTAL_TRACK_CELLS = 52
HOME_STRETCH_START = 51
HOME_CELL_STEP = 56  # 0 to 50 = track (51 steps), 51 to 55 = home lane (5 steps), 56 = Home

class Token:
    def __init__(self, color_index: int, token_id: int):
        self.color_index = color_index
        self.token_id = token_id
        # step: -1 means in base.
        # 0 to 50 means on main track (0 is starting cell).
        # 51 to 55 means in home lane.
        # 56 means in home (finished).
        self.step = -1

    @property
    def is_in_base(self) -> bool:
        return self.step == -1

    @property
    def is_finished(self) -> bool:
        return self.step >= HOME_CELL_STEP

    @property
    def is_in_home_lane(self) -> bool:
        return HOME_STRETCH_START <= self.step < HOME_CELL_STEP

    @property
    def is_on_track(self) -> bool:
        return 0 <= self.step < HOME_STRETCH_START

    def get_track_index(self) -> Optional[int]:
        if not self.is_on_track:
            return None
        return (START_CELLS[self.color_index] + self.step) % TOTAL_TRACK_CELLS

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tokenId": self.token_id,
            "step": self.step,
            "trackIndex": self.get_track_index(),
            "inBase": self.is_in_base,
            "isHome": self.is_finished,
            "inLane": self.is_in_home_lane
        }


class Player:
    def __init__(self, player_id: str, name: str, color_index: int, is_bot: bool = False, state: str = "Kerala", account_id: Optional[str] = None):
        self.player_id = player_id
        self.account_id = account_id or player_id
        self.name = name
        self.color_index = color_index
        self.color_name = COLOR_NAMES[color_index]
        self.is_bot = is_bot
        self.state = state
        self.tokens = [Token(color_index, i) for i in range(4)]
        self.consecutive_sixes = 0
        self.has_won = False
        self.rank = 0
        self.coins_earned = 0
        self.missed_turns = 0
        self.is_eliminated = False
        self.is_disconnected = False
        self.captures_count = 0

    @property
    def finished_tokens_count(self) -> int:
        return sum(1 for t in self.tokens if t.is_finished)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.player_id,
            "accountId": self.account_id,
            "name": self.name,
            "color": self.color_name,
            "colorIndex": self.color_index,
            "isBot": self.is_bot,
            "state": self.state,
            "tokens": [t.to_dict() for t in self.tokens],
            "hasWon": self.has_won,
            "rank": self.rank,
            "coinsEarned": self.coins_earned,
            "missedTurns": self.missed_turns,
            "isEliminated": self.is_eliminated,
            "isDisconnected": self.is_disconnected,
            "capturesCount": self.captures_count,
            "finishedCount": self.finished_tokens_count
        }


class LudoGame:
    def __init__(self, room_id: str, players_data: List[Dict[str, Any]], pool_amount: int = 100):
        self.room_id = room_id
        self.pool_amount = pool_amount
        self.players: List[Player] = []
        for i, p_info in enumerate(players_data):
            player = Player(
                player_id=p_info["id"],
                name=p_info["name"],
                color_index=i if len(players_data) >= 3 else (0 if i == 0 else 2), # In 2-player mode, Red vs Yellow (opposite)
                is_bot=p_info.get("is_bot", False),
                state=p_info.get("state", "All India"),
                account_id=p_info.get("account_id") or p_info.get("accountId")
            )
            self.players.append(player)

        self.current_player_idx = 0
        self.current_dice_value = 0
        self.has_rolled = False
        self.game_over = False
        self.winner: Optional[Player] = None
        self.valid_tokens_to_move: List[int] = []
        self.logs: List[str] = ["Game started! Best of luck."]
        self.turn_timeout_seconds = 60
        self.turn_deadline = time.time() + self.turn_timeout_seconds
        self.winners_rank = 1

    @property
    def current_player(self) -> Player:
        return self.players[self.current_player_idx]

    def roll_dice(self, requesting_player_id: str, reset_missed: bool = True) -> Dict[str, Any]:
        """
        Cryptographically secure dice roll generated only on server.
        """
        if self.game_over:
            return {"error": "Game is already over"}

        if self.current_player.player_id != requesting_player_id:
            return {"error": "Not your turn"}

        if self.has_rolled:
            return {"error": "Dice already rolled for this turn"}

        if reset_missed:
            self.current_player.missed_turns = 0

        # Use secrets.randbelow for cryptographically secure random number
        self.current_dice_value = secrets.randbelow(6) + 1
        rolled_val = self.current_dice_value
        self.has_rolled = True
        self.turn_deadline = time.time() + self.turn_timeout_seconds

        log_msg = f"{self.current_player.name} ({self.current_player.color_name}) rolled a {self.current_dice_value}!"
        self.logs.append(log_msg)

        if self.current_dice_value == 6:
            self.current_player.consecutive_sixes += 1
        else:
            self.current_player.consecutive_sixes = 0

        # Three consecutive sixes penalty rule: turn forfeited
        if self.current_player.consecutive_sixes >= 3:
            self.logs.append(f"{self.current_player.name} rolled 3 sixes in a row! Turn forfeited.")
            self.current_player.consecutive_sixes = 0
            self._next_turn()
            return {
                "dice": rolled_val,
                "consecutiveSixes": 3,
                "forfeited": True,
                "validTokens": [],
                "gameState": self.to_dict()
            }

        # Calculate valid moves
        self.valid_tokens_to_move = self._get_valid_tokens_for_roll(self.current_player, self.current_dice_value)

        # If no valid moves possible, auto advance turn after brief moment
        if not self.valid_tokens_to_move:
            self.logs.append(f"No valid moves for {self.current_player.name}.")
            self._next_turn()
            return {
                "dice": rolled_val,
                "validTokens": [],
                "autoPassed": True,
                "gameState": self.to_dict()
            }

        return {
            "dice": rolled_val,
            "validTokens": self.valid_tokens_to_move,
            "autoPassed": False,
            "gameState": self.to_dict()
        }

    def _get_valid_tokens_for_roll(self, player: Player, roll: int) -> List[int]:
        valid = []
        for token in player.tokens:
            if token.is_finished:
                continue

            if token.is_in_base:
                if roll == 6:
                    valid.append(token.token_id)
            else:
                target_step = token.step + roll
                # Cannot overshoot 56 (exact number needed for home)
                if target_step <= HOME_CELL_STEP:
                    valid.append(token.token_id)

        return valid

    def move_token(self, requesting_player_id: str, token_id: int, reset_missed: bool = True) -> Dict[str, Any]:
        """
        Validate and execute token movement.
        """
        if self.game_over:
            return {"error": "Game is already over"}

        if self.current_player.player_id != requesting_player_id:
            return {"error": "Not your turn"}

        if not self.has_rolled:
            return {"error": "Must roll dice first"}

        if token_id not in self.valid_tokens_to_move:
            return {"error": "Invalid token selection for this move"}

        mover = self.current_player
        if reset_missed:
            mover.missed_turns = 0
        mover_id = mover.player_id
        mover_color = mover.color_name
        token = mover.tokens[token_id]
        from_step = token.step
        roll = self.current_dice_value
        extra_turn = False
        captured_tokens = []

        if token.is_in_base:
            # Bringing token out of base to starting cell (only on roll == 6)
            token.step = 0
            self.logs.append(f"{self.current_player.name} brought a token onto the board!")
            if roll == 6:
                extra_turn = True
        else:
            token.step += roll
            self.logs.append(f"{self.current_player.name} moved token {token_id + 1} by {roll} steps.")

            if token.is_finished:
                self.logs.append(f"🌟 {self.current_player.name}'s token reached HOME!")
                extra_turn = True

                # Check if player won
                if self.current_player.finished_tokens_count == 4:
                    self.current_player.has_won = True
                    self.current_player.rank = self.winners_rank
                    self.current_player.coins_earned = self._calculate_rank_prize(self.current_player.rank)
                    self.winners_rank += 1
                    self.logs.append(f"🏆 {self.current_player.name} finished at Rank {self.current_player.rank}!")

                    # If only 1 active player remains without finishing or elimination, game over
                    active_players = [p for p in self.players if not p.has_won and not p.is_eliminated]
                    if len(active_players) <= 1:
                        self.game_over = True
                        if active_players:
                            active_players[0].rank = self.winners_rank
                            active_players[0].coins_earned = self._calculate_rank_prize(active_players[0].rank)
                        self.winner = next((p for p in self.players if p.rank == 1), self.players[0])
                        self.logs.append("Game Over! All ranks decided.")
                        return {
                            "success": True,
                            "playerId": mover_id,
                            "color": mover_color,
                            "tokenId": token_id,
                            "fromStep": from_step,
                            "toStep": token.step,
                            "roll": roll,
                            "captured": [],
                            "extraTurn": False,
                            "gameOver": True,
                            "gameState": self.to_dict()
                        }
            else:
                # Check for captures on main track (only on non-safe cells)
                if token.is_on_track:
                    my_track_pos = token.get_track_index()
                    if my_track_pos not in SAFE_CELLS:
                        # Check opponents
                        for opp in self.players:
                            if opp.player_id == self.current_player.player_id or opp.has_won or opp.is_eliminated:
                                continue
                            for opp_token in opp.tokens:
                                if opp_token.is_on_track and opp_token.get_track_index() == my_track_pos:
                                    # Captured! Send back to base
                                    opp_token.step = -1
                                    self.current_player.captures_count += 1
                                    captured_tokens.append({
                                        "player": opp.name,
                                        "color": opp.color_name,
                                        "tokenId": opp_token.token_id
                                    })
                                    self.logs.append(f"⚔️ {self.current_player.name} captured {opp.name}'s token!")
                                    extra_turn = True

            if roll == 6:
                extra_turn = True

        self.valid_tokens_to_move = []

        if extra_turn and not self.game_over and not mover.has_won:
            self.has_rolled = False
            self.turn_deadline = time.time() + self.turn_timeout_seconds
            self.logs.append(f"{mover.name} gets a bonus roll!")
        else:
            self._next_turn()

        return {
            "success": True,
            "playerId": mover_id,
            "color": mover_color,
            "tokenId": token_id,
            "fromStep": from_step,
            "toStep": token.step,
            "roll": roll,
            "captured": captured_tokens,
            "extraTurn": extra_turn,
            "gameOver": self.game_over,
            "gameState": self.to_dict()
        }

    def _calculate_rank_prize(self, rank: int) -> int:
        """
        Compute prize coins for a given finishing rank based on player count and pool.
        """
        if rank <= 0 or self.pool_amount <= 0:
            return 0
        num_players = len(self.players)
        if num_players == 2:
            shares = {1: 1.0, 2: 0.0}
        elif num_players == 3:
            shares = {1: 0.70, 2: 0.30, 3: 0.0}
        else:
            shares = {1: 0.65, 2: 0.25, 3: 0.10, 4: 0.0}

        share = shares.get(rank, 0.0)
        if share <= 0:
            return 0

        if rank == 1:
            # Give Rank 1 any integer rounding remainder so total distributed == pool_amount
            others = sum(int(self.pool_amount * s) for r, s in shares.items() if r != 1 and s > 0)
            return max(0, self.pool_amount - others)
        return int(self.pool_amount * share)

    def eliminate_player(self, player_id: str, reason: str = "exited the match") -> Dict[str, Any]:
        """
        Remove a player from an ongoing match (manual exit or 3 consecutive missed turns).
        Entry coins are forfeited; remaining active players continue or last survivor wins.
        """
        target = next((p for p in self.players if p.player_id == player_id), None)
        if not target or target.has_won or target.is_eliminated:
            return {"error": "Player not active in match"}

        target.is_eliminated = True
        target.coins_earned = 0
        for t in target.tokens:
            if not t.is_finished:
                t.step = -1

        eliminated_count = sum(1 for p in self.players if p.is_eliminated)
        target.rank = len(self.players) - eliminated_count + 1
        self.logs.append(f"🚪 {target.name} left the match ({reason}).")

        remaining = [p for p in self.players if not p.has_won and not p.is_eliminated]
        if len(remaining) <= 1:
            self.game_over = True
            if remaining:
                survivor = remaining[0]
                survivor.rank = self.winners_rank
                survivor.coins_earned = self._calculate_rank_prize(survivor.rank)
                self.winners_rank += 1
            self.winner = next((p for p in self.players if p.rank == 1), remaining[0] if remaining else self.players[0])
            self.logs.append(f"🏆 {self.winner.name} wins the match!")
        elif self.current_player.player_id == player_id:
            self._next_turn()

        return {
            "eliminated": True,
            "playerId": player_id,
            "playerName": target.name,
            "reason": reason,
            "gameOver": self.game_over,
            "gameState": self.to_dict()
        }

    def handle_turn_timeout(self, bot_selector_fn) -> Dict[str, Any]:
        """
        Enforce 60-second turn limit: auto-play missed turn up to 2 times,
        remove player from match on the 3rd consecutive missed turn.
        """
        if self.game_over:
            return {"error": "Game is already over"}

        player = self.current_player
        player.missed_turns += 1

        if player.missed_turns >= 3:
            res = self.eliminate_player(player.player_id, reason="missed 3 turns")
            res["kicked"] = True
            return res

        roll_res = None
        move_res = None
        if not self.has_rolled:
            roll_res = self.roll_dice(player.player_id, reset_missed=False)

        if not self.game_over and self.has_rolled and self.current_player.player_id == player.player_id and self.valid_tokens_to_move:
            chosen = bot_selector_fn(self, player, self.valid_tokens_to_move, self.current_dice_value)
            move_res = self.move_token(player.player_id, chosen, reset_missed=False)

        self.logs.append(f"⏱️ {player.name} timed out! Auto-played ({player.missed_turns}/3).")
        return {
            "timeoutAutoPlay": True,
            "kicked": False,
            "playerId": player.player_id,
            "playerName": player.name,
            "missedTurns": player.missed_turns,
            "rollResult": roll_res,
            "moveResult": move_res,
            "gameState": self.to_dict()
        }

    def rebind_player_socket(self, account_id: str, new_player_id: str) -> Optional[Player]:
        for p in self.players:
            if p.account_id == account_id and not p.is_bot and not p.is_eliminated:
                p.player_id = new_player_id
                p.is_disconnected = False
                return p
        return None

    def get_leaderboard(self) -> List[Dict[str, Any]]:
        sorted_players = sorted(
            self.players,
            key=lambda p: (
                1 if p.is_eliminated else 0,
                p.rank if p.rank > 0 else 999,
                -p.finished_tokens_count
            )
        )
        return [p.to_dict() for p in sorted_players]

    def _next_turn(self):
        self.has_rolled = False
        self.current_dice_value = 0
        self.valid_tokens_to_move = []
        self.turn_deadline = time.time() + self.turn_timeout_seconds

        # Find next player who has not finished or been eliminated
        num_players = len(self.players)
        for _ in range(num_players):
            self.current_player_idx = (self.current_player_idx + 1) % num_players
            if not self.current_player.has_won and not self.current_player.is_eliminated:
                break

    def to_dict(self) -> Dict[str, Any]:
        remaining_sec = max(0, int(round(self.turn_deadline - time.time()))) if not self.game_over else 0
        return {
            "roomId": self.room_id,
            "poolAmount": self.pool_amount,
            "currentPlayerIndex": self.current_player_idx,
            "currentPlayer": self.current_player.to_dict(),
            "diceValue": self.current_dice_value,
            "hasRolled": self.has_rolled,
            "validTokens": self.valid_tokens_to_move,
            "turnTimeoutSeconds": self.turn_timeout_seconds,
            "turnRemainingSeconds": remaining_sec,
            "gameOver": self.game_over,
            "winner": self.winner.to_dict() if self.winner else None,
            "players": [p.to_dict() for p in self.players],
            "leaderboard": self.get_leaderboard(),
            "logs": self.logs[-10:],
            "safeCells": list(SAFE_CELLS)
        }

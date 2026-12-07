"""
Smart Heuristic AI Bot for Ludo
Plays intelligently in single-player or as auto-fill in multiplayer.
"""
from typing import List, Dict, Any, Optional
from game_engine import LudoGame, Player, Token, SAFE_CELLS, HOME_CELL_STEP

class LudoBotAI:
    @staticmethod
    def select_best_move(game: LudoGame, bot_player: Player, valid_token_ids: List[int], roll: int) -> int:
        """
        Evaluate candidate tokens and pick the highest scoring tactical move.
        """
        if not valid_token_ids:
            return -1

        if len(valid_token_ids) == 1:
            return valid_token_ids[0]

        best_score = -999999
        best_token_id = valid_token_ids[0]

        for token_id in valid_token_ids:
            token = bot_player.tokens[token_id]
            score = 0

            # 1. Opening from base
            if token.is_in_base and roll == 6:
                # Highly desirable to bring tokens out, especially if few are active
                active_tokens = sum(1 for t in bot_player.tokens if not t.is_in_base and not t.is_finished)
                score += 45 if active_tokens < 2 else 30

            # 2. Entering home
            elif token.step + roll == HOME_CELL_STEP:
                score += 85  # Strong reward for finishing

            else:
                target_step = token.step + roll

                # In home stretch (safe from captures)
                if target_step >= 51:
                    score += 25 + (target_step - 50) * 5
                else:
                    target_track_pos = (token.color_index * 13 + target_step) % 52

                    # 3. Capturing opponent's token
                    can_capture = False
                    if target_track_pos not in SAFE_CELLS:
                        for opp in game.players:
                            if opp.player_id == bot_player.player_id or opp.has_won:
                                continue
                            for opp_token in opp.tokens:
                                if opp_token.is_on_track and opp_token.get_track_index() == target_track_pos:
                                    can_capture = True
                                    break
                            if can_capture:
                                break

                    if can_capture:
                        score += 90

                    # 4. Landing on a safe cell
                    if target_track_pos in SAFE_CELLS:
                        score += 35

                    # 5. Escaping danger
                    curr_track_pos = token.get_track_index()
                    if curr_track_pos is not None and curr_track_pos not in SAFE_CELLS:
                        for opp in game.players:
                            if opp.player_id == bot_player.player_id or opp.has_won:
                                continue
                            for opp_token in opp.tokens:
                                if opp_token.is_on_track:
                                    opp_pos = opp_token.get_track_index()
                                    # If opponent is 1-6 steps behind
                                    dist = (curr_track_pos - opp_pos) % 52
                                    if 1 <= dist <= 6:
                                        score += 28

                    # 6. Prefer advancing tokens closer to home
                    score += token.step * 0.5

            if score > best_score:
                best_score = score
                best_token_id = token_id

        return best_token_id

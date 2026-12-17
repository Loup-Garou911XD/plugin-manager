# ba_meta require api 9
"""Two teams play chess on a board they walk around on.

Stand on one of your pieces and punch to pick it up: its legal moves
light up. Then stand on a lit square and punch to move it there. Anyone
on the team whose turn it is can move, and full rules apply: check,
checkmate, stalemate, castling, en passant, and promotion to a queen.
"""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, NamedTuple

import bascenev1 as bs
from bascenev1lib.actor.popuptext import PopupText
from bascenev1lib.gameutils import SharedObjects

if TYPE_CHECKING:
    from typing import Any, Sequence

plugman = dict(
    plugin_name='chess',
    description='Two teams play chess on a board they walk around on: stand on '
    'a piece and punch to pick it up, then stand on a lit square and punch to '
    'move it there. Full rules, with check, checkmate, castling, en passant '
    'and promotion.',
    external_url='',
    authors=[
        {
            'name': 'LoupGarou',
            'email': 'LoupGarou5418@outlook.com',
            'discord': 'loupgarou_',
            'github': 'Loup-Garou911XD',
        },
    ],
    version='1.0.0',
)


# --- The rules ---------------------------------------------------------------
#
# Squares are (file, rank) pairs from 0 to 7: (0, 0) is a1, (7, 7) is h8.
# White starts on ranks 0 and 1 and moves first.

WHITE, BLACK = 0, 1

_KNIGHT_STEPS = ((1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2))
_KING_STEPS = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))
_BISHOP_LINES = ((1, 1), (1, -1), (-1, 1), (-1, -1))
_ROOK_LINES = ((1, 0), (-1, 0), (0, 1), (0, -1))
_SLIDES = {'B': _BISHOP_LINES, 'R': _ROOK_LINES, 'Q': _BISHOP_LINES + _ROOK_LINES}

# Castling: the side, the rook's file, the files that must be empty, the
# files the king stands on or crosses (none may be attacked), and where
# the king and the rook end up.
_CASTLES = (
    ('K', 7, (5, 6), (4, 5, 6), 6, 5),
    ('Q', 0, (1, 2, 3), (4, 3, 2), 2, 3),
)


def _on_board(square: tuple[int, int]) -> bool:
    return 0 <= square[0] < 8 and 0 <= square[1] < 8


class Move(NamedTuple):
    """A move, with everything needed to show it."""

    start: tuple[int, int]
    end: tuple[int, int]
    # Where the captured piece stood: `end`, except en passant.
    captured: tuple[int, int] | None = None
    # The rook's (start, end) when castling.
    rook: tuple[tuple[int, int], tuple[int, int]] | None = None
    # The kind a pawn becomes on the last rank.
    promotion: str | None = None


class ChessRules:
    """A game of chess: the position, and the legal moves from it.

    Knows nothing about the game it's shown in, so it can be checked on
    its own.
    """

    def __init__(self) -> None:
        # Square -> (color, kind), kind being one of 'KQRBNP'.
        self.board: dict[tuple[int, int], tuple[int, str]] = {}
        for file, kind in enumerate('RNBQKBNR'):
            self.board[file, 0] = (WHITE, kind)
            self.board[file, 1] = (WHITE, 'P')
            self.board[file, 6] = (BLACK, 'P')
            self.board[file, 7] = (BLACK, kind)
        self.turn = WHITE
        # (color, 'K' or 'Q') for each castle still allowed.
        self.castling = {(WHITE, 'K'), (WHITE, 'Q'), (BLACK, 'K'), (BLACK, 'Q')}
        # The square a pawn that just moved two squares passed over.
        self.en_passant: tuple[int, int] | None = None
        # Moves since the last capture or pawn move, for the fifty-move rule.
        self.halfmoves = 0

    def copy(self) -> ChessRules:
        other = ChessRules.__new__(ChessRules)
        other.board = dict(self.board)
        other.turn = self.turn
        other.castling = set(self.castling)
        other.en_passant = self.en_passant
        other.halfmoves = self.halfmoves
        return other

    def is_attacked(self, square: tuple[int, int], by: int) -> bool:
        """Whether a piece of color `by` attacks `square`."""
        file, rank = square
        board = self.board
        pawn_rank = rank - (1 if by == WHITE else -1)
        if (board.get((file - 1, pawn_rank)) == (by, 'P')
                or board.get((file + 1, pawn_rank)) == (by, 'P')):
            return True
        for steps, kind in ((_KNIGHT_STEPS, 'N'), (_KING_STEPS, 'K')):
            for df, dr in steps:
                if board.get((file + df, rank + dr)) == (by, kind):
                    return True
        for lines, kinds in ((_BISHOP_LINES, 'BQ'), (_ROOK_LINES, 'RQ')):
            for df, dr in lines:
                target = (file + df, rank + dr)
                while _on_board(target):
                    piece = board.get(target)
                    if piece is not None:
                        if piece[0] == by and piece[1] in kinds:
                            return True
                        break
                    target = (target[0] + df, target[1] + dr)
        return False

    def in_check(self, color: int) -> bool:
        king = next(square for square, piece in self.board.items() if piece == (color, 'K'))
        return self.is_attacked(king, 1 - color)

    def _pseudo_moves(self, square: tuple[int, int]) -> list[Move]:
        """The moves the piece on `square` could make, ignoring whether
        they'd leave its own king in check.
        """
        color, kind = self.board[square]
        file, rank = square
        board = self.board
        moves: list[Move] = []

        def add(end, captured=None, rook=None):
            promotion = 'Q' if kind == 'P' and end[1] in (0, 7) else None
            moves.append(Move(square, end, captured, rook, promotion))

        if kind == 'P':
            ahead = 1 if color == WHITE else -1
            one = (file, rank + ahead)
            if _on_board(one) and one not in board:
                add(one)
                two = (file, rank + 2 * ahead)
                if rank == (1 if color == WHITE else 6) and two not in board:
                    add(two)
            for df in (-1, 1):
                target = (file + df, rank + ahead)
                if not _on_board(target):
                    continue
                piece = board.get(target)
                if piece is not None and piece[0] != color:
                    add(target, target)
                elif target == self.en_passant:
                    add(target, (file + df, rank))
        elif kind in 'NK':
            for df, dr in _KNIGHT_STEPS if kind == 'N' else _KING_STEPS:
                target = (file + df, rank + dr)
                if not _on_board(target):
                    continue
                piece = board.get(target)
                if piece is None:
                    add(target)
                elif piece[0] != color:
                    add(target, target)
            home = 0 if color == WHITE else 7
            if kind == 'K' and square == (4, home):
                for side, rook_file, empty, crossed, king_to, rook_to in _CASTLES:
                    if ((color, side) in self.castling
                            and board.get((rook_file, home)) == (color, 'R')
                            and all((f, home) not in board for f in empty)
                            and not any(self.is_attacked((f, home), 1 - color)
                                        for f in crossed)):
                        add((king_to, home), rook=((rook_file, home), (rook_to, home)))
        else:
            for df, dr in _SLIDES[kind]:
                target = (file + df, rank + dr)
                while _on_board(target):
                    piece = board.get(target)
                    if piece is None:
                        add(target)
                    else:
                        if piece[0] != color:
                            add(target, target)
                        break
                    target = (target[0] + df, target[1] + dr)
        return moves

    def legal_moves(self, square: tuple[int, int]) -> list[Move]:
        """The legal moves of the piece on `square`, if it's its turn."""
        piece = self.board.get(square)
        if piece is None or piece[0] != self.turn:
            return []
        legal = []
        for move in self._pseudo_moves(square):
            after = self.copy()
            after.play(move)
            if not after.in_check(piece[0]):
                legal.append(move)
        return legal

    def all_legal_moves(self) -> list[Move]:
        return [move
                for square, piece in list(self.board.items()) if piece[0] == self.turn
                for move in self.legal_moves(square)]

    def play(self, move: Move) -> None:
        """Make `move`, which must be one of legal_moves()."""
        board = self.board
        color, kind = board.pop(move.start)
        if move.captured is not None:
            board.pop(move.captured)
        board[move.end] = (color, move.promotion or kind)
        if move.rook is not None:
            board[move.rook[1]] = board.pop(move.rook[0])

        # Castling rights go when the king moves, or a rook leaves or is
        # taken on its corner.
        if kind == 'K':
            self.castling -= {(color, 'K'), (color, 'Q')}
        for corner, right in (((7, 0), (WHITE, 'K')), ((0, 0), (WHITE, 'Q')),
                              ((7, 7), (BLACK, 'K')), ((0, 7), (BLACK, 'Q'))):
            if corner in (move.start, move.end):
                self.castling.discard(right)

        self.en_passant = None
        if kind == 'P' and abs(move.end[1] - move.start[1]) == 2:
            self.en_passant = (move.start[0], (move.start[1] + move.end[1]) // 2)
        self.halfmoves = 0 if kind == 'P' or move.captured is not None else self.halfmoves + 1
        self.turn = 1 - color

    def outcome(self) -> tuple[str, int | None] | None:
        """How the game has ended, if it has: a reason and the winning
        color (None for a draw).
        """
        if not self.all_legal_moves():
            if self.in_check(self.turn):
                return 'checkmate', 1 - self.turn
            return 'stalemate', None
        if self.halfmoves >= 100:
            return 'fifty moves without a capture or a pawn move', None
        # Neither side can mate with only a king and at most one knight or
        # bishop.
        others = [kind for _, kind in self.board.values() if kind != 'K']
        if len(others) <= 1 and all(kind in 'NB' for kind in others):
            return 'not enough pieces left to checkmate', None
        return None


# --- The board ---------------------------------------------------------------

SQUARE_SIZE = 1.5
# Height of the board's surface, where players stand.
BOARD_TOP = 0.8


def square_center(square: tuple[int, int], height: float = BOARD_TOP) -> tuple[float, float, float]:
    """The world position of a square. White's side (rank 0) is nearest the
    camera, with the a-file on the left.
    """
    return ((square[0] - 3.5) * SQUARE_SIZE, height, (3.5 - square[1]) * SQUARE_SIZE)


def square_at(position: Sequence[float]) -> tuple[int, int] | None:
    """The square under a world position, if any."""
    square = (round(position[0] / SQUARE_SIZE + 3.5), round(3.5 - position[2] / SQUARE_SIZE))
    return square if _on_board(square) else None


class ChessBoardDefs:
    """Where things are on the Chess Board map."""

    points: dict[str, tuple[float, ...]] = {}
    boxes: dict[str, tuple[float, ...]] = {}
    # One team waits on each side of the board, on the border.
    points['spawn1'] = (0.0, BOARD_TOP + 0.5, 6.75) + (4.0, 0.0, 0.3)
    points['spawn2'] = (0.0, BOARD_TOP + 0.5, -6.75) + (4.0, 0.0, 0.3)
    points['ffa_spawn1'] = points['spawn1']
    points['ffa_spawn2'] = points['spawn2']
    boxes['area_of_interest_bounds'] = (0.0, 2.0, 0.0) + (0.0, 0.0, 0.0) + (16.0, 6.0, 16.0)
    boxes['map_bounds'] = (0.0, 5.0, 0.0) + (0.0, 0.0, 0.0) + (30.0, 14.0, 30.0)


class ChessBoardMap(bs.Map):
    """An eight by eight board on The Pad's scenery."""

    defs = ChessBoardDefs()
    name = 'Chess Board'

    @classmethod
    def get_play_types(cls) -> list[str]:
        # Only the chess game uses it.
        return []

    @classmethod
    def get_preview_texture_name(cls) -> str:
        return 'achievementOffYouGo'

    @classmethod
    def on_preload(cls) -> Any:
        return {
            'square_mesh': bs.getmesh('powerupSimple'),
            'dark_tex': bs.gettexture('bg'),
            'light_tex': bs.gettexture('bar'),
            'trees_mesh': bs.getmesh('trees'),
            'trees_tex': bs.gettexture('treesColor'),
            'bg_mesh': bs.getmesh('thePadBG'),
            'bg_tex': bs.gettexture('menuBG'),
            'level_tex': bs.gettexture('thePadLevelColor'),
            'vr_bottom_mesh': bs.getmesh('thePadVRFillBottom'),
            'vr_top_mesh': bs.getmesh('thePadVRFillTop'),
        }

    def __init__(self) -> None:
        super().__init__()
        shared = SharedObjects.get()
        data = self.preloaddata

        gnode = bs.getactivity().globalsnode
        gnode.tint = (1.14, 1.1, 1.0)
        gnode.ambient_color = (1.06, 1.04, 1.03)
        gnode.vignette_outer = (0.45, 0.55, 0.54)
        gnode.vignette_inner = (0.99, 0.98, 0.98)
        gnode.vr_camera_offset = (0, -0.8, -1.1)
        gnode.vr_near_clip = 0.5

        # Scenery.
        bs.newnode('terrain', attrs={
            'mesh': data['vr_bottom_mesh'], 'lighting': False, 'vr_only': True,
            'color_texture': data['level_tex']})
        bs.newnode('terrain', attrs={
            'mesh': data['vr_top_mesh'], 'lighting': False, 'vr_only': True,
            'color_texture': data['bg_tex']})
        bs.newnode('terrain', attrs={
            'mesh': data['trees_mesh'], 'lighting': False, 'reflection': 'char',
            'reflection_scale': [0.1], 'color_texture': data['trees_tex']})
        bs.newnode('terrain', attrs={
            'mesh': data['bg_mesh'], 'color': (0.92, 0.91, 0.9), 'lighting': False,
            'background': True, 'color_texture': data['bg_tex']})

        # The squares are only for show and nothing collides with them;
        # players stand on one floor that covers the board and its border.
        no_collide = bs.Material()
        no_collide.add_actions(actions=('modify_part_collision', 'collide', False))
        for file in range(8):
            for rank in range(8):
                dark = (file + rank) % 2 == 0
                bs.newnode('prop', attrs={
                    'body': 'puck',
                    'position': square_center((file, rank), 0.0),
                    'mesh': data['square_mesh'],
                    'mesh_scale': 2.5,
                    'body_scale': 2.5,
                    'shadow_size': 0.5,
                    'gravity_scale': 0.0,
                    'color_texture': data['dark_tex' if dark else 'light_tex'],
                    'reflection': 'soft',
                    'reflection_scale': [0.2],
                    'is_area_of_interest': True,
                    'materials': [no_collide],
                })

        # A border to wait on, one square and a half wide.
        border = 8 * SQUARE_SIZE + 4.5
        bs.newnode('locator', attrs={
            'shape': 'box', 'position': (0, BOARD_TOP - 0.15, 0), 'color': (0.3, 0.18, 0.1),
            'opacity': 1, 'draw_beauty': True, 'additive': False,
            'size': (border, 0.3, border)})
        floor = bs.Material()
        floor.add_actions(
            conditions=('they_have_material', shared.player_material),
            actions=(('modify_part_collision', 'collide', True),
                     ('modify_part_collision', 'physical', True)))
        bs.newnode('region', attrs={
            'position': (0, BOARD_TOP - 0.5, 0), 'scale': (border, 1.0, border), 'type': 'box',
            'materials': [shared.footing_material, floor]})


bs.register_map(ChessBoardMap)


# --- The game ----------------------------------------------------------------

# Unicode chess pieces, drawn in each team's color.
GLYPHS = {'K': '♚', 'Q': '♛', 'R': '♜', 'B': '♝', 'N': '♞', 'P': '♟'}
NAMES = {'K': 'King', 'Q': 'Queen', 'R': 'Rook', 'B': 'Bishop', 'N': 'Knight', 'P': 'Pawn'}
MOVE_TIME = 0.25  # seconds a piece takes to slide


def _team_name(team: Team) -> str:
    """A team's name as plain text, to put in a sentence. It's an Lstr or,
    from 1.8, a LangStr, and both evaluate to one.
    """
    name = team.name
    return name if isinstance(name, str) else name.evaluate()


class Player(bs.Player['Team']):
    """A player in the chess game."""

    def __init__(self) -> None:
        # The ring marking the square the player stands on.
        self.marker: bs.Node | None = None


class Team(bs.Team[Player]):
    """A team in the chess game."""


class PieceNodes:
    """What shows one piece: its glyph, and a disc under it."""

    def __init__(self, square: tuple[int, int], kind: str, color: Sequence[float]) -> None:
        self.glyph = bs.newnode('text', attrs={
            'text': GLYPHS[kind], 'in_world': True, 'position': square_center(square, BOARD_TOP + 0.75),
            'scale': 0.045, 'color': color, 'shadow': 1.0, 'flatness': 1.0,
            'h_align': 'center', 'v_align': 'center'})
        self.disc = bs.newnode('locator', attrs={
            'shape': 'circle', 'position': square_center(square, BOARD_TOP + 0.02),
            'color': color, 'opacity': 0.8, 'draw_beauty': True, 'additive': False,
            'size': [1.0]})

    def slide(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        for node, height in ((self.glyph, BOARD_TOP + 0.75), (self.disc, BOARD_TOP + 0.02)):
            bs.animate_array(node, 'position', 3, {
                0.0: square_center(start, height), MOVE_TIME: square_center(end, height)})

    def remove(self) -> None:
        for node in (self.glyph, self.disc):
            if node:
                node.delete()


# ba_meta export bascenev1.GameActivity
class ChessGame(bs.TeamGameActivity[Player, Team]):
    """Chess for two teams, played by walking around the board."""

    name = 'Chess'
    description = 'Checkmate the other team.'
    available_settings = [
        bs.IntChoiceSetting(
            'Time Per Move',
            choices=[('None', 0), ('30 Seconds', 30), ('1 Minute', 60), ('2 Minutes', 120)],
            default=0,
        ),
        bs.BoolSetting('Epic Mode', default=False),
    ]
    allow_mid_activity_joins = True

    @classmethod
    def supports_session_type(cls, sessiontype: type[bs.Session]) -> bool:
        # One team plays white and the other black.
        return issubclass(sessiontype, bs.DualTeamSession)

    @classmethod
    def get_supported_maps(cls, sessiontype: type[bs.Session]) -> list[str]:
        return ['Chess Board']

    def __init__(self, settings: dict) -> None:
        super().__init__(settings)
        self._time_per_move = int(settings['Time Per Move'])
        self.slow_motion = bool(settings['Epic Mode'])
        self.default_music = bs.MusicType.EPIC if self.slow_motion else bs.MusicType.TO_THE_DEATH
        self._rules = ChessRules()
        self._pieces: dict[tuple[int, int], PieceNodes] = {}
        self._selected: tuple[int, int] | None = None
        self._targets: dict[tuple[int, int], Move] = {}
        self._highlights: list[bs.Node] = []
        self._last_move: list[bs.Node] = []
        self._time_left = 0
        self._move_timer: bs.Timer | None = None
        self._marker_timer: bs.Timer | None = None
        self._status: bs.Node | None = None
        self._over = False
        self._select_sound = bs.getsound('blip')
        self._deselect_sound = bs.getsound('swip')
        self._move_sound = bs.getsound('click01')
        self._capture_sound = bs.getsound('dingSmall')
        self._error_sound = bs.getsound('error')
        self._check_sound = bs.getsound('dingSmallHigh')

    def get_instance_description(self) -> str | Sequence:
        return 'Checkmate the other team.'

    def get_instance_description_short(self) -> str | Sequence:
        return 'checkmate the other team'

    # Team 0 plays white and moves first.
    def _side(self, team: Team) -> int:
        return WHITE if team is self.teams[0] else BLACK

    def _team(self, side: int) -> Team:
        return self.teams[0 if side == WHITE else 1]

    def on_begin(self) -> None:
        super().on_begin()
        for square, (side, kind) in self._rules.board.items():
            self._pieces[square] = PieceNodes(square, kind, self._team(side).color)
        self._status = bs.newnode('text', attrs={
            'v_attach': 'top', 'h_attach': 'center', 'h_align': 'center', 'v_align': 'center',
            'position': (0, -70), 'scale': 1.3, 'shadow': 1.0, 'flatness': 1.0,
            'color': (1, 1, 1)})
        self._marker_timer = bs.Timer(0.1, self._update_markers, repeat=True)
        self._start_turn()

    def spawn_player(self, player: Player) -> bs.Actor:
        position = self.map.get_start_position(0 if self._side(player.team) == WHITE else 1)
        spaz = self.spawn_player_spaz(player, position)
        # Punching picks pieces and moves them; bombs and grabbing are off.
        spaz.connect_controls_to_player(enable_punch=False, enable_bomb=False, enable_pickup=False)
        player.assigninput(bs.InputType.PUNCH_PRESS, functools.partial(self._on_punch, player))
        return spaz

    def handlemessage(self, msg: Any) -> Any:
        if isinstance(msg, bs.PlayerDiedMessage):
            # Falling off the board isn't the end of anything.
            super().handlemessage(msg)
            self.respawn_player(msg.getplayer(Player), respawn_time=1.0)
            return None
        return super().handlemessage(msg)

    def on_player_leave(self, player: Player) -> None:
        super().on_player_leave(player)
        if player.marker:
            player.marker.delete()
        if self._over:
            return
        # A team nobody's left on loses.
        for team in self.teams:
            if not [p for p in team.players if p is not player]:
                self._finish(1 - self._side(team), f'The {_team_name(team)} team left')
                return

    def _update_markers(self) -> None:
        """Ring the square each player stands on, so they can see what a
        punch will do.
        """
        for player in self.players:
            square = None
            if player.is_alive() and player.actor and player.actor.node:
                square = square_at(player.actor.node.position)
            if square is None:
                if player.marker:
                    player.marker.delete()
                    player.marker = None
                continue
            position = square_center(square, BOARD_TOP + 0.03)
            if not player.marker:
                player.marker = bs.newnode('locator', attrs={
                    'shape': 'circleOutline', 'position': position, 'color': player.team.color,
                    'opacity': 1.0, 'draw_beauty': True, 'additive': True, 'size': [1.35]})
            else:
                player.marker.position = position

    def _on_punch(self, player: Player) -> None:
        if self._over or not player.is_alive() or not player.actor or not player.actor.node:
            return
        node = player.actor.node
        side = self._side(player.team)
        if side != self._rules.turn:
            self._tell(node.position,
                       f"It's the {_team_name(self._team(self._rules.turn))} team's turn")
            return
        square = square_at(node.position)
        if square is None:
            self._tell(node.position, 'Stand on a square and punch')
            return
        if square in self._targets:
            self._make_move(self._targets[square])
            return
        piece = self._rules.board.get(square)
        if piece is None or piece[0] != side or square == self._selected:
            if self._selected is not None:
                self._deselect_sound.play()
            self._clear_selection()
            return
        moves = self._rules.legal_moves(square)
        if not moves:
            self._clear_selection()
            self._tell(node.position, f'That {NAMES[piece[1]].lower()} has no moves')
            return
        self._select(square, moves)

    def _tell(self, position: Sequence[float], text: str) -> None:
        self._error_sound.play()
        PopupText(text, position=(position[0], position[1] + 1.2, position[2]),
                  color=(1, 0.8, 0.3, 1), scale=1.2).autoretain()

    def _select(self, square: tuple[int, int], moves: list[Move]) -> None:
        self._clear_selection()
        self._selected = square
        self._targets = {move.end: move for move in moves}
        self._select_sound.play()
        self._highlights.append(self._ring(square, (1, 1, 0.2), 1.45))
        for move in moves:
            if move.captured is not None:
                self._highlights.append(self._ring(move.end, (1, 0.2, 0.2), 1.45))
            else:
                self._highlights.append(bs.newnode('locator', attrs={
                    'shape': 'circle', 'position': square_center(move.end, BOARD_TOP + 0.03),
                    'color': (0.2, 1, 0.3), 'opacity': 0.6, 'draw_beauty': True,
                    'additive': True, 'size': [0.6]}))

    @staticmethod
    def _ring(square: tuple[int, int], color: Sequence[float], size: float) -> bs.Node:
        return bs.newnode('locator', attrs={
            'shape': 'circleOutline', 'position': square_center(square, BOARD_TOP + 0.04),
            'color': color, 'opacity': 1.0, 'draw_beauty': True, 'additive': True,
            'size': [size]})

    def _clear_selection(self) -> None:
        for node in self._highlights:
            if node:
                node.delete()
        self._highlights.clear()
        self._selected = None
        self._targets = {}

    def _make_move(self, move: Move) -> None:
        mover = self._rules.turn
        self._rules.play(move)
        self._clear_selection()

        if move.captured is not None:
            self._pieces.pop(move.captured).remove()
            self._capture_sound.play()
        else:
            self._move_sound.play()
        piece = self._pieces.pop(move.start)
        piece.slide(move.start, move.end)
        self._pieces[move.end] = piece
        if move.rook is not None:
            rook = self._pieces.pop(move.rook[0])
            rook.slide(*move.rook)
            self._pieces[move.rook[1]] = rook
        if move.promotion is not None:
            piece.glyph.text = GLYPHS[move.promotion]

        for node in self._last_move:
            if node:
                node.delete()
        self._last_move = [
            bs.newnode('locator', attrs={
                'shape': 'box', 'position': square_center(square, BOARD_TOP + 0.01),
                'color': (1, 1, 0.3), 'opacity': 0.25, 'draw_beauty': True, 'additive': True,
                'size': (SQUARE_SIZE * 0.95, 0.02, SQUARE_SIZE * 0.95)})
            for square in (move.start, move.end)]

        outcome = self._rules.outcome()
        if outcome is not None:
            reason, winner = outcome
            if reason == 'checkmate':
                self._finish(winner, f'Checkmate! The {_team_name(self._team(mover))} team wins')
            elif reason == 'stalemate':
                self._finish(None, 'Stalemate: a draw')
            else:
                self._finish(None, f'Draw: {reason}')
            return
        self._start_turn()

    def _start_turn(self) -> None:
        self._time_left = self._time_per_move
        self._move_timer = (bs.Timer(1.0, self._tick, repeat=True)
                            if self._time_per_move else None)
        if self._rules.in_check(self._rules.turn):
            self._check_sound.play()
        self._update_status()

    def _tick(self) -> None:
        if self._over:
            return
        self._time_left -= 1
        if self._time_left <= 0:
            loser = self._team(self._rules.turn)
            self._finish(1 - self._rules.turn, f'The {_team_name(loser)} team ran out of time')
            return
        self._update_status()

    def _update_status(self) -> None:
        if not self._status:
            return
        team = self._team(self._rules.turn)
        text = f'{_team_name(team)} team to move'
        if self._rules.in_check(self._rules.turn):
            text += ': check!'
        if self._time_per_move:
            text += f'   {self._time_left // 60}:{self._time_left % 60:02d}'
        self._status.text = text
        self._status.color = team.color

    def _finish(self, winner: int | None, message: str) -> None:
        if self._over:
            return
        self._over = True
        self._move_timer = None
        self._clear_selection()
        if self._status:
            self._status.text = message
            self._status.color = (1, 1, 1) if winner is None else self._team(winner).color
        bs.broadcastmessage(message, color=(1, 1, 1)
                            if winner is None else self._team(winner).color)
        results = bs.GameResults()
        for team in self.teams:
            results.set_team_score(
                team, 1 if winner is not None and self._side(team) == winner else 0)
        bs.timer(3.0, functools.partial(self.end, results=results))

    def end_game(self) -> None:
        # Ended from outside, say by the host: nobody wins.
        if not self._over:
            self._finish(None, 'Game ended')

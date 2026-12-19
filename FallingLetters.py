#!/usr/bin/env python3
"""
FALLING LETTERS - a terminal typing game.

NOTE: AI Wrote this code, but tested by me.

Letters rain down from the top of the screen. Type them before they hit
the ground. Every 20 hits the level goes up and things get faster.

Run:   python3 falling_letters.py
Keys:  a-z  shoot the lowest matching letter
       SPACE pause / resume
       ESC   quit

High scores are stored inside this very file (the SCORES block below).
Python loads the whole script into memory at launch, so the game can
safely rewrite its own file while running. The file must be writable.
"""
import ast
import curses
import getpass
import os
import random
import re
import shutil
import socket
import string
import tempfile
import time

os.environ.setdefault("ESCDELAY", "25")  # make ESC respond instantly

# >>> SCORES >>>
SCORES = []
# <<< SCORES <<<

MAX_SCORES = 10
SCORE_BLOCK_RE = re.compile(r"^# >>> SCORES >>>\n(.*?)^# <<< SCORES <<<$", re.S | re.M)
FPS = 30
HITS_PER_LEVEL = 20
MIN_W, MIN_H = 48, 16

# name: (lives, seconds to fall the full screen at level 1, seconds between spawns)
DIFFICULTIES = {
    "1": ("Easy", 7, 7.0, 1.6),
    "2": ("Normal", 5, 5.0, 1.2),
    "3": ("Hard", 3, 3.5, 0.9),
}

# color pair ids
C_SAFE, C_WARN, C_DANGER, C_HUD, C_HIT, C_TITLE, C_DIM = range(1, 8)


# ---------------------------------------------------------------- helpers
def player_id():
    try:
        user = getpass.getuser()
    except Exception:
        user = "player"
    host = socket.gethostname().split(".")[0] or "localhost"
    return f"{user}@{host}"


def script_path():
    return os.path.realpath(__file__)


def parse_scores(src):
    """Pull the SCORES list out of the script's source text."""
    m = SCORE_BLOCK_RE.search(src)
    if not m:
        return None, []
    try:
        value = m.group(1).split("=", 1)[1]
        return m, [e for e in ast.literal_eval(value.strip()) if isinstance(e, dict)]
    except (IndexError, ValueError, SyntaxError):
        return m, []


def load_scores():
    try:
        with open(script_path(), encoding="utf-8") as f:
            return parse_scores(f.read())[1]
    except OSError:
        return list(SCORES)


def save_score(entry):
    """Add an entry to the SCORES block inside this file.
    Returns (top_scores, rank or None, error message or None)."""
    path = script_path()
    try:
        with open(path, encoding="utf-8") as f:
            src = f.read()
        m, scores = parse_scores(src)       # re-read: another game may have saved meanwhile
        if m is None:
            return load_scores(), None, "score block missing from script"
        scores.append(entry)
        scores.sort(key=lambda e: (-e.get("score", 0), e.get("date", "")))
        scores = scores[:MAX_SCORES]
        rank = next((i + 1 for i, e in enumerate(scores) if e is entry), None)
        block = "SCORES = [\n" + "".join(f"    {e!r},\n" for e in scores) + "]\n"
        new_src = src[:m.start(1)] + block + src[m.end(1):]
        # write to a temp file, then swap it in atomically: a crash can't corrupt the game
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".fl_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(new_src)
            shutil.copymode(path, tmp)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return scores, rank, None
    except OSError as e:
        return load_scores(), None, f"could not save score ({e.strerror})"


def draw_board(scr, y, scores, max_rows, highlight=None):
    """Draw the leaderboard; returns the number of rows used."""
    if max_rows <= 0:
        return 0
    if not scores:
        center(scr, y, "No scores yet - be the first!", curses.color_pair(C_DIM))
        return 1
    rows = 0
    for i, e in enumerate(scores[:max_rows]):
        line = (f"{i + 1:>2}. {str(e.get('player', '?'))[:18]:<18} {e.get('score', 0):>6}"
                f"  {str(e.get('difficulty', ''))[:6]:<6} {str(e.get('date', ''))[:10]}")
        attr = curses.color_pair(C_TITLE) | curses.A_BOLD | curses.A_REVERSE if i + 1 == highlight \
            else curses.color_pair(C_SAFE if i == 0 else C_HUD)
        center(scr, y + i, f"{line:<46}", attr)
        rows += 1
    return rows


def put(scr, y, x, text, attr=0):
    """addstr that never crashes on edges or tiny terminals."""
    h, w = scr.getmaxyx()
    if y < 0 or y >= h or x < 0 or x >= w:
        return
    room = w - x - (1 if y == h - 1 else 0)  # bottom-right cell is off-limits
    if room <= 0:
        return
    try:
        scr.addstr(y, x, text[:room], attr)
    except curses.error:
        pass


def center(scr, y, text, attr=0):
    _, w = scr.getmaxyx()
    put(scr, y, max(0, (w - len(text)) // 2), text, attr)


def init_colors():
    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except curses.error:
        bg = curses.COLOR_BLACK
    curses.init_pair(C_SAFE, curses.COLOR_GREEN, bg)
    curses.init_pair(C_WARN, curses.COLOR_YELLOW, bg)
    curses.init_pair(C_DANGER, curses.COLOR_RED, bg)
    curses.init_pair(C_HUD, curses.COLOR_CYAN, bg)
    curses.init_pair(C_HIT, curses.COLOR_MAGENTA, bg)
    curses.init_pair(C_TITLE, curses.COLOR_YELLOW, bg)
    curses.init_pair(C_DIM, curses.COLOR_BLUE, bg)


def too_small(scr):
    h, w = scr.getmaxyx()
    if h >= MIN_H and w >= MIN_W:
        return False
    scr.erase()
    put(scr, 0, 0, f"Terminal too small ({w}x{h}).")
    put(scr, 1, 0, f"Need at least {MIN_W}x{MIN_H}.")
    put(scr, 2, 0, "Resize or press ESC.")
    scr.refresh()
    return True


# ---------------------------------------------------------------- game
TICK = 1.0 / FPS      # fixed simulation step, independent of drawing speed
TILE_W = 3            # each letter is drawn as a " A " tile
COL_GAP = 4           # distance between possible columns


class Letter:
    __slots__ = ("ch", "x", "y")

    def __init__(self, ch, x):
        self.ch, self.x, self.y = ch, x, 1   # whole rows only: no sub-row jitter


class Game:
    def __init__(self, scr, diff_key):
        self.scr = scr
        self.diff_name, self.lives, self.base_fall, self.base_spawn = DIFFICULTIES[diff_key]
        self.letters = []
        self.effects = []          # (x, y, expires_at, text, color)
        self.score = self.hits = self.misses = self.typos = 0
        self.combo = self.best_combo = 0
        self.level = 1
        self.spawn_timer = 0.5
        self.step_counter = 0      # frames since all letters last dropped a row
        self.play_time = 0.0
        self.paused = False
        self.ground_flash_until = 0.0
        self.banner = ("LEVEL 1", time.monotonic() + 1.2)

    # -- dimensions
    @property
    def h(self):
        return self.scr.getmaxyx()[0]

    @property
    def w(self):
        return self.scr.getmaxyx()[1]

    @property
    def ground(self):
        return self.h - 2   # row of the ground line

    # -- difficulty curve
    def fall_seconds(self):
        return max(1.2, self.base_fall * 0.9 ** (self.level - 1))

    def spawn_interval(self):
        return max(0.22, self.base_spawn * 0.9 ** (self.level - 1))

    def frames_per_row(self):
        """Whole number of frames between row drops -> perfectly even rhythm."""
        rows = max(1, self.ground - 1)
        return max(2, round(FPS * self.fall_seconds() / rows))

    # -- spawning
    def spawn(self):
        busy = {l.x for l in self.letters if l.y < 3}
        cols = [x for x in range(1, self.w - TILE_W, COL_GAP) if x not in busy]
        if not cols:
            return
        on_screen = {l.ch for l in self.letters}
        pool = [c for c in string.ascii_lowercase if c not in on_screen] or list(string.ascii_lowercase)
        self.letters.append(Letter(random.choice(pool), random.choice(cols)))

    # -- input
    def handle_input(self):
        now = time.monotonic()
        while True:
            k = self.scr.getch()
            if k == -1:
                return True
            if k == 27:                       # ESC
                return False
            if k == curses.KEY_RESIZE:
                self.letters = [l for l in self.letters if l.x + TILE_W < self.w]
                continue
            if k == ord(" "):
                self.paused = not self.paused
                continue
            if self.paused or not (0 <= k < 256):
                continue
            ch = chr(k).lower()
            if ch not in string.ascii_lowercase:
                continue
            targets = [l for l in self.letters if l.ch == ch]
            if targets:
                t = max(targets, key=lambda l: l.y)     # lowest one first
                self.letters.remove(t)
                self.hits += 1
                self.combo += 1
                self.best_combo = max(self.best_combo, self.combo)
                mult = 1 + self.combo // 10
                gained = 10 * self.level * mult
                self.score += gained
                self.effects.append((t.x, t.y, now + 0.2, "***", C_HIT))
                self.effects.append((t.x, t.y + 1, now + 0.4, f"+{gained}", C_HIT))
                new_level = 1 + self.hits // HITS_PER_LEVEL
                if new_level > self.level:
                    self.level = new_level
                    self.banner = (f"LEVEL {self.level}", now + 1.2)
                    if self.level % 3 == 0:
                        self.lives += 1
                        self.banner = (f"LEVEL {self.level}  +1 LIFE", now + 1.5)
            else:
                self.typos += 1
                self.combo = 0
                self.score = max(0, self.score - 5)

    # -- simulation
    def tick(self):
        """One fixed simulation step. All letters drop together, one row at a time."""
        now = time.monotonic()
        self.play_time += TICK
        self.spawn_timer -= TICK
        if self.spawn_timer <= 0:
            self.spawn()
            self.spawn_timer = self.spawn_interval() * random.uniform(0.7, 1.3)
        self.step_counter += 1
        if self.step_counter < self.frames_per_row():
            return
        self.step_counter = 0
        survivors = []
        for l in self.letters:
            l.y += 1
            if l.y >= self.ground:
                self.lives -= 1
                self.misses += 1
                self.combo = 0
                self.ground_flash_until = now + 0.3
                self.effects.append((l.x, self.ground - 1, now + 0.6, f"X{l.ch.upper()}X", C_DANGER))
            else:
                survivors.append(l)
        self.letters = survivors

    # -- drawing
    def draw(self):
        scr, now = self.scr, time.monotonic()
        scr.erase()
        hud = curses.color_pair(C_HUD) | curses.A_BOLD
        hearts = "<3 " * self.lives
        put(scr, 0, 1, f"Score {self.score}", hud)
        put(scr, 0, 16, f"Level {self.level}", hud)
        put(scr, 0, 27, f"Combo x{1 + self.combo // 10} ({self.combo})", hud)
        put(scr, 0, max(1, self.w - len(hearts) - 1), hearts, curses.color_pair(C_DANGER) | curses.A_BOLD)

        g = self.ground
        self.effects = [e for e in self.effects if e[2] > now]
        for x, y, _, txt, c in self.effects:
            put(scr, y, x, txt, curses.color_pair(c) | curses.A_BOLD)

        for l in self.letters:          # letters drawn last so effects never hide them
            frac = l.y / g
            color = C_SAFE if frac < 0.5 else C_WARN if frac < 0.8 else C_DANGER
            put(scr, l.y, l.x, f" {l.ch.upper()} ", curses.color_pair(color) | curses.A_BOLD | curses.A_REVERSE)

        ground_attr = curses.color_pair(C_DANGER if now < self.ground_flash_until else C_DIM)
        put(scr, g, 0, "=" * self.w, ground_attr | curses.A_BOLD)
        put(scr, g + 1, 1, f"{self.diff_name}  |  SPACE pause  ESC quit", curses.color_pair(C_DIM))

        text, until = self.banner
        if now < until:
            center(scr, self.h // 2, f"  {text}  ", curses.color_pair(C_TITLE) | curses.A_BOLD | curses.A_REVERSE)
        if self.paused:
            center(scr, self.h // 2, "  PAUSED - press SPACE  ", curses.color_pair(C_TITLE) | curses.A_REVERSE)
        scr.refresh()

    def run(self):
        """Returns True if the game ended naturally, False if the player quit."""
        # Fixed-timestep loop: the game advances in exact TICK steps based on the
        # real clock, so a slow terminal redraw never slows down or speeds up letters.
        last = time.monotonic()
        acc = 0.0
        while True:
            start = time.monotonic()
            acc += start - last
            last = start
            if too_small(self.scr):
                acc = 0.0
                if self.scr.getch() == 27:
                    return False
                time.sleep(TICK)
                continue
            if not self.handle_input():
                return False
            if self.paused:
                acc = 0.0
            else:
                steps = 0
                while acc >= TICK and steps < 5:
                    self.tick()
                    acc -= TICK
                    steps += 1
                if steps == 5:          # machine fell far behind: drop the backlog
                    acc = 0.0
            self.draw()
            if self.lives <= 0:
                return True
            time.sleep(max(0.0, TICK - acc - (time.monotonic() - start)))


# ---------------------------------------------------------------- screens
def title_screen(scr, scores, me):
    scr.nodelay(False)
    while True:
        scr.erase()
        if not too_small(scr):
            h = scr.getmaxyx()[0]
            board_rows = max(1, min(len(scores), MAX_SCORES, h - 17))
            top = max(0, (h - (15 + board_rows)) // 2)
            title = curses.color_pair(C_TITLE) | curses.A_BOLD
            center(scr, top, "F A L L I N G   L E T T E R S", title)
            center(scr, top + 1, "~" * 29, curses.color_pair(C_DIM))
            center(scr, top + 2, f"Playing as {me}", curses.color_pair(C_DIM))
            center(scr, top + 4, "Type the letters before they hit the ground.")
            center(scr, top + 5, "Wrong keys cost points and break your combo.")
            center(scr, top + 7, "Choose difficulty:", curses.A_BOLD)
            for i, (k, (name, lives, *_)) in enumerate(DIFFICULTIES.items()):
                center(scr, top + 8 + i, f"[{k}] {name:<7} {lives} lives", curses.color_pair(C_HUD))
            center(scr, top + 12, "- HIGH SCORES -", curses.color_pair(C_TITLE) | curses.A_BOLD)
            used = draw_board(scr, top + 13, scores, board_rows)
            center(scr, top + 14 + used, "ESC to quit", curses.color_pair(C_DIM))
            scr.refresh()
        k = scr.getch()
        if k == 27 or k in (ord("q"), ord("Q")):
            return None
        if 0 <= k < 256 and chr(k) in DIFFICULTIES:
            return chr(k)


def game_over_screen(scr, game, scores, rank, save_error):
    scr.nodelay(False)
    curses.flushinp()
    time.sleep(0.6)            # avoid accidental key presses carrying over
    curses.flushinp()
    total_keys = game.hits + game.typos
    accuracy = 100 * game.hits / total_keys if total_keys else 0
    lpm = game.hits / (game.play_time / 60) if game.play_time > 1 else 0
    while True:
        scr.erase()
        if not too_small(scr):
            h = scr.getmaxyx()[0]
            stats = [
                f"Level {game.level}   Hits {game.hits}   Missed {game.misses}",
                f"Accuracy {accuracy:.0f}%   Best combo {game.best_combo}   {lpm:.0f} letters/min",
            ]
            board_rows = max(1, min(len(scores), MAX_SCORES, h - 11))
            top = max(0, (h - (10 + board_rows)) // 2)
            center(scr, top, "G A M E   O V E R", curses.color_pair(C_DANGER) | curses.A_BOLD)
            center(scr, top + 2, f"Score: {game.score}", curses.A_BOLD)
            if save_error:
                msg, attr = save_error, curses.color_pair(C_DANGER)
            elif game.score == 0:
                msg, attr = "No points - nothing saved.", curses.color_pair(C_DIM)
            elif rank == 1:
                msg, attr = "*** NEW HIGH SCORE! ***", curses.color_pair(C_TITLE) | curses.A_BOLD
            elif rank:
                msg, attr = f"You placed #{rank} on the board!", curses.color_pair(C_SAFE) | curses.A_BOLD
            else:
                msg, attr = "Not in the top 10 this time.", curses.color_pair(C_DIM)
            center(scr, top + 3, msg, attr)
            for i, s in enumerate(stats):
                center(scr, top + 4 + i, s, curses.color_pair(C_HUD))
            center(scr, top + 7, "- HIGH SCORES -", curses.color_pair(C_TITLE) | curses.A_BOLD)
            used = draw_board(scr, top + 8, scores, board_rows, highlight=rank)
            center(scr, top + 9 + used, "[R] play again   [M] menu   [ESC] quit", curses.color_pair(C_DIM))
            scr.refresh()
        k = scr.getch()
        if k in (ord("r"), ord("R")):
            return "again"
        if k in (ord("m"), ord("M")):
            return "menu"
        if k == 27 or k in (ord("q"), ord("Q")):
            return "quit"


def main(scr):
    curses.curs_set(0)
    init_colors()
    scr.keypad(True)
    me = player_id()
    scores = load_scores()
    diff = None
    while True:
        if diff is None:
            diff = title_screen(scr, scores, me)
            if diff is None:
                return
        scr.nodelay(True)
        curses.flushinp()
        game = Game(scr, diff)
        finished = game.run()
        rank, save_error = None, None
        if game.score > 0:
            entry = {
                "score": game.score,
                "player": me,
                "difficulty": game.diff_name,
                "level": game.level,
                "date": time.strftime("%Y-%m-%d %H:%M"),
            }
            scores, rank, save_error = save_score(entry)
        if not finished:
            diff = None          # ESC during play goes back to the menu
            continue
        choice = game_over_screen(scr, game, scores, rank, save_error)
        if choice == "quit":
            return
        if choice == "menu":
            diff = None


if __name__ == "__main__":
    try:
        curses.wrapper(main)
    except KeyboardInterrupt:
        pass
    print("Thanks for playing Falling Letters!")

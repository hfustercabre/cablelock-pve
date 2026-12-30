"""The two columns: where you are on the left, one thing at a time on the right. Knows nothing about cables."""
import curses
import locale
import os
import textwrap

WIDE, HIGH, LEFT = 80, 24, 25       # the smallest window, and the width of the left column
BACK, NEXT, SPACE, TICK = 'back', 'next', 'space', 'tick'
KEYS = {27: BACK, 10: NEXT, 13: NEXT, curses.KEY_ENTER: NEXT, 32: SPACE}


class Left(Exception):
    """The user cancelled the questions that they were in."""


class Row:
    """One line of the right column. With a value it can be chosen. space: the space bar does the same on it as Enter"""
    def __init__(self, text='', value=None, colour='', space=False):
        self.text, self.value, self.colour, self.space = text, value, colour, space


class Screen:
    def __init__(self, window):
        self.w = window
        self.top = 0                    # the first line that is shown on the right
        self.line, self.in_sight = 0, True      # where the chosen line is, and if that is on the screen
        self.left, self.at = [], 0      # [(text, mark, colour)], and the line where you are
        self.leave = None               # while there are questions to cancel with q: asks if that was meant
        self.state = lambda: ('', '')   # what the top line says on the right, and its colour
        curses.set_escdelay(25)
        window.keypad(True)
        window.timeout(500)             # half a second without a key: draw again, things may have changed
        try:
            curses.curs_set(0)
            curses.use_default_colors()
            for i, c in enumerate((curses.COLOR_GREEN, curses.COLOR_RED, curses.COLOR_YELLOW), 1):
                curses.init_pair(i, c, -1)
        except curses.error:
            pass                        # a terminal without colours or without a hidden cursor
        self.colours = {'': 0, 'green': curses.color_pair(1), 'red': curses.color_pair(2), 'yellow': curses.color_pair(3), 'dim': curses.A_DIM, 'bold': curses.A_BOLD}

    def put(self, y, x, text, how=0):
        try:
            self.w.addnstr(y, x, text, max(0, self.w.getmaxyx()[1] - x), how)
        except curses.error:
            pass                        # the last corner of the window

    def draw(self, rows, sel, foot, on_left=False, top=None):
        """False if the window is too small to show anything. top: the first line to show on the right, if it isn't what keeps the choice in sight"""
        h, w = self.w.getmaxyx()
        self.w.erase()
        if h < HIGH or w < WIDE:
            self.put(0, 0, f'Make this window bigger: {WIDE} by {HIGH}, now {w} by {h}')
            self.w.refresh()
            return False
        text, colour = self.state()
        self.put(0, 1, 'CableLock PVE', curses.A_BOLD)
        text = text if len(text) < w - 16 else text[:w - 18] + '…'
        self.put(0, w - len(text) - 1, text, self.colours[colour])
        self.put(1, 0, '─' * LEFT + '┬' + '─' * (w - LEFT - 1), curses.A_DIM)
        for y in range(2, h - 1):
            self.put(y, LEFT, '│', curses.A_DIM)
        first = max(0, min(self.at - (h - 5) // 2, len(self.left) - (h - 4)))
        for y, (text, mark, colour) in enumerate(self.left[first:first + h - 4], 2):
            here = y - 2 + first == self.at
            how = curses.A_REVERSE if here and on_left else curses.A_BOLD if here else 0
            self.put(y, 0, ('> ' if here else '  ') + f'{text[:LEFT - 9]:<{LEFT - 9}}', how | (self.colours['dim'] if colour == 'dim' else 0))
            self.put(y, LEFT - 7, mark[:6], self.colours[colour])
        lines, line_of = [], {}
        for i, r in enumerate(rows):
            line_of[i] = len(lines)
            if r.value is None:
                indent = ' ' * (len(r.text) - len(r.text.lstrip()))
                lines += [(i, t) for t in textwrap.wrap(r.text.lstrip(), w - LEFT - 3, initial_indent=indent, subsequent_indent=indent) or ['']]
            else:
                lines.append((i, r.text))
        room = h - 4
        top = self.top = max(0, min(line_of.get(sel, 0) - room // 2 if top is None else top, len(lines) - room)) if not on_left else 0
        self.line = line_of.get(sel, top)
        self.in_sight = top <= self.line < top + room
        for y, (i, text) in enumerate(lines[top:top + room], 2):
            here = i == sel and not on_left
            self.put(y, LEFT + 2, text[:w - LEFT - 3].ljust(w - LEFT - 3 if here else 0), curses.A_REVERSE if here else self.colours[rows[i].colour])
        if top:
            self.put(2, w - 8, ' more ↑', curses.A_DIM)
        if top + room < len(lines):
            self.put(h - 2, w - 8, ' more ↓', curses.A_DIM)
        self.put(h - 1, 1, (foot if self.in_sight else foot.replace('Enter - choose', 'Enter - show more'))[:w - 2], curses.A_DIM)
        self.w.refresh()
        return True

    def key(self):
        """one of the names above, an arrow, a letter, or TICK"""
        k = self.w.getch()
        if k in (-1, curses.KEY_RESIZE):
            return TICK
        return KEYS.get(k) or {curses.KEY_UP: 'up', curses.KEY_DOWN: 'down', curses.KEY_LEFT: 'left', curses.KEY_RIGHT: 'right', curses.KEY_BACKSPACE: 'rub', 127: 'rub', 8: 'rub'}.get(k) or (chr(k) if 32 < k < 127 else TICK)

    def forget_typed(self):
        """What was typed until now is no answer to what comes next."""
        curses.flushinp()

    def pick(self, rows, foot='↑↓ - move   Enter - choose   Esc - back', start=None, also=(), tick=None, cancel=True):
        """The user chooses a line: gives (what they pressed, its value). rows: the lines, or what gives them, asked again at each draw.
        Enter does what the chosen line says, so only when it is in sight. also: other keys that end it too. tick: called at each draw; what it gives, if anything, ends it as (TICK, that).
        cancel: q cancels the questions that this one belongs to, if there are any."""
        value, first, top = start, True, 0
        cancel = cancel and self.leave
        foot += '   q - cancel' * bool(cancel)
        while True:
            now = rows() if callable(rows) else rows
            can = [i for i, r in enumerate(now) if r.value is not None]
            sel = next((i for i in can if now[i].value == value), can[0] if can and first else min(can, key=lambda i: abs(i - sel)) if can else -1)
            first, value = False, now[sel].value if can else None
            # With nothing to choose between, up and down move through the text, from its start
            shown = self.draw(now, sel, foot, top=None if len(can) > 1 else top)
            x = tick() if tick else None
            if x is not None:
                return TICK, x
            k = self.key()
            if k == SPACE and can and now[sel].space:
                k = NEXT
            if k == 'q' and cancel:
                if shown and cancel():
                    raise Left
            elif k == NEXT and not self.in_sight:
                top = min(self.top + self.w.getmaxyx()[0] - 5, self.line)
            elif k in ('up', 'down') and len(can) < 2:
                top = max(0, self.top + (1 if k == 'down' else -1))
            elif k in ('up', 'down'):
                sel = can[(can.index(sel) + (1 if k == 'down' else -1)) % len(can)]
                value = now[sel].value
            elif shown and (k in (BACK, NEXT) or k in also):
                return k, value

    def walk(self, items, right, foot, also=(), tick=None):
        """The user moves in the left column. items: what gives [((text, mark, colour), value)]; a value of None can't be chosen.
        right: what gives the lines on the right for a value. Gives (what they pressed, or TICK if tick gave something; the value of the line where they are)."""
        while True:
            all_ = items()
            self.left = [a for a, _ in all_]
            can = [i for i, (_, v) in enumerate(all_) if v is not None]
            self.at = min(can, key=lambda i: abs(i - self.at))
            shown = self.draw(right(all_[self.at][1]), -1, foot, on_left=True)
            if tick and tick() is not None:
                return TICK, all_[self.at][1]
            k = self.key()
            if k in ('up', 'down'):
                self.at = can[(can.index(self.at) + (1 if k == 'down' else -1)) % len(can)]
            elif shown and (k == NEXT or k in also):
                return k, all_[self.at][1]

    def say(self, *lines, colour=''):
        """something to read, until a key"""
        self.pick([Row(l, colour=colour if i == 0 else '') for i, l in enumerate(lines)], 'Enter - continue', cancel=False)

    def busy(self, text):
        self.draw([Row(text)], -1, 'Wait a moment')

    def yes(self, *lines):
        """only y is a yes"""
        while True:
            k, _ = self.pick([Row(l) for l in lines], 'y - yes   n - no', also=('y', 'n'), cancel=False)
            if k in ('y', 'n', BACK):
                return k == 'y'

    def ask(self, lines, label, value='', test=None, secret=False):
        """A line of text, or None if the user goes back. test: gives the value to use, or raises ValueError or Exception with the reason."""
        why = ''
        while True:
            shown = '•' * len(value) if secret else value
            room = self.w.getmaxyx()[1] - LEFT - 6 - len(label)
            self.draw([*(Row(l) for l in lines), Row(), Row(f'{label}: {shown[-max(1, room):]}_', colour='bold'), Row(), Row(why, colour='red')], -1, 'Enter - continue   Esc - back')
            k = self.w.getch()
            if k == 27:
                return None
            if k in (10, 13, curses.KEY_ENTER):
                try:
                    return test(value.strip()) if test else value.strip()
                except Exception as x:      # whatever the test says is shown, and asked again
                    why = str(x)
            elif k in (curses.KEY_BACKSPACE, 127, 8):
                value = value[:-1]
            elif k == 21:                   # Ctrl-U
                value = ''
            elif 32 <= k < 127 and len(value) < 300:
                value += chr(k)


def run(f):
    """Calls f with a Screen, and leaves the terminal as it was."""
    try:
        locale.setlocale(locale.LC_ALL, '')
    except locale.Error:            # ssh brings the language of the other computer, which this one may not have
        pass
    try:
        curses.setupterm()
    except curses.error:
        raise OSError(f"this terminal ({os.environ.get('TERM', 'no TERM')}) isn't known here. Try: TERM=xterm-256color cable-lock") from None
    if locale.nl_langinfo(locale.CODESET) != 'UTF-8':
        locale.setlocale(locale.LC_CTYPE, 'C.UTF-8')
    return curses.wrapper(lambda w: f(Screen(w)))

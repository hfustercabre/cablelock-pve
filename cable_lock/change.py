"""Changing the rules, with the automatic undo.

What the machine should have is always in /var/lib/cable-lock: the confirmed settings, and a file `off` if the user turned it off.
A change loads new rules but leaves those files alone until the user says yes. So undoing, and restarting, are the same thing:
loading what is confirmed. The countdown is a small systemd service, started before the new rules load, so it doesn't depend on the menu.
Not a systemd timer: those start counting again whenever a package is installed (daemon-reload).
"""
import contextlib
import fcntl
import json
import os
import subprocess
import sys
import termios
import time

from . import network, rules, settings

LIB = os.environ.get('CABLE_LOCK_LIB', '/var/lib/cable-lock')
RUN = os.environ.get('CABLE_LOCK_RUN', '/run/cable-lock')   # in memory: a restart forgets a change that waits for its yes
PROGRAM = os.environ.get('CABLE_LOCK_PROGRAM', '/usr/sbin/cable-lock')
SECONDS = int(os.environ.get('CABLE_LOCK_SECONDS', '120'))
CONFIRMED, OFF, PENDING = os.path.join(LIB, 'confirmed.toml'), os.path.join(LIB, 'off'), os.path.join(RUN, 'pending.json')
KEYS, API_KEY = os.path.join(settings.ETC, 'keys'), os.path.join(settings.ETC, 'unifi-api-key')
UNIT = 'cable-lock-undo.service'
EMPTY = {'cable': {}}


class Refused(Exception):
    """It can't be done now: the message says why."""


class NotLoaded(OSError):
    """The settings were saved, but their rules did not load."""


class Changed(Refused):
    """Another window saved other settings meanwhile."""


def yes(question):
    """Only y and Enter is a yes. None if there is no answer in time, or nobody to give it."""
    with contextlib.suppress(OSError, ValueError, termios.error):       # not a terminal
        termios.tcflush(sys.stdin, termios.TCIFLUSH)        # what was typed before the question is no answer to it
    try:
        return input(question + ' [y/N] ').strip().lower() in ('y', 'yes')
    except EOFError:
        return None


def read(path):
    """'' if there is no such file. A damaged byte becomes a sign that no setting accepts, not an error of another kind."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    except FileNotFoundError:
        return ''


def write(path, text, mode=0o600):
    """All of it or nothing, also if the power goes."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    new = path + '.new'
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), 'w', encoding='utf-8') as f:
        os.fchmod(f.fileno(), mode)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(new, path)
    folder = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def remove(path):
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


@contextlib.contextmanager
def alone():
    """One change at a time: the menu, the countdown and the commands all come through here."""
    os.makedirs(RUN, mode=0o700, exist_ok=True)
    with open(os.path.join(RUN, 'lock'), 'w') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def confirmed():
    """the settings in use when nothing waits for a yes"""
    return settings.parse(read(CONFIRMED))


def confirmed_or_none():
    """the same, but nothing locked if that copy is damaged: the way to put it right is applying again"""
    try:
        return confirmed()
    except settings.Wrong:
        return EMPTY


def damaged():
    """Can't the saved copy be read? Then an undo leaves everything open."""
    try:
        confirmed()
        return False
    except settings.Wrong:
        return True


def after_undo():
    """what the countdown left, for the user"""
    if is_off():
        return 'cable-lock is off again, so nothing is locked'
    return 'nothing is locked now, because the saved copy of the settings is damaged' if damaged() else 'the earlier rules are back'


def is_off():
    return os.path.exists(OFF)


def pending():
    """the change that waits for a yes, or None"""
    try:
        return json.loads(read(PENDING) or 'null')
    except ValueError:
        return None


def in_use():
    """something that changes whenever a change is confirmed"""
    return read(CONFIRMED), is_off()


def confirmed_since(before):
    """Was a change confirmed after in_use() gave this? Only turning it off isn't one."""
    text, off = in_use()
    return text != before[0] or (before[1] and not off)


def left(until):
    return max(0, round(until - time.monotonic()))


def how_long(s=SECONDS):
    """the time for a yes, in words"""
    return f'{s} seconds' if s % 60 else f'{s // 60} minute' + 's' * (s > 60)


def edited():
    """Does the settings file have something that isn't in use? A wrong file counts too."""
    try:
        return settings.parse(read(settings.FILE)) != confirmed()
    except settings.Wrong:
        return True


def _load():
    """the rules that the confirmed files ask for"""
    s = EMPTY if is_off() else confirmed()
    if s['cable']:
        rules.load(s)
    else:
        rules.unload()


def _forget():
    remove(PENDING)
    subprocess.run(['systemctl', 'stop', UNIT], capture_output=True, timeout=30)


def _started():
    """After a failed start, or if it was stopped, systemd has to know that there are rules again: Debian's nftables.service puts them back only then"""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        rules.run('systemctl', '--no-block', 'start', 'cable-lock.service')


def _save(p):
    """what a yes, or a change that needs none, leaves on the disk. The confirmed copy last: until then a restart loads the earlier one"""
    for n, k in p['keys'].items():
        write(os.path.join(KEYS, n), k)
    if p['api_key']:
        write(API_KEY, p['api_key'] + '\n')
    if p['write']:
        write(settings.FILE, p['text'], 0o644)
    write(CONFIRMED, p['text'])
    if p['on']:
        remove(OFF)
    names = settings.devices(settings.parse(p['text']))
    for n in os.listdir(KEYS) if os.path.isdir(KEYS) else []:
        if n not in names:
            remove(os.path.join(KEYS, n))
    if not settings.with_unifi(names):
        remove(API_KEY)
    _started()


def _apply(p, waits):
    """Under alone(). waits: the new rules load now, but they last only with a yes. Gives when they are undone without it, or None if they don't wait."""
    if pending():
        raise Refused('A change is waiting for your answer. Open cable-lock to give it.')
    s = settings.parse(p['text'])
    if not waits:
        _save(p)
        try:
            _load()     # a cable's new name is in the rules too
        except (OSError, subprocess.SubprocessError) as x:
            raise NotLoaded(f'the settings were saved, but their rules did not load: {x}') from None
        return None
    _forget()
    p['until'] = time.monotonic() + SECONDS
    try:
        # First the countdown, then the note about the change, then the rules: stopped at any point, it undoes itself
        r = rules.run('systemd-run', '--quiet', '--collect', '--unit=' + UNIT, '--property=Type=exec', '--property=Restart=on-failure', '--property=RestartSec=1', '--property=StartLimitIntervalSec=0',
                      PROGRAM, 'undo', str(p['until']))
        if r.returncode:
            raise OSError('The countdown did not start, so nothing was changed: ' + r.stderr.strip()[:300])
        write(PENDING, json.dumps(p | {'loading': True}))
        if s['cable']:
            rules.load(s)
        else:
            rules.unload()
        write(PENDING, json.dumps(p))
    except BaseException as x:
        r = _earlier()
        _forget()
        if isinstance(x, OSError) and "can't be loaded" in r:
            raise OSError(f'{x}. Also, {r}') from None
        raise
    return p['until']


def _earlier():
    """Back to what is confirmed. If even that can't be loaded, everything is left open: nobody said yes to the rules in use. Returns what to tell the user."""
    try:
        _load()
        _started()
        return after_undo()
    except (OSError, settings.Wrong, subprocess.SubprocessError) as x:
        rules.unload()
        return f"the earlier rules can't be loaded, so nothing is locked now: {x}"


def _kept(s):
    """the saved keys of the devices that get another name: it can come from the settings file, where the key is not"""
    old = confirmed_or_none()
    was, now = settings.devices(old), settings.devices(s)
    keys = {n: read(os.path.join(KEYS, o)) * (was[o][0]['check'] == now[n][0]['check']) for n, o in settings.same_devices(old, s).items() if now[n][0]['check'] != 'none'}
    return {n: k for n, k in keys.items() if k or read(os.path.join(KEYS, n))}      # an empty one over that of a removed device with the same name


def apply(text, write_file=True, keys=None, api_key='', base=None):
    """Puts new settings in use. If they wait for a yes, gives when they are undone without it: that says which change the yes is for. None if they are already saved: no rule changes, or cable-lock is off.
    keys: {device: its key}, saved together with them. base: what in_use() gave when these changes were begun; refused if it's another now."""
    s = settings.parse(text)
    ports = network.ports()
    for c, x in s['cable'].items():
        if rules.there(x['port']) and ports.get(x['port'], {'why': 'not a network port of this machine'})['why']:
            raise Refused(f"{c}: {x['port']}: {ports.get(x['port'], {}).get('why') or 'not a network port of this machine'}")
    with alone():
        if base is not None and base != in_use():
            raise Changed('The settings were changed in another window meanwhile.')
        try:
            same = settings.passes(s) == settings.passes(confirmed())
        except settings.Wrong:      # the confirmed copy is damaged: any change is a new one
            same = False
        waits = not is_off() and not same
        return _apply({'text': text, 'write': write_file, 'keys': _kept(s) | (keys or {}), 'api_key': api_key, 'on': False}, waits)


def _waits(until):
    """the change that is undone at that time, if it still waits: another window may have put another one in its place"""
    p = pending()
    return p if p and p['until'] == until else None


def confirm(until):
    """The user's yes to the change that is undone at that time. False if it came too late. Refused if its rules never loaded: then it is undone."""
    with alone():
        p = _waits(until)
        if not p:
            return False
        if p.get('loading'):        # the window that applied it ended before its rules were in use: nobody tried them, so the yes is not for them
            r = _earlier()
            _forget()
            raise Refused(f'The new rules never loaded, so the change is undone: {r}.')
        _save(p)
        _forget()
        return True


def undo(until):
    """The user's no to that change: the earlier rules come back at once. Returns what to tell the user, or '' if it didn't wait any more."""
    with alone():
        if not _waits(until):
            return ''
        r = _earlier()
        _forget()
        return r


def wait(until):
    """The countdown itself: if nobody answers until then, the earlier rules come back."""
    while time.monotonic() < until:
        time.sleep(min(1, max(.01, until - time.monotonic())))
    with alone():
        if _waits(until):       # not answered, nor a newer change with its own countdown
            print('No answer: ' + _earlier())
            remove(PENDING)


def load():
    """When the machine starts. Also if the service is restarted during a countdown: then the change is undone."""
    with alone():
        _load()
        if pending():
            _forget()


def refresh():
    """After an update of the program: the same settings, with the new version's rules. A countdown is left alone."""
    with alone():
        if not pending():
            _load()
        else:
            print("A change is waiting for its answer, so the rules of this version aren't in use yet. After answering: systemctl reload cable-lock")


def off():
    """Everything open, also after a restart."""
    with alone():
        setup, failed = bool(read(CONFIRMED)) and not is_off(), None       # with nothing set up there is nothing to turn off
        try:
            rules.unload()                  # first, so that it works with a disk that can't be written to
            if pending():
                _forget()
        except (OSError, subprocess.SubprocessError) as x:
            failed = x
        try:
            if setup:
                write(OFF, '')
        except OSError as x:
            failed = failed or OSError(f"every cable is unlocked now, but that can't be saved, so they lock again at the next start: {x}")
        if failed:
            raise failed


def stop():
    """The service stops: open until it starts again."""
    with alone():
        rules.unload()
        if pending():
            _forget()


def on():
    """The confirmed settings again, with the countdown."""
    with alone():
        if not is_off():
            raise Refused('It is already on.')
        if not confirmed()['cable']:
            raise Refused('No cable is set up yet. Run cable-lock to do it.')
        return _apply({'text': read(CONFIRMED), 'write': False, 'keys': {}, 'api_key': '', 'on': True}, True)

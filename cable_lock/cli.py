"""Each cable of a Proxmox machine lets in only the devices that belong there.

cable-lock               the menu
cable-lock status        what is locked, and how its devices are
cable-lock apply         use the settings file after editing it by hand
cable-lock learn NAME    accept the key that a device shows now
cable-lock off           unlock everything, also after a restart
cable-lock on            lock again
"""
import os
import signal
import subprocess
import sys

from . import change, keys, rules, settings


def countdown(until):
    """After new rules loaded: the question. They are undone at that time, with or without this program."""
    class Late(Exception):
        pass

    def late(*_):
        raise Late

    before, p = change.in_use(), change.pending()
    text = p['text'] if p and p['until'] == until else None
    signal.signal(signal.SIGALRM, late)
    signal.alarm(change.left(until) + 1)
    try:
        a = change.yes(f'The new rules are in use. Does everything still work? Undoing in {change.left(until)} seconds.')
    except Late:
        a = None
        print()
    finally:
        signal.alarm(0)
    if a:
        if change.confirm(until):
            print('Saved.')
            return 0
    elif a is not None:
        r = change.undo(until)
        if r:
            print(f'Undone: {r}.')
            return 1
    if change.confirmed_since(before):
        if text not in (None, change.in_use()[0]):
            print('Other settings are in use now, confirmed in another window.')
            return 1
        print('It was confirmed in another window.')
        return 0
    if (change.pending() or {}).get('until', until) != until:
        print('That change was undone in another window, and another one waits there for its answer.')
        return 1
    print('No answer: the change is undone by itself.' if a is None else f'Too late: {change.after_undo()}.')
    return 1


def apply():
    if not os.path.exists(settings.FILE):
        raise change.Refused(f'There is no {settings.FILE}. Run cable-lock to set it up.')
    text = change.read(settings.FILE)
    new, old = settings.parse(text), change.confirmed_or_none()
    for l in settings.changes(old, new) or ['No changes.']:
        print(l)
    for x in new['cable'].values():
        if not rules.there(x['port']):
            print(f"{x['port']} isn't there now: the rest works, and that cable is locked at most 4 minutes after it appears")
    if change.damaged() and not change.is_off():
        print('The saved copy of the settings is damaged: without your yes, nothing stays locked.')
    until = change.apply(text, write_file=False)
    if until is None:
        print('Saved.' + (' cable-lock is off: cable-lock on' if change.is_off() else ''))
    r = 0 if until is None else countdown(until)
    if not r:
        for n, (d, _, _) in settings.devices(new).items():
            if d['check'] != 'none' and not keys.saved(n):
                print(f'{n} has no saved key yet: cable-lock learn {n}')
        for n in keys.outdated(old, new):
            print(f'{n} still has the key saved before this change. To save the one that it shows now: cable-lock learn {n}')
    return r


def off():
    if not change.yes('Unlock everything? Any device will work on every cable, and nothing is checked.'):
        print('Nothing changed.')
        return 1
    change.off()
    print('Off. To lock again: cable-lock on')
    return 0


def menu():
    from . import menu as m     # curses only when it's needed
    return m.main()


def main(args):
    os.umask(0o022)
    name, rest = (args[0] if args else ''), args[1:]
    if name == 'learn' and rest:
        do = lambda: keys.learn(*rest)
    elif name == 'undo' and len(rest) == 1:
        do = lambda: change.wait(float(rest[0]))
    elif rest or name not in ('', 'status', 'apply', 'off', 'on', 'check', 'load', 'refresh', 'stop', 'retire'):
        print(__doc__.strip(), file=sys.stderr)
        return 0 if name in ('-h', '--help', 'help') else 2
    else:
        # The last five, and undo, are for systemd and the package
        do = {'': menu, 'status': keys.status, 'apply': apply, 'off': off, 'on': lambda: countdown(change.on()), 'check': keys.check,
              'load': change.load, 'refresh': change.refresh, 'stop': change.stop, 'retire': change.off}[name]
    if os.geteuid():
        print('cable-lock needs root', file=sys.stderr)
        return 2
    try:
        return int(do() or 0)
    except (change.Refused, settings.Wrong, OSError, subprocess.SubprocessError) as x:
        print(f'cable-lock: {x}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130

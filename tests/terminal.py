"""Runs `cable-lock apply` (or `on`) in a terminal of its own, waits for the question and does what a person could.
Use: terminal.py y|n|wait|kill|hangup [apply|on]"""
import os
import pty
import select
import signal
import sys
import time

do, what = sys.argv[1], (sys.argv[2:] or ['apply'])[0]
pid, fd = pty.fork()
if not pid:
    os.execvp('cable-lock', ['cable-lock', what])
seen, end = b'', time.time() + 20


def more():
    global seen
    if select.select([fd], [], [], .2)[0]:
        try:
            seen += os.read(fd, 9999)
        except OSError:
            return False
    return True


while b'[y/N]' not in seen:
    if time.time() > end or not more():
        sys.exit('no question: ' + seen.decode())
if do == 'kill':
    os.kill(pid, signal.SIGKILL)
elif do == 'hangup':
    os.close(fd)
elif do != 'wait':
    os.write(fd, do.encode() + b'\n')
if do in ('y', 'n', 'wait'):
    while time.time() < end and more():
        pass
os.waitpid(pid, 0)

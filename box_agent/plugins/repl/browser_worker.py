"""Browser-only JS worker lifecycle. Requires an explicitly injected browser backend."""
from __future__ import annotations

import json
import queue
import socket
import subprocess
import threading
import time

from .image_output import image_content


class ReplService:
    """Independent supervisor: blocked JS cannot block its wall-clock deadline."""

    def __init__(self, node, script, *, documentation, browser_backend_factory,
                 dispatch_check, worker_env, worker_cwd):
        self.node, self.script = node, str(script)
        self.browser_backend_factory = browser_backend_factory
        self.dispatch_check = dispatch_check
        self.worker_env, self.worker_cwd = worker_env, worker_cwd
        self.cancelled = threading.Event()
        self.worker = self.connection = self.browser = None
        self.serial = 0
        self.documentation = documentation

    def start(self):
        if self.worker:
            return
        parent, child = socket.socketpair()
        env = {**self.worker_env, 'BOX_BROWSER_REPL_FD': str(child.fileno())}
        try:
            self.worker = subprocess.Popen(
                [self.node, self.script], pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, cwd=self.worker_cwd)
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()
        self.connection = parent
        self.inbox = queue.Queue()
        inbox = self.inbox

        def read():
            try:
                with parent.makefile('r', encoding='utf-8') as source:
                    for line in source:
                        inbox.put(json.loads(line))
            except (ValueError, OSError) as error:
                inbox.put(error)
            finally:
                inbox.put(EOFError('JS worker closed'))

        threading.Thread(target=read, daemon=True).start()

    def abort(self):
        self.cancelled.set()

    def execute(self, code, title=None, timeout_ms=60000):
        if not isinstance(code, str) or not code.strip() or type(timeout_ms) is not int or not 1 <= timeout_ms <= 120000:
            raise ValueError('js requires code and timeout_ms in 1..120000')
        if title is not None and not isinstance(title, str):
            raise ValueError('title must be a string')
        self.start()
        self.serial += 1
        cell = self.serial
        deadline = time.monotonic() + timeout_ms / 1000
        content = []
        error = None
        interrupted = False
        try:
            self.send({'kind': 'execute', 'cell': cell, 'code': code})
            while True:
                if self.cancelled.is_set():
                    raise RuntimeError('Cell cancelled; dispatched effects may be unknown. Observe before retrying.')
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('JS timed out; already dispatched effects may be unknown. Session reset; do not replay.')
                try:
                    message = self.inbox.get(timeout=min(remaining, 0.1))
                except queue.Empty:
                    continue
                if isinstance(message, Exception):
                    raise message
                if message.get('cell') != cell:
                    if message.get('kind') == 'call':
                        self.send({'kind': 'reply', 'id': message['id'], 'error': 'JS call has ended'})
                    continue
                if message['kind'] == 'emit':
                    part = message['content']
                    if part.get('type') == 'image':
                        content.extend(image_content(part, message.get('image_dimensions')))
                    else:
                        content.append(part)
                elif message['kind'] == 'done':
                    error = message.get('error')
                    break
                elif message['kind'] == 'call':
                    try:
                        method = message['method']
                        if method == 'documentation':
                            value = self.documentation
                        elif method.startswith('browser.'):
                            self.dispatch_check(method, message.get('handle'), message.get('args', {}))
                            if self.browser is None:
                                self.browser = self.browser_backend_factory()
                            value = self.browser.control(
                                method, message.get('handle'), message.get('args'), deadline=deadline)
                        else:
                            raise ValueError('CapabilityDenied: method is outside this REPL')
                        self.send({'kind': 'reply', 'id': message['id'], 'value': value})
                    except (ValueError, KeyError, TypeError) as failure:
                        self.send({'kind': 'reply', 'id': message['id'], 'error': str(failure)})
        except (TimeoutError, EOFError, OSError, RuntimeError) as failure:
            error = str(failure)
            interrupted = True
        except BaseException:
            interrupted = True
            raise
        finally:
            if interrupted:
                self.close()
        if error:
            content.append({'type': 'text', 'text': error})
        return {'content': content, 'isError': bool(error)}

    def close(self):
        if self.browser:
            try:
                self.browser.close()
            except Exception:
                pass
            finally:
                self.browser = None
        if self.worker:
            self.worker.terminate()
            try:
                self.worker.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self.worker.kill()
                self.worker.wait()
            self.worker = None
        if self.connection:
            self.connection.close()
            self.connection = None

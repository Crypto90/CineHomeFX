"""Just enough MQTT 3.1.1 to publish commands. No extra package needed."""
import socket
import struct
import threading


def _text(value):
    data = value.encode() if isinstance(value, str) else value
    return struct.pack("!H", len(data)) + data


def _packet(kind, body):
    size, length = len(body), b""
    while True:
        size, digit = divmod(size, 128)
        length += bytes([digit | (128 if size else 0)])
        if not size:
            return bytes([kind]) + length + body


class Publisher:
    def __init__(self, host, port=1883, user=None, password=None, client_id="cinehomefx"):
        self.where, self.user, self.password, self.client_id = (host, int(port)), user, password, client_id
        self.sock, self.lock = None, threading.Lock()

    def _connect(self):
        flags = 0x02 | (0x80 if self.user else 0) | (0x40 if self.password else 0)       # clean session
        body = _text("MQTT") + bytes([4, flags]) + struct.pack("!H", 0) + _text(self.client_id)   # keep-alive 0: no pings needed
        body += (_text(self.user) if self.user else b"") + (_text(self.password) if self.password else b"")
        sock = socket.create_connection(self.where, timeout=5)
        sock.sendall(_packet(0x10, body))
        answer = sock.recv(4)
        if len(answer) < 4 or answer[0] != 0x20 or answer[3] != 0:
            sock.close()
            raise ConnectionError(f"MQTT-Broker {self.where[0]} lehnt die Anmeldung ab" + (f" (Code {answer[3]})" if len(answer) == 4 else ""))
        self.sock = sock

    def publish(self, topic, payload):
        message = _packet(0x30, _text(topic) + (payload.encode() if isinstance(payload, str) else payload))
        with self.lock:
            for attempt in (1, 2):                    # one silent reconnect, e.g. after the broker restarted
                try:
                    if self.sock is None:
                        self._connect()
                    self.sock.sendall(message)
                    return
                except OSError as e:
                    self.close()
                    if attempt == 2:
                        raise ConnectionError(f"MQTT-Broker {self.where[0]} nicht erreichbar: {e}") from e

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

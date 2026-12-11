"""Client behaviour without Blender: python -m unittest tests.test_client -v"""
import os
import socket
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from vibeblend.client import Client  # noqa: E402


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Connect(unittest.TestCase):
    def test_refused_port_is_connection_error_not_timeout(self):
        # Windows retries a refused localhost connect for ~2s; a connect timeout must not look like a busy Blender
        c = Client(port=closed_port())
        with self.assertRaises(ConnectionError) as cm:
            c.connect(timeout=0.3)
        self.assertNotIsInstance(cm.exception, TimeoutError)


if __name__ == "__main__":
    unittest.main()

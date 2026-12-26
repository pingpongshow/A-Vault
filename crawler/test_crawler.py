"""python3 -m unittest crawler/test_crawler.py"""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import proxy


class Proxy(unittest.TestCase):
    def test_private_addresses(self):
        for a in ("127.0.0.1", "10.0.0.5", "192.168.1.1", "172.17.0.1", "169.254.169.254", "::1", "fe80::1", "fc00::1",
                  "::ffff:10.0.0.1", "0.0.0.0", "100.64.0.1", "224.0.0.1"):
            self.assertFalse(proxy.is_public(a), a)
        for a in ("1.1.1.1", "2606:4700:4700::1111"):
            self.assertTrue(proxy.is_public(a), a)

    def ask(self, line: str) -> bytes:
        async def go():
            async def site(r, w):
                await r.readuntil(b"\r\n\r\n")
                w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi"); await w.drain(); w.close()
            target = await asyncio.start_server(site, "127.0.0.1", 0)
            server = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
            port = target.sockets[0].getsockname()[1]
            r, w = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
            w.write(line.replace("PORT", str(port)).encode() + b"\r\nHost: x\r\n\r\n"); await w.drain()
            got = await asyncio.wait_for(r.read(), 5)
            server.close(); target.close()
            return got
        return asyncio.run(go())

    def test_blocks_then_allows(self):
        proxy.allowed_hosts = set()
        self.assertIn(b"403", self.ask("GET http://localhost:PORT/ HTTP/1.1"))
        self.assertIn(b"403", self.ask("CONNECT 127.0.0.1:PORT HTTP/1.1"))
        proxy.allowed_hosts = {"localhost"}
        self.assertTrue(self.ask("GET http://localhost:PORT/ HTTP/1.1").endswith(b"hi"))
        self.assertIn(b"502", self.ask("GET nonsense HTTP/1.1"))


if __name__ == "__main__":
    unittest.main()

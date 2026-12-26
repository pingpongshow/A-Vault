"""The crawler's only way out. It refuses private addresses, so a captured page cannot reach your LAN.

Names are resolved here and the connection goes to the address that was checked, which also defeats
names that change their answer between the check and the visit.
"""
import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

PORT = 3128
allowed_hosts: set[str] = set()


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def resolve(host: str, port: int) -> str:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    infos.sort(key=lambda i: i[0] != socket.AF_INET)
    for info in infos:
        if is_public(info[4][0]) or host.lower() in allowed_hosts:
            return info[4][0]
    raise PermissionError(host)


async def pipe(reader, writer) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        writer.close()


async def handle(reader, writer) -> None:
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        first, _, rest = head.partition(b"\r\n")
        method, target, version = first.decode("latin-1").split(" ")
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            path = ""
        else:
            url = urlsplit(target)
            if url.scheme != "http" or not url.hostname:
                raise ValueError("bad target")
            host, port = url.hostname, url.port or 80
            path = (url.path or "/") + ("?" + url.query if url.query else "")
        host = host.strip("[]")
        address = await resolve(host, int(port))
        up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(address, int(port)), 20)
    except PermissionError as e:
        print(f"proxy: blocked private address for {e}", flush=True)
        writer.write(b"HTTP/1.1 403 Forbidden\r\nX-AVault-Blocked: 1\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        return
    except Exception:
        try:
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
        except OSError:
            pass
        writer.close()
        return
    if method == "CONNECT":
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
    else:
        # One request per connection, so every request gets its own address check.
        lines = [l for l in rest.split(b"\r\n") if l and not l.lower().startswith((b"proxy-", b"connection:", b"keep-alive:"))]
        up_writer.write(f"{method} {path} {version}\r\n".encode("latin-1") + b"\r\n".join(lines) + b"\r\nConnection: close\r\n\r\n")
    await asyncio.gather(pipe(reader, up_writer), pipe(up_reader, writer))


async def serve() -> None:
    server = await asyncio.start_server(handle, "127.0.0.1", PORT, limit=1 << 20)
    async with server:
        await server.serve_forever()

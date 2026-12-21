"""设备发现：TCP 扫 /api/hello（首选，免鉴权）+ UDP 18099 广播（兜底）。"""
import asyncio
import json
import socket

from . import config


def guess_subnet() -> str:
    if config.SUBNET:
        return config.SUBNET
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            # UDP connect 不实际发包，只让内核选一条出口路由
            s.connect(("223.5.5.5", 53))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if not ip or ip.startswith("127."):
            return ""
        return ".".join(ip.split(".")[:3])
    except Exception:
        return ""


async def _probe(ip: str, port: int, connect_timeout: float) -> dict | None:
    """用裸 socket 做一次最小 HTTP 探测：比 httpx 严格得多，连接超时可精确掐断。"""
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, port), timeout=connect_timeout)
        req = (f"GET /api/hello HTTP/1.1\r\nHost: {ip}:{port}\r\n"
               f"Connection: close\r\nAccept: application/json\r\n\r\n")
        writer.write(req.encode("ascii"))
        await asyncio.wait_for(writer.drain(), timeout=connect_timeout)

        async def read_all() -> bytes:
            buf = b""
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    return buf
                buf += chunk
                if len(buf) > 65536:
                    return buf

        raw = await asyncio.wait_for(read_all(), timeout=1.0)
    except Exception:
        return None
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass

    text = raw.decode("utf-8", "ignore")
    head, _, body = text.partition("\r\n\r\n")
    if not head.startswith("HTTP/1.") or " 200" not in head.split("\r\n")[0]:
        return None
    body = body.strip()
    if not body.startswith("{"):
        # 处理 chunked：取第一个花括号到最后一个花括号
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return None
        body = body[start:end + 1]
    try:
        j = json.loads(body)
    except Exception:
        return None
    if j.get("app") != "StudyOnTV" or not j.get("id"):
        return None
    return {**j, "ip": ip, "port": port}


async def scan_tcp(subnet: str, port: int = config.DEVICE_PORT) -> list[dict]:
    """/api/hello 是唯一完全免鉴权的业务接口，直接扫端口定位设备。"""
    if not subnet:
        return []
    sem = asyncio.Semaphore(config.SCAN_CONCURRENCY)
    found: dict[str, dict] = {}

    async def one(i: int):
        ip = f"{subnet}.{i}"
        async with sem:
            hit = await _probe(ip, port, config.SCAN_TIMEOUT)
            if hit:
                found[hit["id"]] = hit

    try:
        await asyncio.wait_for(
            asyncio.gather(*[one(i) for i in range(1, 255)]),
            timeout=config.SCAN_BUDGET,
        )
    except asyncio.TimeoutError:
        pass
    return list(found.values())


class _PeerProtocol(asyncio.DatagramProtocol):
    def __init__(self, sink: dict):
        self.sink = sink

    def datagram_received(self, data: bytes, addr):
        try:
            j = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if j.get("magic") != config.PEER_MAGIC or not j.get("id"):
            return
        j["ip"] = addr[0]
        j["port"] = int(j.get("port") or config.DEVICE_PORT)
        self.sink[j["id"]] = j


async def scan_udp(subnet: str = "", wait: float = config.UDP_WAIT) -> list[dict]:
    """向每个候选广播地址各发一次；多网卡 NAS 上比只发 255.255.255.255 可靠。"""
    sink: dict[str, dict] = {}
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _PeerProtocol(sink),
            local_addr=("0.0.0.0", 0),
            allow_broadcast=True,
        )
    except Exception:
        return []

    targets = {"255.255.255.255"}
    if subnet:
        targets.add(f"{subnet}.255")
    try:
        payload = config.DISCOVER_MAGIC.encode("utf-8")
        for t in targets:
            try:
                transport.sendto(payload, (t, config.DISCOVERY_PORT))
            except Exception:
                continue
        await asyncio.sleep(wait)
    finally:
        transport.close()
    return list(sink.values())


def _normalize(x: dict) -> dict:
    return {
        "id": str(x["id"]),
        "name": str(x.get("name") or ""),
        "ip": str(x["ip"]),
        "port": int(x.get("port") or config.DEVICE_PORT),
        "version": str(x.get("version") or ""),
        "isTv": bool(x.get("isTv")),
        "questions": int(x.get("questions") or 0),
    }


async def discover(subnet: str | None = None) -> tuple[list[dict], str]:
    sub = guess_subnet() if subnet is None else subnet
    tcp, udp = await asyncio.gather(scan_tcp(sub), scan_udp(sub))
    merged: dict[str, dict] = {x["id"]: x for x in tcp}
    for x in udp:
        merged.setdefault(x["id"], x)
    return [_normalize(x) for x in merged.values()], sub

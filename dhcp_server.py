"""Mini serveur DHCP UDP (port 67) pour attribuer une IP sur le câble Ethernet direct."""

from dataclasses import dataclass
import socket
import struct
import threading
import time


DHCP_MAGIC = b"\x63\x82\x53\x63"
DHCP_DISCOVER = 1
DHCP_OFFER = 2
DHCP_REQUEST = 3
DHCP_ACK = 5


@dataclass
class DhcpLease:
    """Bail DHCP attribué à une unité."""

    ip: str
    mac: str
    hostname: str


def _format_mac(raw_mac: bytes) -> str:
    return ":".join(f"{b:02x}" for b in raw_mac[:6])


def _parse_options(data: bytes) -> dict[int, bytes]:
    options: dict[int, bytes] = {}
    i = 0
    while i < len(data):
        opt = data[i]
        if opt == 0:
            i += 1
            continue
        if opt == 255:
            break
        if i + 1 >= len(data):
            break
        length = data[i + 1]
        options[opt] = data[i + 2 : i + 2 + length]
        i += 2 + length
    return options


def _build_reply(
    msg_type: int,
    xid: bytes,
    chaddr: bytes,
    server_ip: str,
    client_ip: str,
    subnet_mask: str = "255.255.255.0",
    lease_s: int = 3600,
) -> bytes:
    header = struct.pack(
        "!BBBBIHH4s4s4s4s16s64s128s",
        2,  # op: BOOTREPLY
        1,  # htype: Ethernet
        6,  # hlen
        0,  # hops
        struct.unpack("!I", xid)[0],
        0,  # secs
        0x8000,  # flags: broadcast
        b"\x00\x00\x00\x00",  # ciaddr
        socket.inet_aton(client_ip),  # yiaddr
        socket.inet_aton(server_ip),  # siaddr
        b"\x00\x00\x00\x00",  # giaddr
        chaddr,
        b"\x00" * 64,
        b"\x00" * 128,
    )
    opts = (
        DHCP_MAGIC
        + bytes([53, 1, msg_type])
        + bytes([54, 4]) + socket.inet_aton(server_ip)
        + bytes([51, 4]) + struct.pack("!I", lease_s)
        + bytes([1, 4]) + socket.inet_aton(subnet_mask)
        + bytes([255])
    )
    return header + opts


class MiniDhcpServer:
    """Serveur DHCP minimaliste qui attribue une IP fixe au premier client Ethernet."""

    def __init__(self, server_ip: str = "192.168.50.1", offer_ip: str = "192.168.50.10") -> None:
        self.server_ip = server_ip
        self.offer_ip = offer_ip
        self._stop = threading.Event()
        self._lease_event = threading.Event()
        self.lease: DhcpLease | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.5)

    def wait_for_lease(self, timeout_s: float = 45.0) -> DhcpLease | None:
        if self._lease_event.wait(timeout=timeout_s):
            return self.lease
        return None

    def _serve(self) -> None:
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        rx.settimeout(0.5)
        rx.bind(("0.0.0.0", 67))

        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        tx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        tx.bind((self.server_ip, 67))

        try:
            while not self._stop.is_set():
                try:
                    data, _ = rx.recvfrom(1024)
                except socket.timeout:
                    continue

                if len(data) < 240 or data[0] != 1 or data[236:240] != DHCP_MAGIC:
                    continue

                xid = data[4:8]
                chaddr = data[28:44]
                mac = _format_mac(chaddr)
                opts = _parse_options(data[240:])
                msg_type = opts.get(53, b"\x00")[0]
                hostname = opts.get(12, b"").decode("utf-8", errors="replace").strip("\x00 ")

                if msg_type == DHCP_DISCOVER:
                    print(f"[DHCP] DISCOVER reçu de {mac} (hostname={hostname or '?'}) -> OFFER {self.offer_ip}")
                    reply = _build_reply(DHCP_OFFER, xid, chaddr, self.server_ip, self.offer_ip)
                    tx.sendto(reply, ("255.255.255.255", 68))
                elif msg_type == DHCP_REQUEST:
                    print(f"[DHCP] REQUEST reçu de {mac} (hostname={hostname or '?'}) -> ACK {self.offer_ip}")
                    reply = _build_reply(DHCP_ACK, xid, chaddr, self.server_ip, self.offer_ip)
                    tx.sendto(reply, ("255.255.255.255", 68))
                    self.lease = DhcpLease(ip=self.offer_ip, mac=mac, hostname=hostname or "?")
                    self._lease_event.set()
                    time.sleep(0.1)
        finally:
            rx.close()
            tx.close()

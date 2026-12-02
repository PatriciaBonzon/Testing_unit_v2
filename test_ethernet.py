"""Mini script de test : attribue une IP via DHCP sur le câble Ethernet direct, vérifie la GUI et lit window.tele.json via SSH."""

import json
import socket
import sys
import time
import urllib.error
import urllib.request
import ifaddr
import paramiko
from dhcp_server import MiniDhcpServer


SSH_USER = "vat"
SSH_PASS = "tech0000"
GUI_PORT = 8080
TELE_PATH = "/dev/shm/window.tele.json"
SERVER_IP = "192.168.50.1"
UNIT_IP = "192.168.50.10"
EXCLUDED_ADAPTERS = ("tailscale", "wi-fi", "wifi", "wireless", "bluetooth", "virtual", "vmware", "vbox", "hyper-v", "vpn")


ETHERNET_KEYWORDS = ("ethernet", "gbe", "gigabit", "asix", "lan")


def get_ethernet_ip() -> tuple[str, str]:
    """Retourne (nom, ip) du port Ethernet physique."""
    fallback: tuple[str, str] | None = None
    for adapter in ifaddr.get_adapters():
        name_low = adapter.nice_name.lower()
        if any(bad in name_low for bad in EXCLUDED_ADAPTERS):
            continue
        for ip in adapter.ips:
            if not ip.is_IPv4 or ip.ip.startswith("127."):
                continue
            if ip.ip == SERVER_IP:
                return adapter.nice_name, ip.ip
            if fallback is None and any(kw in name_low for kw in ETHERNET_KEYWORDS):
                fallback = (adapter.nice_name, ip.ip)
    if fallback:
        return fallback
    print("Aucun port Ethernet physique détecté.")
    sys.exit(1)


def is_port_open(ip: str, port: int, timeout_s: float = 0.5) -> bool:
    """Teste rapidement si un port TCP répond."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout_s)
        return s.connect_ex((ip, port)) == 0


def wait_for_unit_ip(timeout_s: float = 120.0) -> str:
    """Attend un bail DHCP sur Ethernet (ou détecte si UNIT_IP répond déjà en SSH)."""
    if is_port_open(UNIT_IP, 22):
        print(f"Unité déjà joignable sur {UNIT_IP} !")
        return UNIT_IP

    dhcp = MiniDhcpServer(server_ip=SERVER_IP, offer_ip=UNIT_IP)
    try:
        dhcp.start()
    except PermissionError:
        print("Erreur : lance ce terminal en Administrateur pour ouvrir le serveur DHCP (port UDP 67).")
        sys.exit(1)

    print(
        f"Serveur DHCP actif sur {SERVER_IP}. Attente de l'unité jusqu'à {timeout_s:.0f} s "
        "(allume l'unité ou débranche/rebranche le câble Ethernet)..."
    )
    try:
        lease = dhcp.wait_for_lease(timeout_s=timeout_s)
    finally:
        dhcp.stop()

    if not lease:
        print(f"Timeout : aucune requête DHCP reçue en {timeout_s:.0f} s.")
        sys.exit(1)

    print(f"Bail attribué : {lease.ip} (MAC={lease.mac}, hostname={lease.hostname})")
    time.sleep(1.0)
    return lease.ip


def check_gui(ip: str) -> None:
    """Vérifie que la GUI NiceGUI répond sur le port 8080."""
    url = f"http://{ip}:{GUI_PORT}/"
    try:
        with urllib.request.urlopen(url, timeout=3.0) as resp:
            print(f"[GUI] OK (HTTP {resp.status}) sur {url}")
    except urllib.error.URLError as exc:
        print(f"[GUI] ECHEC sur {url} : {exc}")


def read_unit_via_ssh(ip: str) -> None:
    """Se connecte en SSH et lit l'identité + /dev/shm/window.tele.json."""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        print(f"[SSH] Connexion à {SSH_USER}@{ip}...")
        client.connect(ip, username=SSH_USER, password=SSH_PASS, timeout=5.0)

        _, stdout, _ = client.exec_command("hostname && grep -m1 Serial /proc/cpuinfo || true")
        info_lines = stdout.read().decode("utf-8", errors="replace").strip().splitlines()
        hostname = info_lines[0] if info_lines else "?"
        serial_line = info_lines[1] if len(info_lines) > 1 else "Serial non trouvé"
        print(f"[SSH] Connecté ! Hostname={hostname} | {serial_line}")

        _, stdout, stderr = client.exec_command(f"cat {TELE_PATH}")
        err = stderr.read().decode("utf-8", errors="replace").strip()
        raw_tele = stdout.read().decode("utf-8", errors="replace").strip()
        if err or not raw_tele:
            print(f"[TELE] Impossible de lire {TELE_PATH} : {err or 'fichier vide'}")
            return

        tele = json.loads(raw_tele)
        print("\n--- Télémétrie (/dev/shm/window.tele.json) ---")
        for key in (
            "state",
            "phase",
            "pos_mm",
            "spd_mm_s",
            "vmot",
            "error_msg",
            "c2000_fault",
            "software",
            "firmware",
        ):
            print(f"  {key:14s}: {tele.get(key)!r}")
    finally:
        client.close()


def main() -> None:
    if len(sys.argv) > 1:
        ip = sys.argv[1]
        print(f"Cible manuelle : {ip}")
    else:
        eth_name, eth_ip = get_ethernet_ip()
        print(f"Port Ethernet : {eth_ip} ({eth_name})")
        if eth_ip != SERVER_IP:
            print(f"\nConfigure d'abord l'IP fixe {SERVER_IP} sur ce port Ethernet (en PowerShell Admin) :")
            print('  netsh interface ip set address name="Ethernet" static 192.168.50.1 255.255.255.0')
            print("(Si ta carte ne s'appelle pas \"Ethernet\", vérifie son nom avec : netsh interface show interface)")
            sys.exit(1)
        ip = wait_for_unit_ip()

    check_gui(ip)
    read_unit_via_ssh(ip)


if __name__ == "__main__":
    main()

"""Script principal de test unitaire automatique pour une unité Vitrocsa."""

import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.error
import urllib.request

from relay_controller import RelayController
from test_ethernet import get_ethernet_ip, wait_for_unit_ip, SERVER_IP
from unit_client import UnitClient


REPORTS_DIR = Path(__file__).parent / "reports"


def wait_for_gui(ip: str, timeout_s: float = 20.0) -> None:
    """Attend que la GUI NiceGUI réponde en HTTP 200 sur le port 8080."""
    url = f"http://{ip}:8080/"
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status == 200:
                    print(f"    [GUI] OK (HTTP 200) sur {url}")
                    return
        except urllib.error.URLError as exc:
            last_err = str(exc)
        time.sleep(1.0)
    raise RuntimeError(f"GUI inaccessible sur {url} après {timeout_s}s ({last_err})")


def check_wifi_broadcast(ssid: str, timeout_s: float = 15.0) -> None:
    """Vérifie via Windows (netsh) que le point d'accès Wi-Fi de l'unité est bien visible."""
    pattern = re.compile(rf"^SSID\s+\d+\s*:\s*{re.escape(ssid)}\s*$", re.MULTILINE | re.IGNORECASE)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        proc = subprocess.run(
            ["netsh", "wlan", "show", "networks"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0 and pattern.search(proc.stdout):
            print(f"    [WIFI] SSID '{ssid}' bien détecté par le PC.")
            return
        time.sleep(2.0)
    raise RuntimeError(f"Point d'accès Wi-Fi '{ssid}' non détecté par le PC en {timeout_s:.0f} s.")


def save_report(report: dict) -> tuple[Path, Path]:
    """Enregistre le rapport JSON individuel et ajoute une ligne au CSV journalier."""
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    host = report.get("hostname", "UNKNOWN").replace(" ", "_")
    now = datetime.now()
    json_path = REPORTS_DIR / f"{host}_{now.strftime('%Y%m%d_%H%M%S')}.json"
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    fw = report.get("firmware")
    rev = report.get("revision")
    fw_str = f"{fw}.{rev}" if fw is not None and rev is not None else (str(fw) if fw is not None else "")

    csv_path = REPORTS_DIR / f"tests_{now.strftime('%Y%m%d')}.csv"
    write_header = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        if write_header:
            writer.writerow(["date_heure", "hostname", "serial", "resultat", "firmware", "software", "erreur"])
        writer.writerow([
            now.strftime("%Y-%m-%d %H:%M:%S"),
            report.get("hostname", ""),
            report.get("serial", ""),
            report.get("result", "FAIL"),
            fw_str,
            report.get("software", ""),
            report.get("error", ""),
        ])
    return json_path, csv_path


def run_test(ip: str, com_port: str | None, report: dict) -> dict:
    """Exécute la séquence complète du test unitaire et retourne le rapport."""

    def log_step(msg: str) -> None:
        print(f"\n{msg}")
        report["steps"].append(msg)

    with RelayController(port=com_port) as relays:
        log_step("[1/6] Vérification GUI & Connexion SSH...")
        wait_for_gui(ip, timeout_s=45.0)

        with UnitClient(ip) as unit:
            ident = unit.get_identity()
            report["hostname"] = ident["hostname"]
            report["serial"] = ident["serial"]
            print(f"    Unité : {ident['hostname']} (Serial: {ident['serial']})")
            check_wifi_broadcast(ident["hostname"], timeout_s=15.0)

            tele = unit.read_telemetry()
            report["software"] = tele.get("software")
            report["firmware"] = tele.get("firmware")
            report["revision"] = tele.get("revision")
            unit.assert_healthy(tele)
            if tele.get("state") != "WAITING_FOR_REFERENCE":
                raise RuntimeError(
                    f"État initial attendu 'WAITING_FOR_REFERENCE', reçu {tele.get('state')!r}. "
                    "Redémarre l'unité avant de lancer le test."
                )

            log_step("[2/6] Activation du loquet MightyZap (RS-485)...")
            unit.enable_mightyzap()
            print("    MightyZap activé et appliqué.")

            log_step("[3/6] Test Fermeture & Référencement (Relais 1 + Relais 0)...")
            relays.pulse_close()
            unit.wait_for_state({"REFERENCING"}, timeout_s=10.0)
            delta_ref = unit.wait_for_motion(min_delta_mm=150.0, timeout_s=20.0)
            print(f"    Mouvement référencement détecté ({delta_ref:.1f} mm). Coupure moteur 3.0 s...")

            relays.cut_motor(True)
            time.sleep(3.0)
            relays.cut_motor(False)
            print("    Moteur réalimenté. Attente fin de référencement -> CLOSED...")

            unit.wait_for_state({"CLOSED"}, timeout_s=15.0)
            time.sleep(2.0)
            unit.assert_healthy(unit.read_telemetry())
            print("    Référencement validé + loquet MightyZap étendu sans erreur.")

            log_step("[4/6] Test Ouverture & Rétractation loquet (Relais 2)...")
            relays.pulse_open()
            unit.wait_for_state({"OPENING"}, timeout_s=15.0)
            delta_open = unit.wait_for_motion(min_delta_mm=450.0, timeout_s=20.0)
            print(f"    Ouverture en cours ({delta_open:.1f} mm). Arrêt du mouvement...")

            relays.pulse_close()
            time.sleep(1.0)
            unit.assert_healthy(unit.read_telemetry())
            print("    Mouvement arrêté proprement sans erreur.")

            log_step("[5/6] Remise à zéro usine (Factory Reset)...")
            res = unit.factory_reset()
            print(f"    Factory reset confirmé : {res}")

    report["result"] = "PASS"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Banc de test unitaire automatique Vitrocsa.")
    parser.add_argument("--com", help="Port COM du Numato USB GPIO 8 (ex: COM3)", default=None)
    parser.add_argument("--ip", help="IP directe de l'unité (sinon découverte DHCP)", default=None)
    args = parser.parse_args()

    if args.ip:
        ip = args.ip
    else:
        eth_name, eth_ip = get_ethernet_ip()
        print(f"Port Ethernet : {eth_ip} ({eth_name})")
        if eth_ip != SERVER_IP:
            raise SystemExit(
                f"Le port Ethernet doit avoir l'IP {SERVER_IP} (actuellement {eth_ip})."
            )
        ip = wait_for_unit_ip()

    report: dict = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "ip": ip,
        "result": "FAIL",
        "steps": [],
    }
    try:
        run_test(ip, args.com, report)
        print("\n========================================")
        print(f"  RESULTAT : PASS ({report.get('hostname')})")
        print("========================================")
    except Exception as exc:
        report["result"] = "FAIL"
        report["error"] = str(exc)
        print("\n========================================")
        print(f"  RESULTAT : FAIL -> {exc}")
        print("========================================")
        raise SystemExit(1)
    finally:
        if report:
            json_path, csv_path = save_report(report)
            print(f"Rapport JSON : {json_path}")
            print(f"Résumé CSV   : {csv_path}")


if __name__ == "__main__":
    main()

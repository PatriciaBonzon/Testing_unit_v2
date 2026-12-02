"""Mini script de test interactif pour piloter les GPIO 0, 1 et 2 d'un module Numato Lab USB GPIO 8."""

import sys
import time
import serial
from serial.tools import list_ports


GPIO_PINS = (0, 1, 2)


def select_port() -> str:
    """Liste les ports COM disponibles et laisse l'utilisateur en choisir un."""
    if len(sys.argv) > 1:
        return sys.argv[1]

    ports = list(list_ports.comports())
    if not ports:
        print("Aucun port COM détecté. Branche le Numato USB GPIO 8 et réessaie.")
        sys.exit(1)

    print("Ports COM disponibles :")
    for idx, port in enumerate(ports, start=1):
        print(f"  [{idx}] {port.device} - {port.description}")

    if len(ports) == 1:
        choice = input(f"Utiliser {ports[0].device} ? [Entrée = oui, ou tape COMx] : ").strip()
        return choice if choice else ports[0].device

    while True:
        choice = input("Numéro ou nom du port (ex: 1 ou COM3) : ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(ports):
            return ports[int(choice) - 1].device
        if choice:
            return choice


def send_cmd(ser: serial.Serial, cmd: str) -> str:
    """Envoie une commande ASCII terminée par \\r et lit la réponse éventuelle."""
    ser.reset_input_buffer()
    ser.write(f"{cmd}\r".encode("ascii"))
    time.sleep(0.05)
    response = ser.read_all().decode("ascii", errors="replace").strip()
    return response


def set_gpio(ser: serial.Serial, pin: int, value: int) -> None:
    """Met un GPIO à 1 (gpio set) ou 0 (gpio clear)."""
    action = "set" if value == 1 else "clear"
    cmd = f"gpio {action} {pin}"
    resp = send_cmd(ser, cmd)
    print(f"-> {cmd}  (réponse: {resp!r})")


def main() -> None:
    port = select_port()
    print(f"\nConnexion à {port}...")

    with serial.Serial(port, baudrate=19200, timeout=0.5) as ser:
        ver = send_cmd(ser, "ver")
        print(f"Version Numato : {ver!r}")
        print("\nCommandes disponibles :")
        print("  <pin> <0|1>   ex: '0 0' ou '1 1'  (pins valides: 0, 1, 2)")
        print("  all <0|1>     ex: 'all 1' ou 'all 0'")
        print("  q             quitter\n")

        while True:
            raw = input("Commande > ").strip().lower()
            if raw in ("q", "quit", "exit"):
                break
            parts = raw.split()
            if len(parts) != 2 or parts[1] not in ("0", "1"):
                print("Format attendu : '<pin> <0|1>' (ex: '0 1') ou 'all <0|1>'")
                continue

            val = int(parts[1])
            if parts[0] == "all":
                for pin in GPIO_PINS:
                    set_gpio(ser, pin, val)
            elif parts[0].isdigit() and int(parts[0]) in GPIO_PINS:
                set_gpio(ser, int(parts[0]), val)
            else:
                print(f"Pin invalide. Utilise {GPIO_PINS} ou 'all'.")


if __name__ == "__main__":
    main()

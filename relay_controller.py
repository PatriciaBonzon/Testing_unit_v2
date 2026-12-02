"""Contrôleur de relais Numato Lab USB GPIO 8 + carte HL-54S (Active-LOW)."""

import time
import serial
from serial.tools import list_ports


GPIO_MOTOR_CUT = 0  # Relais 0 : Coupure moteur (câblé sur COM + NC)
GPIO_CLOSE_BTN = 1  # Relais 1 : Bouton Fermeture (câblé sur COM + NO)
GPIO_OPEN_BTN = 2   # Relais 2 : Bouton Ouverture (câblé sur COM + NO)
ALL_RELAYS = (GPIO_MOTOR_CUT, GPIO_CLOSE_BTN, GPIO_OPEN_BTN)


def find_numato_port(preferred_port: str | None = None) -> str:
    """Retourne le port COM du Numato USB GPIO 8 (ou lève RuntimeError)."""
    if preferred_port:
        return preferred_port

    ports = list(list_ports.comports())
    if not ports:
        raise RuntimeError("Aucun port COM détecté. Branche le Numato USB GPIO 8.")

    for port in ports:
        desc = (port.description or "").lower()
        hwid = (port.hwid or "").lower()
        if "numato" in desc or "vid:pid=2a19" in hwid:
            return port.device

    if len(ports) == 1:
        return ports[0].device

    available = ", ".join(f"{p.device} ({p.description})" for p in ports)
    raise RuntimeError(f"Plusieurs ports COM trouvés ({available}). Passe --com COMx.")


class RelayController:
    """Pilote les 3 relais du banc de test en sécurité (tous relâchés à l'init et à la fermeture)."""

    def __init__(self, port: str | None = None, baudrate: int = 19200) -> None:
        self.port = find_numato_port(port)
        self.baudrate = baudrate
        self._ser: serial.Serial | None = None

    def __enter__(self) -> "RelayController":
        self._ser = serial.Serial(self.port, baudrate=self.baudrate, timeout=0.5)
        ver = self._send("ver")
        if not ver:
            raise RuntimeError(f"Aucune réponse du Numato sur {self.port}")
        self.release_all()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        try:
            if self._ser and self._ser.is_open:
                self.release_all()
        finally:
            if self._ser and self._ser.is_open:
                self._ser.close()

    def _send(self, cmd: str) -> str:
        assert self._ser is not None
        self._ser.reset_input_buffer()
        self._ser.write(f"{cmd}\r".encode("ascii"))
        time.sleep(0.05)
        return self._ser.read_all().decode("ascii", errors="replace").strip()

    def set_relay(self, pin: int, energized: bool) -> None:
        """Active (0 = collé) ou relâche (1 = repos) un relais Active-LOW."""
        action = "clear" if energized else "set"
        self._send(f"gpio {action} {pin}")

    def release_all(self) -> None:
        """Met les 3 relais au repos (GPIO = 1)."""
        for pin in ALL_RELAYS:
            self.set_relay(pin, energized=False)

    def cut_motor(self, cut: bool) -> None:
        """Coupe (True) ou réalimente (False) le moteur via GPIO 0 (COM + NC)."""
        self.set_relay(GPIO_MOTOR_CUT, energized=cut)

    def pulse_close(self, duration_s: float = 0.25) -> None:
        """Simule un appui sur le bouton Fermeture (GPIO 1)."""
        self.set_relay(GPIO_CLOSE_BTN, energized=True)
        time.sleep(duration_s)
        self.set_relay(GPIO_CLOSE_BTN, energized=False)

    def pulse_open(self, duration_s: float = 0.25) -> None:
        """Simule un appui sur le bouton Ouverture (GPIO 2)."""
        self.set_relay(GPIO_OPEN_BTN, energized=True)
        time.sleep(duration_s)
        self.set_relay(GPIO_OPEN_BTN, energized=False)

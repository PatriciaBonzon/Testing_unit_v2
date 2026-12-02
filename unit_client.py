"""Client SSH pour dialoguer avec une unité CM4 (télémétrie, config MightyZap, factory reset)."""

import base64
import json
import time
import uuid
import paramiko


SSH_USER = "vat"
SSH_PASS = "tech0000"
TELE_PATH = "/dev/shm/window.tele.json"
CMD_PATH = "/dev/shm/window.cmd.json"
CONFIG_PATH = "/home/vat/parametres_installation/config.json"


class UnitClient:
    """Encapsule la session SSH vers la CM4 et les opérations sur CTRL_SW."""

    def __init__(self, ip: str, username: str = SSH_USER, password: str = SSH_PASS) -> None:
        self.ip = ip
        self.username = username
        self.password = password
        self._ssh = paramiko.SSHClient()
        self._ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    def __enter__(self) -> "UnitClient":
        self._ssh.connect(self.ip, username=self.username, password=self.password, timeout=5.0)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._ssh.close()

    def _run(self, command: str) -> str:
        _, stdout, stderr = self._ssh.exec_command(command)
        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace").strip()
        exit_code = stdout.channel.recv_exit_status()
        if exit_code != 0:
            raise RuntimeError(f"Commande SSH échouée ({exit_code}): {err or out}")
        return out

    def get_identity(self) -> dict[str, str]:
        """Lit le hostname et le numéro de série CM4."""
        raw = self._run("hostname && (grep -m1 Serial /proc/cpuinfo || echo 'Serial : unknown')")
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        hostname = lines[0] if lines else "?"
        serial = lines[1].split(":", 1)[-1].strip() if len(lines) > 1 else "?"
        return {"hostname": hostname, "serial": serial}

    def read_telemetry(self) -> dict:
        """Lit et parse /dev/shm/window.tele.json."""
        raw = self._run(f"cat {TELE_PATH}")
        return json.loads(raw)

    def assert_healthy(self, tele: dict) -> None:
        """Vérifie qu'aucune erreur FSM ou défaut C2000 bloquant n'est actif."""
        state = tele.get("state")
        error_msg = (tele.get("error_msg") or "").strip()
        fault = tele.get("c2000_fault") or {}
        reaction = fault.get("reaction") or "NONE"
        if state == "ERROR" or error_msg or reaction not in ("NONE", ""):
            raise RuntimeError(
                f"Erreur unité détectée : state={state!r}, error_msg={error_msg!r}, "
                f"c2000_reaction={reaction!r}, labels={fault.get('labels')}"
            )

    def _send_cmd_remote(self, payload: dict) -> None:
        """Écrit window.cmd.json atomiquement sur la CM4 en utilisant l'horloge locale de la CM4."""
        b64 = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
        script = (
            "import base64, json, os, time; "
            f"p = json.loads(base64.b64decode('{b64}').decode('utf-8')); "
            "now = time.time(); "
            "p['ts'] = int(now * 1000); "
            "p['request_deadline'] = now + 5.0 if 'request_deadline' in p else p.get('request_deadline'); "
            "p = {k: v for k, v in p.items() if v is not None}; "
            f"tmp = '{CMD_PATH}.tmp'; "
            "open(tmp, 'w').write(json.dumps(p)); "
            f"os.replace(tmp, '{CMD_PATH}')"
        )
        self._run(f'python3 -c "{script}"')

    def enable_mightyzap(self, timeout_s: float = 30.0) -> None:
        """Active le loquet MightyZap (RS-485) via update_config et attend confirmation."""
        cfg = json.loads(self._run(f"cat {CONFIG_PATH}"))
        version = int(cfg.get("_meta", {}).get("config_version", 0))
        cfg["latch_type_1"] = "RS-485"
        cfg["latch_present_1"] = True

        req_id = uuid.uuid4().hex
        self._send_cmd_remote(
            {
                "cmd": "update_config",
                "config_data": cfg,
                "request_id": req_id,
                "expected_version": version,
                "request_deadline": 0,  # recalculé avec l'horloge CM4
            }
        )

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            tele = self.read_telemetry()
            res = tele.get("config_update_result") or {}
            if res.get("request_id") == req_id:
                status = str(res.get("status", "")).lower()
                if status == "applied":
                    return
                if status in ("error", "failed", "rejected"):
                    raise RuntimeError(f"Échec update_config MightyZap : {res}")
            time.sleep(0.25)

        raise TimeoutError("Timeout en attendant la confirmation update_config MightyZap.")

    def factory_reset(self, timeout_s: float = 30.0) -> dict:
        """Déclenche le factory_reset et attend sa confirmation dans window.tele.json."""
        req_id = uuid.uuid4().hex
        self._send_cmd_remote(
            {
                "cmd": "factory_reset",
                "confirmed": True,
                "request_id": req_id,
                "request_deadline": 0,  # recalculé avec l'horloge CM4
            }
        )

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            tele = self.read_telemetry()
            res = tele.get("factory_reset_result") or {}
            if res.get("request_id") == req_id:
                status = str(res.get("status", "")).lower()
                if status in ("applying", "pending", "in_progress", "resetting"):
                    time.sleep(0.25)
                    continue
                if status in ("ok", "success", "applied", "done", "reset") or res.get("ok") is True:
                    return res
                if "fail" in status or "error" in status or "reject" in status:
                    raise RuntimeError(f"Échec factory_reset : {res}")
                return res
            time.sleep(0.25)

        raise TimeoutError("Timeout en attendant la confirmation factory_reset.")

    def wait_for_state(self, target_states: set[str] | tuple[str, ...], timeout_s: float, poll_s: float = 0.25) -> dict:
        """Attend que tele['state'] atteigne un des états cibles (échoue vite si ERROR)."""
        deadline = time.monotonic() + timeout_s
        last_state = None
        while time.monotonic() < deadline:
            tele = self.read_telemetry()
            self.assert_healthy(tele)
            state = tele.get("state")
            if state != last_state:
                print(f"    [FSM] state -> {state} (pos={tele.get('pos_mm'):.1f} mm, spd={tele.get('spd_mm_s'):.1f} mm/s)")
                last_state = state
            if state in target_states:
                return tele
            time.sleep(poll_s)
        raise TimeoutError(f"Timeout ({timeout_s}s) en attendant {target_states}, dernier état={last_state!r}")

    def wait_for_motion(self, min_delta_mm: float = 2.0, timeout_s: float = 8.0) -> float:
        """Vérifie que le moteur/encodeur bouge d'au moins min_delta_mm."""
        tele = self.read_telemetry()
        start_pos = float(tele.get("pos_mm", 0.0))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            tele = self.read_telemetry()
            self.assert_healthy(tele)
            pos = float(tele.get("pos_mm", 0.0))
            delta = abs(pos - start_pos)
            if delta >= min_delta_mm:
                return delta
            time.sleep(0.2)
        raise TimeoutError(
            f"Aucun mouvement encodeur >= {min_delta_mm} mm en {timeout_s}s "
            f"(pos={tele.get('pos_mm')}, spd={tele.get('spd_mm_s')}, "
            f"pwm={tele.get('pwm_pct')}, i_A={tele.get('i_A')}, phase={tele.get('phase')!r})."
        )

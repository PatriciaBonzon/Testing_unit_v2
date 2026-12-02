# Banc de Test Unitaire — Vitrocsa

Programme de test fonctionnel automatisé permettant de valider individuellement chaque unité Vitrocsa (CM4 + C2000) en fin de montage, via une liaison Ethernet directe PC ↔ unité et 3 relais pilotés en USB.

---

## Objectif du test

Pour chaque unité branchée sur le banc, le script vérifie automatiquement :
1. **Réseau, Wi-Fi & Services** : attribution d'IP via DHCP en Ethernet direct (`192.168.50.10`), accessibilité de la GUI NiceGUI (`:8080`), connexion SSH (`vat`), présence du point d'accès Wi-Fi `VAT-<LAST4>` depuis le PC et absence d'erreur matérielle/C2000.
2. **Configuration temporaire** : activation du loquet **MightyZap (RS-485)** via `update_config`.
3. **Fermeture & Référencement** : simulation du bouton Fermeture (Relais 1), vérification du mouvement encodeur (`≥ 150 mm`), coupure du moteur pendant 3 s (Relais 0) pour simuler la butée, réalimentation puis validation de l'état `CLOSED` et de l'extension du loquet.
4. **Ouverture & Arrêt** : simulation du bouton Ouverture (Relais 2), validation de la rétractation du loquet et du passage en `OPENING`, vérification du mouvement (`≥ 450 mm`) puis arrêt.
5. **Remise à zéro usine** : exécution d'un `factory_reset` pour rendre l'unité prête pour le client.
6. **Traçabilité** : génération d'un rapport JSON individuel et ajout d'une ligne au CSV journalier (`reports/tests_AAAAMMJJ.csv`) avec résultat `PASS`/`FAIL`, date/heure, version firmware (`firmware.revision`) et version soft.

---

## Contenu du dossier

| Fichier | Rôle |
|---|---|
| `run_unit_test.py` | Script principal qui orchestre les 6 étapes du test et enregistre le rapport JSON dans `reports/`. |
| `relay_controller.py` | Pilote les 3 relais via le module **Numato Lab USB GPIO 8** et la carte **HL-54S V1.0** (logique Active-LOW, remise au repos automatique). |
| `unit_client.py` | Client SSH (`paramiko`) dialoguant avec `CTRL_SW` (`/dev/shm/window.tele.json`, `/dev/shm/window.cmd.json`, `parametres_installation/config.json`). |
| `test_ethernet.py` | Détecte l'interface Ethernet physique du PC et attend/attribue l'IP de l'unité (`192.168.50.10`). |
| `dhcp_server.py` | Mini serveur DHCP UDP (port `67`) pour attribuer une IP à l'unité sur câble Ethernet direct sans routeur. |
| `test_relais.py` | Utilitaire manuel pour tester individuellement les GPIO `0`, `1` et `2` du Numato. |
| `Documentation_Banc_Test_Unitaire.docx` | Documentation atelier : liste du matériel, tableaux de câblage, schéma et procédure d'utilisation. |
| `reports/` | Dossier créé automatiquement contenant les rapports JSON et le CSV journalier `tests_AAAAMMJJ.csv` (ignorés par Git). |

---

## Mapping des relais (Numato USB GPIO 8 → HL-54S V1.0)

La carte relais est **Active-LOW** (`0` = relais collé, `1` = relais au repos) :

- **GPIO 0** : Coupure moteur (câblé sur `COM + NC`, alimenté au repos, coupé 3 s pendant le référencement).
- **GPIO 1** : Bouton Fermeture (câblé sur `COM + NO`, impulsion `0.25 s`).
- **GPIO 2** : Bouton Ouverture (câblé sur `COM + NO`, impulsion `0.25 s`).

---

## Préparation du PC Windows (une seule fois)

1. Installer les dépendances Python :
   ```powershell
   pip install pyserial zeroconf paramiko
   ```
2. Configurer l'IP fixe sur le port Ethernet dédié et autoriser le serveur DHCP dans le pare-feu (PowerShell **Administrateur**) :
   ```powershell
   netsh interface ip set address name="Ethernet" static 192.168.50.1 255.255.255.0
   netsh advfirewall firewall add rule name="Python DHCP Server" dir=in action=allow protocol=UDP localport=67
   ```

---

## Utilisation

Laisser le **Wi-Fi du PC activé** (sans s'y connecter, uniquement pour détecter le SSID `VAT-<LAST4>`), puis ouvrir un PowerShell **en Administrateur** dans ce dossier et lancer :

```powershell
python run_unit_test.py
```

Options disponibles :
- `--com COMx` : forcer le port COM du Numato si plusieurs ports série sont présents.
- `--ip 192.168.50.10` : utiliser directement une IP connue sans passer par l'attente DHCP.

Pour plus de détails sur le câblage et le matériel, consulter `Documentation_Banc_Test_Unitaire.docx`.

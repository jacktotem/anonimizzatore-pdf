"""Aggiornamento: link diretto all'installer Windows, istruzioni per
sistema e launcher "Aggiorna" sul Desktop del Mac."""
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import app
from app import installer_windows, istruzioni_aggiornamento

REPO_ROOT = Path(__file__).resolve().parent.parent
BASE = "https://github.com/jacktotem/anonimizzatore-pdf/releases/download/v9.9.9/"


def _asset(nome, url=None):
    return {"name": nome, "browser_download_url": url or BASE + nome}


# ------------------------------------------------------------
# Installer Windows tra gli allegati della release
# ------------------------------------------------------------

def test_installer_trovato_tra_gli_allegati():
    assets = [
        _asset("AnonimizzatorePDF-Setup-v9.9.9.exe.sha256"),
        _asset("AnonimizzatorePDF-Setup-v9.9.9.exe"),
    ]
    assert installer_windows(assets) == (
        "AnonimizzatorePDF-Setup-v9.9.9.exe",
        BASE + "AnonimizzatorePDF-Setup-v9.9.9.exe",
    )


def test_installer_con_gli_allegati_reali_della_v2_3_1():
    # Nomi e indirizzi come li restituisce GitHub per la release v2.3.1
    reale = "https://github.com/jacktotem/anonimizzatore-pdf/releases/download/v2.3.1/"
    assets = [
        {"name": "AnonimizzatorePDF-Setup-v2.3.1.exe",
         "browser_download_url": reale + "AnonimizzatorePDF-Setup-v2.3.1.exe"},
        {"name": "AnonimizzatorePDF-Setup-v2.3.1.exe.sha256",
         "browser_download_url": reale + "AnonimizzatorePDF-Setup-v2.3.1.exe.sha256"},
    ]
    assert installer_windows(assets) == (
        "AnonimizzatorePDF-Setup-v2.3.1.exe", reale + "AnonimizzatorePDF-Setup-v2.3.1.exe")


@pytest.mark.parametrize("assets", [
    None,
    [],
    [_asset("AnonimizzatorePDF-Setup-v9.9.9.exe.sha256")],
    [_asset("altro-programma.exe")],
    # Allegato con indirizzo fuori dal repository: non diventa un link
    [_asset("AnonimizzatorePDF-Setup-v9.9.9.exe",
            "https://esempio.invalid/AnonimizzatorePDF-Setup-v9.9.9.exe")],
    [_asset("AnonimizzatorePDF-Setup-v9.9.9.exe",
            "https://github.com/altro/progetto/releases/download/v9.9.9/AnonimizzatorePDF-Setup-v9.9.9.exe")],
    # Nome e indirizzo che non coincidono
    [_asset("AnonimizzatorePDF-Setup-v9.9.9.exe", BASE + "altro.exe")],
    ["non un dizionario", 42],
])
def test_installer_assente_o_non_affidabile(assets):
    assert installer_windows(assets) is None


class _Risposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_verifica_aggiornamenti_riporta_l_installer(monkeypatch):
    dati = {
        "tag_name": "v9.9.9",
        "html_url": "https://github.com/jacktotem/anonimizzatore-pdf/releases/tag/v9.9.9",
        "body": "Novità di prova",
        "assets": [_asset("AnonimizzatorePDF-Setup-v9.9.9.exe")],
    }
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Risposta(json.dumps(dati).encode()))
    esito = app.check_for_updates()
    assert esito["status"] == "update"
    assert esito["installer"] == ("AnonimizzatorePDF-Setup-v9.9.9.exe",
                                  BASE + "AnonimizzatorePDF-Setup-v9.9.9.exe")


def test_verifica_aggiornamenti_senza_allegati(monkeypatch):
    dati = {"tag_name": "v9.9.9", "html_url": "", "body": ""}
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Risposta(json.dumps(dati).encode()))
    esito = app.check_for_updates()
    assert esito["status"] == "update"
    assert esito["installer"] is None
    assert esito["url"] == app.GITHUB_RELEASES_URL


# ------------------------------------------------------------
# Istruzioni per il sistema in uso
# ------------------------------------------------------------

def test_istruzioni_windows():
    testo = istruzioni_aggiornamento("win32")
    assert "chiudi l'app" in testo
    assert "server" in testo


def test_istruzioni_mac_indicano_l_icona_e_il_comando():
    testo = istruzioni_aggiornamento("darwin")
    assert app.NOME_APP_AGGIORNA_MAC in testo
    assert "./aggiorna.sh" in testo


def test_istruzioni_altri_sistemi():
    assert "pagina della release" in istruzioni_aggiornamento("linux")


def test_nome_icona_coincide_con_lo_script_mac():
    script = (REPO_ROOT / "mac" / "crea-icona.sh").read_text(encoding="utf-8")
    assert f'NOME="{app.NOME_APP_AGGIORNA_MAC}"' in script


# ------------------------------------------------------------
# Launcher sul Desktop del Mac
# ------------------------------------------------------------

@pytest.mark.skipif(sys.platform != "darwin", reason="usa sips e iconutil di macOS")
def test_crea_icona_crea_anche_il_launcher_di_aggiornamento(tmp_path):
    # Copia della cartella mac in un percorso con spazio e apostrofo, e un
    # Desktop finto: il Desktop vero non viene toccato.
    cartella = tmp_path / "Documenti dell'avvocato" / "mac"
    cartella.mkdir(parents=True)
    for nome in ("crea-icona.sh", "aggiorna.sh", "app.py", "icon-1024.png"):
        shutil.copy2(REPO_ROOT / "mac" / nome, cartella / nome)
    casa = tmp_path / "casa"
    (casa / "Desktop").mkdir(parents=True)

    env = dict(os.environ, HOME=str(casa))
    subprocess.run(["bash", str(cartella / "crea-icona.sh")], env=env,
                   check=True, capture_output=True, text=True)

    app_mac = casa / "Desktop" / "Anonimizzatore PDF.app"
    agg = casa / "Desktop" / f"{app.NOME_APP_AGGIORNA_MAC}.app"
    assert (app_mac / "Contents" / "MacOS" / "launch").is_file()
    launch = agg / "Contents" / "MacOS" / "launch"
    assert launch.is_file() and os.access(launch, os.X_OK)

    info = plistlib.loads((agg / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == "launch"
    assert info["CFBundleIdentifier"] != plistlib.loads(
        (app_mac / "Contents" / "Info.plist").read_bytes())["CFBundleIdentifier"]

    testo = launch.read_text(encoding="utf-8")
    assert "bash aggiorna.sh" in testo
    subprocess.run(["bash", "-n", str(launch)], check=True)
    # La riga INSTALL_DIR, eseguita da sola, restituisce la cartella giusta
    # anche con spazi e apostrofi nel percorso.
    riga = next(r for r in testo.splitlines() if r.startswith("INSTALL_DIR="))
    out = subprocess.run(["bash", "-c", riga + '\nprintf %s "$INSTALL_DIR"'],
                         check=True, capture_output=True, text=True).stdout
    assert out == str(cartella)

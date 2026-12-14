"""
Scansioni difficili e lotti da cartella.

Due difetti misurati sulla 2.3.0 con scansioni di prova (dicembre 2026):

- una pagina con un'ombra laterale veniva letta solo per meta', senza
  alcun avviso: le parole lette avevano buona confidenza, quindi nessun
  controllo scattava e i dati della meta' non letta restavano in chiaro;
- l'OCR legge "l'11/08/1975" come "1'11/08/1975": la data di nascita
  dopo l'articolo eliso non veniva riconosciuta.

In piu': un lotto interrotto non si poteva riprendere.

I controlli sull'immagine non usano Tesseract: le "parole lette" sono
costruite dal test, cosi' il risultato non dipende dalla versione
dell'OCR installata. Tutti i dati sono di fantasia.
"""
import csv
import io
import json
import random
import re

import fitz
import pytest
from presidio_analyzer import RecognizerResult

import app

COGNOME = "Zanfretta"
serve_ocr = pytest.mark.skipif(not app.TESSERACT_AVAILABLE, reason="Tesseract non installato")


class AnalizzatoreFinto:
    """Riconosce un elenco fisso di parole, senza modello linguistico."""

    parole = ("Ermenegildo", COGNOME)

    def __init__(self):
        self.chiamate = 0

    def analyze(self, text, entities, language):
        self.chiamate += 1
        return [RecognizerResult("PERSON", m.start(), m.end(), 0.85)
                for parola in self.parole
                for m in re.finditer(rf"(?<!\w){re.escape(parola)}(?!\w)", text)]


def _esegui(doc, **opzioni):
    esito = app.redact_pdf(doc.tobytes(), ["PERSON"], [], AnalizzatoreFinto(), **opzioni)
    return esito, fitz.open(stream=esito.pdf, filetype="pdf")


def _pagina(testo="Il sig. Ermenegildo Zanfretta abita a Rovereto da molti anni e lavora in citta'."):
    doc = fitz.open()
    doc.new_page().insert_text((72, 90), testo, fontsize=12)
    return doc

pytest.importorskip("PIL")
np = pytest.importorskip("numpy")
from PIL import Image, ImageDraw  # noqa: E402

DPI = 300
RIGHE = [
    "Il sig. Ermenegildo Zanfretta compare dinanzi al giudice istruttore.",
    "Si prosegue con la lettura dei documenti depositati dalle parti.",
    "Le parti richiamano gli atti contenuti nel fascicolo di ufficio.",
    "Viene quindi disposta la continuazione dell'esame dei testimoni.",
    "La seduta prosegue secondo il calendario stabilito in udienza.",
    "Il verbale viene letto, confermato e sottoscritto dai presenti.",
]


def _pagina_scritta():
    """Immagine a 300 dpi di una pagina di testo e riquadri di tutte le parole."""
    doc = fitz.open()
    pagina = doc.new_page()
    for indice, riga in enumerate(RIGHE):
        pagina.insert_text((60, 120 + 26 * indice), riga, fontsize=11)
    scala = DPI / 72
    pix = pagina.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY, alpha=False)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    parole = [{"text": p[4], "conf": 95.0, "box": fitz.Rect(p[:4]) * fitz.Matrix(scala, scala)}
              for p in pagina.get_text("words")]
    return img, parole


def _in_ombra(img, minimo=0.5):
    pixel = np.asarray(img, dtype=np.float32) * np.linspace(minimo, 1.0, img.width)[None, :]
    return Image.fromarray(pixel.astype(np.uint8))


def _meta_destra(img, parole):
    return [p for p in parole if p["box"].x0 > img.width * 0.42]


# ------------------------------------------------------------
# Pulizia dell'immagine
# ------------------------------------------------------------

def test_il_fondo_in_ombra_torna_uniforme_e_il_testo_resta_scuro():
    img, _ = _pagina_scritta()
    pulita = np.asarray(app._spiana_fondo(_in_ombra(img, 0.45)))
    assert np.percentile(pulita, 60) > 235           # la carta e' di nuovo chiara ovunque
    assert (pulita < 120).mean() > 0.002             # l'inchiostro c'e' ancora


# ------------------------------------------------------------
# Testo che l'OCR non ha restituito
# ------------------------------------------------------------

def test_pagina_letta_per_intero_nessuna_segnalazione():
    img, parole = _pagina_scritta()
    assert app._testo_non_letto(img, parole, DPI) == []
    assert app._testo_non_letto(_in_ombra(img), parole, DPI) == []


@pytest.mark.parametrize("prepara", [lambda i: i, _in_ombra],
                         ids=["pagina pulita", "pagina in ombra"])
def test_meta_pagina_non_letta_viene_segnalata(prepara):
    img, parole = _pagina_scritta()
    zone = app._testo_non_letto(prepara(img), _meta_destra(img, parole), DPI)
    assert zone, "il testo a sinistra non e' tra le parole lette: va segnalato"
    assert all(z.x0 < img.width * 0.45 for z in zone)
    assert len({round(z.y0 / 108) for z in zone}) >= 4            # piu' righe, non un punto solo


def test_inchiostro_sbiadito_non_letto_viene_segnalato():
    img, parole = _pagina_scritta()
    sbiadita = Image.fromarray((150 + np.asarray(img, dtype=np.float32) / 255 * 80).astype(np.uint8))
    assert app._testo_non_letto(sbiadita, _meta_destra(img, parole), DPI)


def test_pagina_girata_di_novanta_gradi():
    img, parole = _pagina_scritta()
    girata = img.transpose(Image.Transpose.ROTATE_90)

    def gira(b):
        return fitz.Rect(b.y0, img.width - b.x1, b.y1, img.width - b.x0)

    tutte = [{**p, "box": gira(p["box"])} for p in parole]
    assert app._testo_non_letto(girata, tutte, DPI) == []
    meta = [{**p, "box": gira(p["box"])} for p in _meta_destra(img, parole)]
    assert app._testo_non_letto(girata, meta, DPI)


def test_firma_tabella_e_timbro_non_sono_testo_non_letto():
    """Segni che l'OCR non restituisce e che non devono mandare ogni
    documento firmato tra quelli da verificare."""
    img, parole = _pagina_scritta()
    disegno = ImageDraw.Draw(img)
    caso = random.Random(3)
    # firma: uno svolazzo alto diverse righe
    punti = [(1300 + k * 45 + caso.randint(-25, 25), 2700 + caso.randint(-110, 110)) for k in range(18)]
    disegno.line(punti, fill=20, width=7, joint="curve")
    disegno.line([(1260, 2830), (2120, 2800)], fill=30, width=6)
    # tabella vuota
    for k in range(7):
        disegno.line([(300, 1700 + k * 110), (2180, 1700 + k * 110)], fill=0, width=4)
    for k in range(5):
        disegno.line([(300 + k * 470, 1700), (300 + k * 470, 2360)], fill=0, width=4)
    # timbro tondo e logo pieno
    disegno.ellipse([300, 2500, 700, 2900], outline=40, width=10)
    disegno.rectangle([1900, 60, 2120, 200], fill=30)
    assert app._testo_non_letto(img, parole, DPI) == []


def test_pagina_senza_parole_non_viene_segnalata_due_volte():
    img, _ = _pagina_scritta()
    assert app._testo_non_letto(img, [], DPI) == []      # e' gia' "OCR senza parole utilizzabili"


# ------------------------------------------------------------
# Seconda lettura sull'immagine ripulita
# ------------------------------------------------------------

def _zona(larghezza):
    return fitz.Rect(0, 0, larghezza, 10)


def test_senza_testo_non_letto_non_si_rilegge(monkeypatch):
    monkeypatch.setattr(app, "_testo_non_letto", lambda *a: [])
    prima = (["a"], ["dubbia"], "immagine", 0)

    def rileggi():
        raise AssertionError("non deve rileggere")

    assert app._migliore_lettura(prima, [rileggi], DPI) == (["a"], ["dubbia"], "immagine", 0)


def test_si_tiene_la_lettura_che_lascia_meno_testo_fuori(monkeypatch):
    resti = {"prima": [_zona(400)], "seconda": [_zona(50)]}
    monkeypatch.setattr(app, "_testo_non_letto", lambda img, parole, dpi: resti[img])
    scelta = app._migliore_lettura((["poche"], [], "prima", 0), [lambda: (["tante"], [], "seconda", 3)], DPI)
    assert scelta == (["tante"], [_zona(50)], "seconda", 3)      # il resto viene comunque segnalato

    resti["seconda"] = [_zona(900)]
    scelta = app._migliore_lettura((["poche"], [], "prima", 0), [lambda: (["tante"], [], "seconda", 3)], DPI)
    assert scelta == (["poche"], [_zona(400)], "prima", 0)


def test_se_la_rilettura_fallisce_resta_la_prima_con_la_segnalazione(monkeypatch):
    monkeypatch.setattr(app, "_testo_non_letto", lambda *a: [_zona(400)])

    def rileggi():
        raise RuntimeError("tempo scaduto")

    assert app._migliore_lettura((["a"], [], "prima"), [rileggi], DPI) == (["a"], [_zona(400)], "prima")


def test_le_riletture_si_provano_in_ordine_finche_resta_testo(monkeypatch):
    """Ogni pulizia si prova solo se la migliore lettura finora lascia
    ancora testo fuori; il testo non letto si misura sempre sull'immagine
    di riferimento (l'originale), non su quella ripulita."""
    resti = {"prima": [_zona(400)], "righe": [_zona(100)], "aghi": []}
    misurate = []

    def non_letto(img, parole, dpi):
        misurate.append(img)
        return resti[img]

    monkeypatch.setattr(app, "_testo_non_letto", non_letto)
    provate = []

    def rilettura(nome):
        def rileggi():
            provate.append(nome)
            return [nome], [], "pulita-" + nome, 0
        return rileggi

    def mai():
        raise AssertionError("non serve: non resta testo da leggere")

    scelta = app._migliore_lettura(
        (["prima"], [], "pulita-prima", 0), [rilettura("righe"), rilettura("aghi"), mai], DPI,
        riferimento=lambda lettura: lettura[0][0])
    assert provate == ["righe", "aghi"]
    assert misurate == ["prima", "righe", "aghi"]
    assert scelta == (["aghi"], [], "pulita-aghi", 0)


@serve_ocr
@pytest.mark.parametrize("modo", ["auto", "scans", "always"])
def test_scansione_in_ombra_dati_coperti_oppure_segnalati(modo):
    """Con l'OCR vero: sulla meta' in ombra il nome deve risultare
    coperto, oppure la pagina deve essere segnalata. Mai in chiaro e in
    silenzio, in nessuna modalita'."""
    with fitz.open() as base, fitz.open() as doc:
        pagina = base.new_page()
        for indice, riga in enumerate(RIGHE):
            pagina.insert_text((60, 120 + 26 * indice), riga, fontsize=11)
        pix = pagina.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY, alpha=False)
        ombra = _in_ombra(Image.frombytes("L", (pix.width, pix.height), pix.samples), 0.45)
        dati = io.BytesIO()
        ombra.save(dati, format="PNG")
        scansione = doc.new_page()
        scansione.insert_image(scansione.rect, stream=dati.getvalue())
        esito, out = _esegui(doc, ocr_mode=modo, ocr_lang="ita" if app.ITALIAN_AVAILABLE else "eng")
    out.close()
    coperto = any(COGNOME in riga["Testo"] for riga in esito.log)
    segnalato = 1 in esito.avvisi["zone_ocr_da_verificare"] or esito.avvisi["pagine_ocr_senza_parole"]
    assert coperto or segnalato


# ------------------------------------------------------------
# Data di nascita letta dall'OCR
# ------------------------------------------------------------

@pytest.mark.parametrize("testo, data", [
    ("comparso Pellizzon, nato a Rimini 1'11/08/1975, codice", "11/08/1975"),
    ("la signora, nata a Verona 1l'8/3/1962 e residente", "8/3/1962"),
    ("nato a Trento I'01.02.1990 in", "01.02.1990"),
    ("nato a Bassano del Grappa l’11/08/1975", "11/08/1975"),
    ("nato a Rimini l'11/08/1975, residente", "11/08/1975"),
    ("Pellizzon, nato ‘a’ Rimini 1'11/08/1975,. codice", "11/08/1975"),     # virgolette spurie
])
def test_data_di_nascita_con_articolo_letto_male(testo, data):
    trovate = app.ItBirthDateRecognizer().analyze(testo, ["IT_BIRTH_DATE"])
    assert [testo[r.start:r.end] for r in trovate] == [data]


def test_una_data_qualsiasi_non_diventa_data_di_nascita():
    testo = "L'udienza del 1'11/08/1975 fu rinviata; il contratto e' nato male."
    assert app.ItBirthDateRecognizer().analyze(testo, ["IT_BIRTH_DATE"]) == []


# ------------------------------------------------------------
# IBAN letto male dall'OCR
# ------------------------------------------------------------

@pytest.mark.parametrize("testo, iban", [
    ("sul conto IBAN IT4211234512345123456789012 e che", "IT4211234512345123456789012"),   # L letta 1
    ("sul conto IBAN 1T42L1234512345123456789012 e che", "1T42L1234512345123456789012"),   # I letta 1
    ("IBAN IT60X0542811101000000123456.", "IT60X0542811101000000123456"),                  # corretto
    ("IBAN: IT60 X054 2811 1010 0000 0123 456", "IT60 X054 2811 1010 0000 0123 456"),      # a gruppi
    ("IBAN IT60 X 05428 11101 000000123456 intestato", "IT60 X 05428 11101 000000123456"), # per componenti
])
def test_iban_italiano_riconosciuto_dalla_forma(testo, iban):
    trovati = app.ItIbanRecognizer().analyze(testo, ["IBAN_CODE"])
    assert [testo[r.start:r.end] for r in trovati] == [iban]


@pytest.mark.parametrize("testo", [
    "ITALIA 2024: relazione annuale del Tribunale",
    "pratica IT12 del registro generale",
    "IT60X0542811101000000123456789",                      # troppo lungo: non e' un IBAN italiano
    "IT42 TRIBUNALE DI ROVERETO SEZIONE CIVILE UDIENZA",   # parole, non un conto
    # partita IVA seguita da altri numeri: non e' un IBAN scritto a pezzi
    "P.IVA IT01234567890 REA 123456 TN 123 del 2024",
    "P.IVA IT01234567890 REA TN 123456 CAP 38068 TEL 0464 555123 FAX 0464 555124",
    "IT 12 A 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2",
])
def test_iban_nessun_falso_positivo(testo):
    assert app.ItIbanRecognizer().analyze(testo, ["IBAN_CODE"]) == []


# ------------------------------------------------------------
# Ripresa di un lotto interrotto
# ------------------------------------------------------------

class AnalizzatoreCheSiFerma(AnalizzatoreFinto):
    """Simula Ctrl+C durante l'analisi di un documento."""

    def __init__(self, ferma_alla):
        super().__init__()
        self.ferma_alla = ferma_alla

    def analyze(self, text, entities, language):
        if self.chiamate + 1 == self.ferma_alla:
            raise KeyboardInterrupt
        return super().analyze(text, entities, language)


def _lotto(tmp_path, quanti=5):
    origine = tmp_path / "originali"
    origine.mkdir()
    pdf = _pagina()
    for indice in range(quanti):
        (origine / f"atto_{indice}.pdf").write_bytes(pdf.tobytes())
    return origine, tmp_path / "risultati"


def _righe(destinazione):
    with (destinazione / "riepilogo_riservato.csv").open(encoding="utf-8-sig", newline="") as report:
        return list(csv.DictReader(report, delimiter=";"))


def _interrompi(monkeypatch, origine, destinazione, alla=3, extra=()):
    monkeypatch.setattr(app, "initialize_analyzer", lambda: AnalizzatoreCheSiFerma(alla))
    assert app.avvia_batch([str(origine), str(destinazione), "--ocr", "never", *extra]) == 130
    monkeypatch.setattr(app, "initialize_analyzer", AnalizzatoreFinto)


def test_lotto_interrotto_e_ripreso_ogni_originale_una_volta(tmp_path, monkeypatch, capsys):
    origine, destinazione = _lotto(tmp_path)
    _interrompi(monkeypatch, origine, destinazione)
    assert len(_righe(destinazione)) == 2
    assert "--riprendi" in capsys.readouterr().out
    assert not list(destinazione.rglob("*.tmp"))

    assert app.avvia_batch([str(origine), str(destinazione), "--ocr", "never", "--riprendi"]) == 0
    righe = _righe(destinazione)
    assert sorted(r["Originale"] for r in righe) == [f"./atto_{i}.pdf" for i in range(5)]
    assert len({r["PDF"] for r in righe}) == 5 and all(r["Esito"] == "elaborato" for r in righe)
    for riga in righe:
        with fitz.open(destinazione / riga["PDF"]) as risultato:
            assert COGNOME not in risultato[0].get_text()
    grezzo = (destinazione / "riepilogo_riservato.csv").read_bytes()
    assert grezzo.count(b"\xef\xbb\xbf") == 1 and grezzo.count(b"Originale;Esito") == 1
    assert "5 elaborati" in capsys.readouterr().out          # i conteggi valgono per tutto il lotto

    # ripreso un lotto gia' completo: non rifa' nulla
    assert app.avvia_batch([str(origine), str(destinazione), "--ocr", "never", "--riprendi"]) == 0
    assert len(_righe(destinazione)) == 5


def test_la_ripresa_non_riusa_mai_un_numero(tmp_path, monkeypatch):
    origine, destinazione = _lotto(tmp_path)
    _interrompi(monkeypatch, origine, destinazione)
    # file scritto senza la sua riga, come dopo uno spegnimento improvviso,
    # e ultima riga del riepilogo rimasta a meta'
    orfano = destinazione / "pdf" / "documento_000009.pdf"
    orfano.write_bytes(b"risultato rimasto senza riga")
    (destinazione / "da_verificare" / "documento_000010.tmp").write_bytes(b"a meta'")
    with (destinazione / "riepilogo_riservato.csv").open("ab") as report:
        report.write(b"./atto_2.pdf;elabor")

    assert app.avvia_batch([str(origine), str(destinazione), "--ocr", "never", "--riprendi"]) == 0
    righe = _righe(destinazione)
    assert sorted(r["Originale"] for r in righe) == [f"./atto_{i}.pdf" for i in range(5)]
    nuovi = sorted(r["PDF"] for r in righe)[2:]
    assert nuovi == [f"pdf/documento_{n:06d}.pdf" for n in (10, 11, 12)]
    assert orfano.read_bytes() == b"risultato rimasto senza riga"
    assert not list(destinazione.rglob("*.tmp"))


def test_la_ripresa_rifiuta_opzioni_diverse_e_lotti_senza_impostazioni(tmp_path, monkeypatch, capsys):
    origine, destinazione = _lotto(tmp_path)
    termini = tmp_path / "termini.txt"
    termini.write_text("TermineRiservato\n", encoding="utf-8")
    _interrompi(monkeypatch, origine, destinazione, extra=("--termini", str(termini)))
    salvate = (destinazione / "impostazioni_lotto.json").read_text(encoding="utf-8")
    assert "TermineRiservato" not in salvate and str(origine) not in salvate
    assert json.loads(salvate)["ocr"] == "never"

    base = [str(origine), str(destinazione), "--ocr", "never", "--riprendi"]
    for argomenti, atteso in ((base, "--termini"),                                   # termini tolti
                              (base + ["--termini", str(termini), "--firme"], "--firme")):
        with pytest.raises(SystemExit) as uscita:
            app.avvia_batch(argomenti)
        assert uscita.value.code == 2 and atteso in capsys.readouterr().err
    assert len(_righe(destinazione)) == 2                                            # nulla e' stato toccato

    (destinazione / "impostazioni_lotto.json").unlink()
    with pytest.raises(SystemExit) as uscita:
        app.avvia_batch(base + ["--termini", str(termini)])
    assert uscita.value.code == 2 and "impostazioni" in capsys.readouterr().err


def test_riprendi_senza_un_lotto_e_destinazione_esistente_senza_riprendi(tmp_path, monkeypatch, capsys):
    origine, destinazione = _lotto(tmp_path, quanti=1)
    monkeypatch.setattr(app, "initialize_analyzer", AnalizzatoreFinto)
    with pytest.raises(SystemExit) as uscita:
        app.avvia_batch([str(origine), str(destinazione), "--ocr", "never", "--riprendi"])
    assert uscita.value.code == 2 and "nessun lotto" in capsys.readouterr().err
    assert app.avvia_batch([str(origine), str(destinazione), "--ocr", "never"]) == 0
    with pytest.raises(SystemExit) as uscita:
        app.avvia_batch([str(origine), str(destinazione), "--ocr", "never"])
    assert uscita.value.code == 2 and "--riprendi" in capsys.readouterr().err

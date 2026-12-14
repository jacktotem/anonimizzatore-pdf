"""
Moduli e coordinate bancarie su scansioni vere.

Difetti misurati sulla 2.3.1 con scansioni reali di un fascicolo (dicembre
2026), riprodotti qui con pagine e dati di fantasia:

- le parole lette dall'OCR con confidenza molto bassa venivano solo
  contate: su un modulo battuto a macchina sopra le righe puntinate il
  nome e la data di nascita del garante restavano in chiaro, perché
  l'OCR li restituiva tutti come "incerti";
- l'indirizzo restava leggibile a metà: si copriva il civico, non il
  nome della via;
- l'IBAN nelle caselle della tabella "coordinate bancarie" veniva letto
  con il numero di conto spezzato e non era più riconosciuto;
- la data di nascita nella forma dei moduli ("ROSSI MARIO N. 12/3/58")
  non era riconosciuta.

Le letture OCR sono simulate: il risultato non dipende dalla versione di
Tesseract installata.
"""
import fitz
import pytest

import app

np = pytest.importorskip("numpy")
from PIL import Image  # noqa: E402

DPI = 300


def _testi(riconoscitore, testo, entita):
    return [testo[r.start:r.end] for r in riconoscitore.analyze(testo, [entita])]


# ------------------------------------------------------------
# Parole lette male ma con la forma di un dato
# ------------------------------------------------------------

@pytest.mark.parametrize("testo,atteso", [
    ("MOSERR", True),        # cognome in maiuscolo letto male
    ("Adriano", True),
    ("12/3/58", True),       # data
    ("0123412", True),       # pezzo di IBAN o di conto
    ("N....21/07/61,", True),
    ("di", False),
    ("lungo", False),        # parola comune in minuscolo
    ("N.", False),
    ("©", False),
    ("4", False),
])
def test_sembra_un_dato(testo, atteso):
    assert app.sembra_un_dato(testo) is atteso


class _NessunRiconoscimento:
    def analyze(self, text, entities, language):
        return []


# Riquadri nei pixel della pagina a 300 dpi
CERTA = ("Garanzia", 92, fitz.Rect(300, 400, 700, 460))
INCERTE_DATI = [("MOSERR", 18, fitz.Rect(300, 600, 640, 660)),
                ("12/3/58", 12, fitz.Rect(700, 600, 900, 660))]
INCERTE_NO = [("lungo", 20, fitz.Rect(300, 800, 520, 860)),
              ("di", 9, fitz.Rect(600, 800, 660, 860))]


def _scansione_bianca():
    doc = fitz.open()
    pagina = doc.new_page()
    larghezza, altezza = round(pagina.rect.width * DPI / 72), round(pagina.rect.height * DPI / 72)
    pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, larghezza, altezza), False)
    pix.set_rect(pix.irect, (255,))
    pagina.insert_image(pagina.rect, pixmap=pix)
    return doc


def _lettura_simulata(immagine, lingua, config):
    return [{"text": testo, "conf": conf, "line": (1, 1, i), "box": box}
            for i, (testo, conf, box) in enumerate([CERTA, *INCERTE_DATI, *INCERTE_NO])]


def _nero(pagina, box):
    """Frazione di pixel scuri nel riquadro (pixel a 300 dpi)."""
    pix = pagina.get_pixmap(dpi=DPI, colorspace=fitz.csGRAY)
    img = np.asarray(Image.frombytes("L", (pix.width, pix.height), pix.samples))
    return float((img[int(box.y0):int(box.y1), int(box.x0):int(box.x1)] < 60).mean())


@pytest.mark.skipif(not app.TESSERACT_AVAILABLE, reason="Tesseract non installato")
@pytest.mark.parametrize("modalita", ["blackout", "codes"])
def test_parole_incerte_con_forma_di_dato_coperte(monkeypatch, modalita):
    monkeypatch.setattr(app, "_leggi_ocr", _lettura_simulata)
    monkeypatch.setattr(app, "_angolo_ocr", lambda _: 0)
    monkeypatch.setattr(app, "_testo_non_letto", lambda *_: [])
    with _scansione_bianca() as doc:
        esito = app.redact_pdf(doc.tobytes(), ["PERSON"], [], _NessunRiconoscimento(),
                               ocr_mode="scans", ocr_dpi=DPI, redaction_mode=modalita,
                               assigner=app.CodeAssigner() if modalita == "codes" else None,
                               ui=app.InterfacciaSilenziosa())
    with fitz.open(stream=esito.pdf, filetype="pdf") as out:
        for _, _, box in INCERTE_DATI:
            assert _nero(out[0], box) > 0.9      # sempre rettangolo nero, anche con i codici
        for _, _, box in [CERTA, *INCERTE_NO]:
            assert _nero(out[0], box) < 0.05
    righe = [r for r in esito.log if r["Tipo"] == app.TIPO_LETTURA_INCERTA]
    assert sorted(r["Testo"] for r in righe) == ["12/3/58", "MOSERR"]
    assert all(r["Metodo"] == "OCR" and not r.get("Codice") for r in righe)
    # le zone incerte restano segnalate da verificare
    assert esito.avvisi["zone_ocr_da_verificare"]


def test_parole_incerte_dei_riquadri_immagine_coperte_nel_pdf_digitale():
    doc = fitz.open()
    pagina = doc.new_page()
    pagina.insert_text((72, 100), "Testo digitale del verbale.", fontsize=11)
    pagina.insert_text((72, 200), "Moserr", fontsize=11)
    rect = fitz.Rect(70, 188, 120, 204)
    analisi = {"full_text": "", "entries": [], "results": [],
               "incerte": [{"text": "Moserr", "conf": 21, "rect": rect}]}
    analisi["full_text"], analisi["entries"] = app.build_word_map(pagina)
    analisi["entries"] = [e for e in analisi["entries"] if e["text"] != "Moserr"]
    log = []
    app.apply_text_redactions(pagina, analisi, [], set(), log, 1)
    assert "Moserr" not in pagina.get_text()
    assert "Testo digitale del verbale." in pagina.get_text()
    assert [(r["Tipo"], r["Metodo"]) for r in log] == [(app.TIPO_LETTURA_INCERTA, "OCR")]
    doc.close()


# ------------------------------------------------------------
# Indirizzo intero
# ------------------------------------------------------------

def test_indirizzo_copre_la_via_non_la_parola_via():
    rec = app.ItStreetAddressRecognizer()
    testo = "Spett.le Zanella Tessuti, VIA DELLE CAMELIE N. 14 - 38122 TRENTO"
    assert _testi(rec, testo, "IT_ADDRESS") == ["DELLE CAMELIE", "14", "38122"]


# ------------------------------------------------------------
# Coordinate bancarie in tabella e numero di conto
# ------------------------------------------------------------

IBAN_FINTO = "IT24Q0123412345000000987654"


@pytest.mark.parametrize("testo,atteso", [
    # caselle lette con spazi, il conto spezzato dall'OCR
    ("IBAN IT 24 Q 01234 12345 0000009876 ZANELLA TESSUTI", "IT 24 Q 01234 12345 0000009876"),
    # caselle lette con le barre dei bordi
    ("IBAN IT |24 |Q |01234 |12345 |000000987654", "IT |24 |Q |01234 |12345 |000000987654"),
])
def test_iban_nelle_caselle_della_tabella(testo, atteso):
    assert _testi(app.ItIbanRecognizer(), testo, "IBAN_CODE") == [atteso]


def test_partita_iva_seguita_da_numeri_non_e_un_iban():
    testo = "IT01234567890 REA 123456 TN 12345 67890"
    assert _testi(app.ItIbanRecognizer(), testo, "IBAN_CODE") == []


@pytest.mark.parametrize("testo,atteso", [
    ("ESTRATTO AL 31-12-2099 DEL CONTO N. 000000987654 COORDINATE", ["000000987654"]),
    ("accredito sul c/c 1234567 intestato", ["1234567"]),
    ("conto corrente numero 00123456", ["00123456"]),
    ("versati a conto 150000 euro", []),           # importo, non un conto
    ("il conto n. 3 dell'elenco", []),
    ("conto corrente recante il n. 41277/3", []),
])
def test_numero_di_conto_dopo_l_etichetta(testo, atteso):
    assert _testi(app.ItBankAccountRecognizer(), testo, "IBAN_CODE") == atteso


# ------------------------------------------------------------
# Data di nascita nei moduli: "COGNOME NOME N. gg/m/aa"
# ------------------------------------------------------------

@pytest.mark.parametrize("testo,atteso", [
    ("SIG. MOSER ADRIANO N. 12/3/58 CLES (TN)", ["12/3/58"]),
    # righe puntinate lette come punti
    ("SIG... DE ZAN ROMINA..N....21/07/61, TRENTO", ["21/07/61"]),
    ("garanzia di Adriano Moser n. 12.03.1958", ["12.03.1958"]),
])
def test_data_di_nascita_dopo_n_puntato(testo, atteso):
    assert _testi(app.ItBirthDateRecognizer(), testo, "IT_BIRTH_DATE") == atteso


@pytest.mark.parametrize("testo", [
    "Sentenza n. 12/3/2021 del Tribunale",
    "come da fattura n. 12/2023",
    "Corte, sentenza n. 332/2024",
    "VIA DELLE CAMELIE N. 14",
    "Prot. n. 4/5/2022",
    # numeri di distinte e ricevute bancarie
    "Distinta Presentazione n. 12/03/02",
    "Effetti in presentazione n. 12/03/02",
    "Ricevuta Bancaria N. 12/03/02",
])
def test_numeri_di_atti_non_sono_date_di_nascita(testo):
    assert app.ItBirthDateRecognizer().analyze(testo, ["IT_BIRTH_DATE"]) == []


def test_timbri_e_bordi_letti_come_parole_incerte_non_si_anneriscono():
    """Su scansioni vere l'OCR restituisce come parole incerte anche timbri e
    bordi di tabella: molto più alti delle righe o con caratteri larghissimi."""
    parole = [{"text": "testo", "w": 100, "h": 30} for _ in range(6)]
    nome = {"text": "MOSERR", "w": 130, "h": 32}
    timbro = {"text": "Banca", "w": 400, "h": 260}         # alto quasi nove righe
    bordo = {"text": "Il", "w": 900, "h": 28}               # due caratteri larghi una riga
    assert app._solo_forma_di_testo([nome, timbro, bordo], parole) == [nome]
    # senza abbastanza parole affidabili per un confronto si tengono tutte
    assert app._solo_forma_di_testo([nome, timbro], parole[:2]) == [nome, timbro]


# ------------------------------------------------------------
# Pulizia dell'immagine prima dell'OCR (righe puntinate, stampe ad aghi)
# ------------------------------------------------------------

from PIL import ImageDraw  # noqa: E402


def _lettere(disegno, y, x0=200, n=12):
    """Blocchi alti come lettere di 12 punti a 300 dpi, con gli spazi fra le parole."""
    for k in range(n):
        x = x0 + k * 70 + (k // 4) * 40
        disegno.rectangle([x, y, x + 45, y + 45], fill=0)


def test_righe_puntinate_tolte_e_lettere_conservate():
    img = Image.new("L", (2000, 600), 255)
    disegno = ImageDraw.Draw(img)
    _lettere(disegno, 200)
    for x in range(100, 1900, 14):                         # riga di puntini sotto le lettere
        disegno.ellipse([x, 238, x + 6, 244], fill=0)
    disegno.line([(100, 450), (1900, 450)], fill=0, width=3)   # riga continua del modulo
    pulita = np.asarray(app._senza_righe(img, DPI))
    assert (pulita[236:247, 1300:1900] < 128).mean() < 0.01   # puntini fuori dalle lettere: via
    assert (pulita[445:456, 100:1900] < 128).mean() < 0.01    # riga continua: via
    assert (pulita[200:236, 200:245] < 128).mean() > 0.95     # lettera intatta sopra la riga


def test_pagina_senza_righe_non_cambia():
    img = Image.new("L", (1200, 400), 255)
    _lettere(ImageDraw.Draw(img), 150, n=10)
    assert app._senza_righe(img, DPI) is img


def test_puntini_degli_aghi_diventano_tratti_pieni():
    img = Image.new("L", (800, 400), 255)
    disegno = ImageDraw.Draw(img)
    for x in range(200, 260, 4):                           # una "lettera" fatta di puntini
        for y in range(150, 210, 4):
            disegno.ellipse([x, y, x + 2, y + 2], fill=0)
    from PIL import ImageFilter
    unita = app._aghi_uniti(img.filter(ImageFilter.GaussianBlur(1)))   # come la stampa scansionata
    assert unita.size == (400, 200)
    assert (np.asarray(unita)[76:104, 101:129] == 0).mean() > 0.8


def _parola(testo, conf):
    return {"text": testo, "conf": conf}


def test_lettura_debole():
    buone = [_parola("Garanzia", 91)] * 8
    assert not app._lettura_debole(buone + [_parola("§", 20)] * 2)
    assert app._lettura_debole(buone[:2] + [_parola("=", 40)] * 30)   # rumore su tutta la pagina
    assert not app._lettura_debole([])


def test_lettura_debole_riletta_anche_senza_testo_fuori(monkeypatch):
    """Su una stampa ad aghi non resta inchiostro "non letto": l'OCR
    restituisce parole sbagliate. La lettura debole si rilegge comunque e
    vince quella con più caratteri letti con sicurezza."""
    monkeypatch.setattr(app, "_testo_non_letto", lambda *a: [])
    debole = ([_parola("=", 40)] * 30 + [_parola("ab", 80)], [], "img", 0)
    migliore = ([_parola("Garanzia", 88)] * 6, [], "img", 0)
    peggiore = ([_parola("x", 20)] * 3, [], "img", 0)
    scelta = app._migliore_lettura(debole, [lambda: peggiore, lambda: migliore], DPI, anche_se_debole=True)
    assert scelta[0] == migliore[0]
    # senza l'opzione (modalità automatica) la lettura resta com'è
    assert app._migliore_lettura(debole, [lambda: migliore], DPI)[0] == debole[0]


@pytest.mark.parametrize("testo,atteso", [
    ("IBAN 7724 QI12 3412 3450 009C 0987 654 ZANELLA", "7724 QI12 3412 3450 009C 0987 654"),
    ("Q912 3412 3456 0390 0387 654 CONTO", "Q912 3412 3456 0390 0387 654"),
])
def test_iban_a_gruppi_letto_male_dalla_stampa_ad_aghi(testo, atteso):
    assert _testi(app.ItIbanRecognizer(), testo, "IBAN_CODE") == [atteso]


@pytest.mark.parametrize("testo", [
    "anni 2019 2020 2021 2022 2023 2024 e 202",   # un elenco di anni
    "CARTA 4111 1111 1111 1111 scad",
    "ABCD EFGH IJKL MNOP QRST UVW",
])
def test_gruppi_che_non_sono_iban(testo):
    assert app.ItIbanRecognizer().analyze(testo, ["IBAN_CODE"]) == []

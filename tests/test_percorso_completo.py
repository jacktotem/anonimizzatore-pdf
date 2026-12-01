"""
Test dell'intero percorso: PDF in ingresso -> redact_pdf -> PDF prodotto.

Gli altri test verificano i singoli pezzi (filtri, riconoscitori,
sanitizzazione). Qui si controlla la promessa fatta all'utente: nel file
prodotto i dati riconosciuti non ci sono piu', in nessuna forma.

Regola: il PDF prodotto contiene solo cio' che l'analisi ha visto.
Campi modulo, livelli nascosti, link e testo fuori dal ritaglio sono
canali che l'estrazione del testo non vedeva e che finivano comunque
nel file (audit del 17 novembre 2026).

Nessun test richiede spaCy: l'analizzatore e' finto e riconosce un
elenco fisso di parole. I casi con OCR vengono saltati se Tesseract
non e' installato. Tutti i dati sono di fantasia.
"""
import csv
import io
import re

import fitz
import pytest
from presidio_analyzer import RecognizerResult

import app
from app import redact_pdf

COGNOME = "Zanfretta"
NOME = "Ermenegildo"
ENTITA = ["PERSON"]

serve_ocr = pytest.mark.skipif(
    not app.TESSERACT_AVAILABLE, reason="Tesseract non installato"
)


class AnalizzatoreFinto:
    """Riconosce un elenco fisso di parole; puo' fallire a comando."""

    def __init__(self, parole=(NOME, COGNOME, "Bragadin"), fallisci_alla=None):
        self.parole = parole
        self.fallisci_alla = fallisci_alla
        self.chiamate = 0

    def analyze(self, text, entities, language):
        self.chiamate += 1
        if self.chiamate == self.fallisci_alla:
            raise RuntimeError("guasto simulato")
        trovati = []
        for parola in self.parole:
            for m in re.finditer(rf"(?<!\w){re.escape(parola)}(?!\w)", text):
                trovati.append(RecognizerResult("PERSON", m.start(), m.end(), 0.85))
        return trovati


def _varianti(ago):
    yield ago.encode()
    yield ago.encode("utf-16-be")
    yield ago.encode().hex().encode()
    yield ago.encode("utf-16-be").hex().encode()


def _nei_byte(doc, ago):
    """True se `ago` compare in un qualunque oggetto o flusso del PDF."""
    for xref in range(1, doc.xref_length()):
        try:
            pezzi = [doc.xref_object(xref, compressed=True).encode("latin-1", "replace")]
            if doc.xref_is_stream(xref):
                pezzi.append(doc.xref_stream(xref) or b"")
        except Exception:
            continue
        for pezzo in pezzi:
            basso = pezzo.lower()
            if any(v.lower() in basso for v in _varianti(ago)):
                return True
    return False


def _esegui(doc, analizzatore=None, termini=(), **opzioni):
    esito = redact_pdf(
        doc.tobytes(), ENTITA, list(termini),
        analizzatore or AnalizzatoreFinto(), **opzioni,
    )
    return esito, fitz.open(stream=esito.pdf, filetype="pdf")


def _testo(doc):
    return "\n".join(p.get_text() for p in doc)


def _pagina(testo="Il sig. Ermenegildo Zanfretta abita a Rovereto da molti anni e lavora in citta'."):
    doc = fitz.open()
    pagina = doc.new_page()
    pagina.insert_text((72, 90), testo, fontsize=12)
    return doc, pagina


def _ocr(pagina):
    import pytesseract
    from PIL import Image
    img = Image.open(io.BytesIO(pagina.get_pixmap(dpi=200).tobytes("png")))
    return pytesseract.image_to_string(img, lang="ita" if app.ITALIAN_AVAILABLE else "eng")


# ------------------------------------------------------------
# Base: il testo riconosciuto sparisce dal file, non solo dalla vista
# ------------------------------------------------------------

@pytest.mark.parametrize("modo", ["blackout", "codes"])
def test_testo_riconosciuto_assente_da_testo_e_byte(modo):
    doc, _ = _pagina()
    esito, out = _esegui(doc, redaction_mode=modo)
    assert COGNOME not in _testo(out)
    assert not _nei_byte(out, COGNOME)
    assert "Rovereto" in _testo(out)          # il resto resta
    assert esito.log, "la redazione deve comparire nel report"
    assert esito.avvisi["pagine_fallite"] == []


def test_il_risultato_si_spacchetta_come_prima():
    """Chi usa pdf, log, mapping per posizione continua a funzionare."""
    doc, _ = _pagina()
    pdf, log, mapping, avvisi = redact_pdf(doc.tobytes(), ENTITA, [], AnalizzatoreFinto())
    assert pdf[:4] == b"%PDF" and isinstance(log, list) and isinstance(avvisi, dict)


# ------------------------------------------------------------
# A1 / A10: campi modulo
# ------------------------------------------------------------

def _con_campo(valore, rect=(72, 200, 400, 222), nome="campo_cognome"):
    doc, pagina = _pagina("Modulo di denuncia di sinistro compilato dal contraente in ogni sua parte.")
    w = fitz.Widget()
    w.field_name = nome
    w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
    w.rect = fitz.Rect(*rect)
    w.field_value = valore
    w.field_label = f"Suggerimento {valore}"
    pagina.add_widget(w)
    return doc


@pytest.mark.parametrize("modo", ["blackout", "codes"])
def test_valore_di_un_campo_modulo_non_resta_nel_file(modo):
    doc = _con_campo(f"{NOME} {COGNOME}")
    esito, out = _esegui(doc, redaction_mode=modo)
    assert COGNOME not in _testo(out)
    assert not _nei_byte(out, COGNOME), "valore, nome o suggerimento del campo ancora nel file"
    assert all(not list(p.widgets() or []) for p in out)


def test_campo_modulo_non_riconosciuto_resta_visibile_come_testo():
    """Un modulo compilato non deve uscire in bianco: il valore diventa
    testo della pagina e passa dall'analisi come tutto il resto."""
    doc = _con_campo("Polizza numero 4455")
    _, out = _esegui(doc)
    assert "4455" in _testo(out)
    assert all(not list(p.widgets() or []) for p in out)


def test_nome_del_campo_modulo_non_resta_nel_file():
    doc = _con_campo("valore qualsiasi", nome=f"cognome_{COGNOME}")
    _, out = _esegui(doc)
    assert not _nei_byte(out, COGNOME)


def test_nessun_modulo_nel_catalogo_del_risultato():
    doc = _con_campo("valore qualsiasi")
    _, out = _esegui(doc)
    assert out.xref_get_key(out.pdf_catalog(), "AcroForm")[0] == "null"


def test_dati_xfa_e_firma_digitale_non_restano_nel_file():
    """A10: un modulo XFA e il dizionario di una firma digitale portano
    con se' nomi e valori; non devono arrivare nel PDF prodotto."""
    doc = _con_campo("valore qualsiasi")
    base = fitz.open(stream=doc.tobytes(), filetype="pdf")
    pagina = base[0]
    catalogo = base.pdf_catalog()
    # il modulo puo' stare nel catalogo o in un oggetto a parte
    tipo, valore = base.xref_get_key(catalogo, "AcroForm")
    if tipo == "xref":
        acro, prefisso = int(valore.split()[0]), ""
    else:
        acro, prefisso = catalogo, "AcroForm/"
    # flusso XFA con i dati del modulo
    xfa = base.get_new_xref()
    base.update_object(xfa, "<<>>")
    base.update_stream(xfa, b"<xfa:data><cognome>Zanfretta</cognome></xfa:data>", compress=False)
    base.xref_set_key(acro, prefisso + "XFA", f"{xfa} 0 R")
    # campo firma con il nome del firmatario
    firma = base.get_new_xref()
    base.update_object(firma, "<</Type/Sig/Filter/Adobe.PPKLite/Name(Ermenegildo Zanfretta)"
                              "/Reason(Sottoscrizione)/Contents<DEADBEEF>>>")
    campo = base.get_new_xref()
    base.update_object(campo, f"<</FT/Sig/T(firma_Zanfretta)/V {firma} 0 R/Type/Annot"
                              f"/Subtype/Widget/Rect[0 0 0 0]/P {pagina.xref} 0 R>>")
    campi = base.xref_get_key(acro, prefisso + "Fields")[1].strip("[]")
    base.xref_set_key(acro, prefisso + "Fields", f"[{campi} {campo} 0 R]")
    annots = base.xref_get_key(pagina.xref, "Annots")[1].strip("[]")
    base.xref_set_key(pagina.xref, "Annots", f"[{annots} {campo} 0 R]")
    sorgente = fitz.open(stream=base.tobytes(), filetype="pdf")
    assert _nei_byte(sorgente, COGNOME)             # i dati ci sono, in ingresso

    _, out = _esegui(sorgente)
    assert not _nei_byte(out, COGNOME)
    assert not _nei_byte(out, "DEADBEEF")
    assert out.xref_get_key(out.pdf_catalog(), "AcroForm")[0] == "null"


# ------------------------------------------------------------
# A6: link
# ------------------------------------------------------------

def test_link_rimossi_anche_dalle_pagine_senza_redazioni():
    doc, pagina = _pagina("Per informazioni generali sul procedimento scrivere allo studio legale.")
    pagina.insert_link({
        "kind": fitz.LINK_URI, "from": fitz.Rect(72, 80, 300, 95),
        "uri": "mailto:ermenegildo.zanfretta@esempio.it",
    })
    esito, out = _esegui(doc)
    assert esito.log == []                      # nessuna redazione sulla pagina
    assert all(not p.get_links() for p in out)
    assert not _nei_byte(out, COGNOME)


# ------------------------------------------------------------
# A4: livelli nascosti
# ------------------------------------------------------------

def test_testo_in_un_livello_nascosto_viene_analizzato():
    doc, pagina = _pagina()
    livello = doc.add_ocg("Bozza nascosta", on=False)
    pagina.insert_text((72, 300), "Versione precedente: Bragadin contro Zanfretta", fontsize=11, oc=livello)
    _, out = _esegui(doc)
    assert "Bragadin" not in _testo(out)
    assert not _nei_byte(out, "Bragadin")
    assert not _nei_byte(out, COGNOME)


def test_livello_nascosto_e_campo_modulo_nella_stessa_pagina():
    """I due canali insieme: l'ordine delle operazioni di preparazione
    non deve lasciare fuori dall'analisi il livello nascosto."""
    doc = _con_campo("valore del campo")
    livello = doc.add_ocg("Bozza nascosta", on=False)
    doc[0].insert_text((72, 300), "Versione precedente: Bragadin contro Zanfretta", fontsize=11, oc=livello)
    esito, out = _esegui(doc)
    assert esito.avvisi["campi_modulo"] == 1
    assert not _nei_byte(out, "Bragadin")
    assert not _nei_byte(out, COGNOME)


# ------------------------------------------------------------
# A5: testo fuori dall'area visibile
# ------------------------------------------------------------

def test_testo_fuori_dal_ritaglio_viene_analizzato():
    doc, pagina = _pagina("Atto di citazione. Le parti hanno concluso come da verbale di udienza del giorno.")
    pagina.insert_text((72, 800), "Il sig. Ermenegildo Zanfretta", fontsize=11)
    ritaglio = fitz.Rect(0, 0, pagina.rect.width, 700)
    pagina.set_cropbox(ritaglio)
    _, out = _esegui(doc)
    assert not _nei_byte(out, COGNOME)
    # la pagina resta ritagliata come l'originale
    assert abs(out[0].rect.height - 700) < 1
    assert "Atto di citazione" in _testo(out)


# ------------------------------------------------------------
# A3: errore su una pagina
# ------------------------------------------------------------

def test_pagina_con_errore_di_analisi_non_esce_in_chiaro():
    doc = fitz.open()
    for i in range(3):
        doc.new_page().insert_text(
            (72, 90), f"Pagina {i + 1}. Il sig. Ermenegildo Zanfretta abita a Rovereto da anni.", fontsize=12)
    esito, out = _esegui(doc, AnalizzatoreFinto(fallisci_alla=2))
    assert esito.avvisi["pagine_fallite"] == [2]
    assert len(out) == 3
    assert COGNOME not in _testo(out)
    assert not _nei_byte(out, COGNOME)
    assert out[1].get_text().strip() == ""      # pagina oscurata per intero
    assert "Rovereto" in out[0].get_text() and "Rovereto" in out[2].get_text()
    assert any(r["Pagina"] == 2 and "NON ANALIZZATA" in r["Tipo"] for r in esito.log)


@serve_ocr
def test_pagina_con_ocr_fallito_non_esce_in_chiaro(monkeypatch):
    import pytesseract

    def rotto(*a, **k):
        raise RuntimeError("tesseract non risponde")

    doc = _scansione("Il sig. Ermenegildo Zanfretta abita a Rovereto.")
    monkeypatch.setattr(pytesseract, "image_to_data", rotto)
    esito, out = _esegui(doc)
    monkeypatch.undo()
    assert esito.avvisi["pagine_fallite"] == [1]
    assert COGNOME.lower() not in _ocr(out[0]).lower()


# ------------------------------------------------------------
# A2: scansioni con un po' di testo digitale
# ------------------------------------------------------------

def _scansione(testo, margine=None):
    """Pagina-immagine; `margine` aggiunge una riga di testo vero."""
    bozza = fitz.open()
    pb = bozza.new_page()
    pb.insert_text((72, 150), testo, fontsize=14)
    pix = pb.get_pixmap(dpi=200)
    doc = fitz.open()
    pagina = doc.new_page()
    pagina.insert_image(pagina.rect, pixmap=pix)
    if margine:
        pagina.insert_text((72, 820), margine, fontsize=8)
    return doc


@serve_ocr
def test_scansione_con_testo_a_margine_passa_dall_ocr():
    doc = _scansione(
        "Il sig. Ermenegildo Zanfretta abita a Rovereto.",
        margine="Copia conforme all'originale informatico depositato nel fascicolo telematico - pag. 1 di 1",
    )
    esito, out = _esegui(doc)
    assert esito.avvisi["pagine_ocr"] == [1]
    letto = _ocr(out[0]).lower()
    assert "zanfretta" not in letto and "ermenegildo" not in letto
    assert not _nei_byte(out, COGNOME)


def test_pagina_digitale_con_immagine_di_sfondo_resta_testuale():
    """Costo della regola: una pagina con molto testo sopra un'immagine
    grande (carta intestata, filigrana) non deve finire all'OCR."""
    from PIL import Image
    sfondo = io.BytesIO()
    Image.new("RGB", (400, 560), (245, 245, 235)).save(sfondo, "PNG")
    doc = fitz.open()
    pagina = doc.new_page()
    pagina.insert_image(pagina.rect, stream=sfondo.getvalue())
    riga = "Il convenuto Ermenegildo Zanfretta ha depositato memoria difensiva nei termini di legge."
    for i in range(30):
        pagina.insert_text((60, 80 + i * 22), riga, fontsize=11)
    esito, out = _esegui(doc)
    assert esito.avvisi["pagine_ocr"] == []
    assert COGNOME not in _testo(out)
    assert "memoria difensiva" in _testo(out)   # testo ancora selezionabile


def test_immagine_piccola_non_letta_viene_segnalata():
    from PIL import Image, ImageDraw
    timbro = Image.new("RGB", (600, 80), "white")
    ImageDraw.Draw(timbro).text((10, 30), "timbro", fill="black")
    b = io.BytesIO()
    timbro.save(b, "PNG")
    doc, pagina = _pagina()
    pagina.insert_image(fitz.Rect(72, 560, 372, 600), stream=b.getvalue())   # 2,4% della pagina
    esito, _ = _esegui(doc)
    assert esito.avvisi["pagine_immagini_non_lette"] == [1]


@serve_ocr
def test_termini_e_propagazione_sulle_pagine_ocr():
    """Sulle scansioni valgono le stesse regole delle pagine di testo:
    il termine specifico viene trovato e un cognome noto viene coperto
    anche nella forma elisa ("dell'Alonzi")."""
    class SoloPrimaPagina(AnalizzatoreFinto):
        def analyze(self, text, entities, language):
            self.chiamate += 1
            return super().analyze(text, entities, language) if self.chiamate == 1 else []

    doc = fitz.open()
    doc.new_page().insert_text(
        (72, 90), "Il sig. Alonzi abita in citta' da molti anni e lavora come impiegato.", fontsize=12)
    doc.insert_pdf(_scansione("La casa dell'Alonzi si trova a Rovereto."))
    esito, out = _esegui(doc, SoloPrimaPagina(parole=("Alonzi",)), termini=["Rovereto"])
    assert esito.avvisi["pagine_ocr"] == [2]
    assert esito.avvisi["termini_non_trovati"] == []
    letto = _ocr(out[1]).lower()
    assert "alonzi" not in letto and "rovereto" not in letto
    assert "casa" in letto


def test_pagina_ritagliata_non_estendibile_viene_segnalata(monkeypatch):
    """A5: se il foglio intero non si puo' analizzare, l'utente lo sa."""
    doc, pagina = _pagina("Atto di citazione. Le parti hanno concluso come da verbale di udienza del giorno.")
    pagina.set_cropbox(fitz.Rect(0, 0, pagina.rect.width, 700))
    monkeypatch.setattr(app, "expand_to_full_page", lambda p: (None, False))
    esito, _ = _esegui(doc)
    assert esito.avvisi["pagine_ritaglio_non_analizzato"] == [1]
    assert any(liv == "error" for liv, _ in app.messaggi_avvisi(esito.avvisi))


# ------------------------------------------------------------
# C1: le righe vicine restano intatte
# ------------------------------------------------------------

@pytest.mark.skipif(
    not app.pymupdf_supported(),
    reason="PyMuPDF fuori dai limiti di requirements.txt: sposta il testo dopo una rimozione",
)
def test_interlinea_stretta_non_cancella_le_righe_vicine():
    doc = fitz.open()
    pagina = doc.new_page()
    righe = [
        "Con ricorso depositato in cancelleria il ricorrente chiedeva",
        "la condanna di Ermenegildo Zanfretta al risarcimento dei danni",
        "patiti in conseguenza del sinistro stradale occorso in citta'.",
    ]
    for i, riga in enumerate(righe):
        pagina.insert_text((72, 100 + i * 9.5), riga, fontsize=12)   # interlinea < altezza
    parole_prima = [w[4] for w in pagina.get_text("words")]
    _, out = _esegui(doc)
    parole_dopo = [w[4] for w in out[0].get_text("words")]
    attese = [p for p in parole_prima if p not in (NOME, COGNOME)]
    assert parole_dopo == attese, "parole non sensibili perse o mutilate"


def _pagina_con_testo_ruotato(disegna):
    """Pagina con abbastanza testo da restare testuale (non OCR)."""
    doc = fitz.open()
    pagina = doc.new_page()
    for i in range(6):
        pagina.insert_text((72, 90 + i * 20),
                           "Verbale di udienza del tribunale ordinario, sezione civile.", fontsize=11)
    disegna(pagina)
    return doc


@pytest.mark.parametrize("gradi", [90, 180, 270])
@pytest.mark.parametrize("modo", ["blackout", "codes"])
def test_testo_ruotato_rimosso_per_intero(gradi, modo):
    """Un timbro verticale a margine ("Firmato Da: ...") non deve lasciare
    frammenti: la fascia centrale attraverserebbe solo le lettere di mezzo."""
    doc = _pagina_con_testo_ruotato(lambda p: (
        p.insert_text((400, 600), "Firmato Da: Ermenegildo Zanfretta Emesso Da", fontsize=10, rotate=gradi),
        p.insert_text((430, 600), "Copia conforme all'originale informatico", fontsize=10, rotate=gradi),
    ))
    esito, out = _esegui(doc, redaction_mode=modo)
    assert esito.avvisi["pagine_ocr"] == []
    parole = out[0].get_text().split()
    frammenti = [w for w in parole if w in ("Erm", "ildo", "Za", "tta") or
                 (len(w) >= 2 and (w in NOME or w in COGNOME) and w not in ("Da", "a"))]
    assert frammenti == [], f"frammenti del nome rimasti: {frammenti}"
    assert not _nei_byte(out, COGNOME) and not _nei_byte(out, NOME)
    assert "Firmato" in parole and "conforme" in parole     # il resto del timbro resta


def test_filigrana_diagonale_rimossa_per_intero():
    def filigrana(p):
        m = fitz.Matrix(1, 0, 0, 1, 0, 0).prerotate(35)
        p.insert_text((150, 600), "Copia per Ermenegildo Zanfretta ai soli fini", fontsize=16,
                      morph=(fitz.Point(150, 600), m))
    esito, out = _esegui(_pagina_con_testo_ruotato(filigrana))
    assert esito.avvisi["pagine_ocr"] == []
    parole = out[0].get_text().split()
    assert all(not (len(w) >= 2 and (w in NOME or w in COGNOME)) for w in parole), parole
    assert not _nei_byte(out, COGNOME)


def test_testo_che_non_si_riesce_a_togliere_pagina_nera(monkeypatch):
    """Se dopo il secondo passaggio resta testo sotto un riquadro, la
    pagina non esce con il dato estraibile: esce nera ed e' segnalata."""
    vero = fitz.Page.apply_redactions

    def non_toglie_il_testo(self, *args, **kwargs):
        if kwargs.get("text") == app._REDACT_TEXT_REMOVE:
            for annot in list(self.annots() or []):
                self.delete_annot(annot)
            return False
        return vero(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "apply_redactions", non_toglie_il_testo)
    doc, _ = _pagina()
    doc.new_page().insert_text(
        (72, 90), "Atto di citazione. Le parti hanno concluso come da verbale di udienza del giorno.",
        fontsize=12)
    esito, out = _esegui(doc)
    assert esito.avvisi["pagine_fallite"] == [1]
    assert esito.avvisi["pagine_ocr"] == []
    assert len(out) == 2
    assert COGNOME not in out[0].get_text() and not _nei_byte(out, COGNOME)
    assert "verbale di udienza" in out[1].get_text()      # le altre pagine restano


def test_nessun_testo_resta_sotto_un_riquadro():
    """Rete di sicurezza: anche se la parola è marcata orizzontale per
    errore, sotto la copertura non resta testo estraibile."""
    doc = _pagina_con_testo_ruotato(lambda p: p.insert_text(
        (400, 600), "Firmato Da: Ermenegildo Zanfretta Emesso Da", fontsize=10, rotate=90))
    pagina = doc[0]
    testo, voci = app.build_word_map(pagina)
    for v in voci:
        v["horizontal"] = True              # informazione sbagliata apposta
    i = testo.index("Zanfretta")
    analisi = {"full_text": testo, "entries": voci,
               "results": [RecognizerResult("PERSON", i, i + 9, 0.85)]}
    app.apply_text_redactions(pagina, analisi, [], set(), [], 1)
    parole = pagina.get_text().split()
    assert all(not (len(w) >= 2 and w in COGNOME) for w in parole), parole


def test_riquadro_nero_a_piena_altezza():
    """La rimozione usa una fascia stretta, ma il riquadro disegnato deve
    coprire tutta l'altezza della parola."""
    doc, pagina = _pagina()
    rett = next(fitz.Rect(w[:4]) for w in pagina.get_text("words") if w[4] == COGNOME)
    _, out = _esegui(doc)
    pix = out[0].get_pixmap(dpi=144, clip=rett)
    scuri = sum(1 for i in range(0, len(pix.samples), pix.n) if pix.samples[i] < 60)
    assert scuri / (pix.width * pix.height) > 0.75


@serve_ocr
def test_pixel_dell_immagine_sotto_il_riquadro_cancellati():
    """Scansione con strato di testo: sotto il riquadro non devono
    restare pezzi di lettere nell'immagine incorporata."""
    import pytesseract
    from PIL import Image
    righe = ["Verbale di udienza del tribunale ordinario, sezione civile, ruolo generale."] * 24
    righe[5] = "Il sig. Ermenegildo Zanfretta abita a Rovereto da molti anni e lavora in zona."
    bozza = fitz.open()
    pb = bozza.new_page()
    for i, riga in enumerate(righe):
        pb.insert_text((60, 80 + i * 28), riga, fontsize=13)
    doc = fitz.open()
    pagina = doc.new_page()
    pagina.insert_image(pagina.rect, pixmap=pb.get_pixmap(dpi=200))
    for i, riga in enumerate(righe):                      # strato OCR invisibile
        pagina.insert_text((60, 80 + i * 28), riga, fontsize=13, render_mode=3)
    esito, out = _esegui(doc)
    assert esito.avvisi["pagine_ocr"] == []          # resta una pagina testuale
    info = out[0].get_images(full=True)
    assert info, "l'immagine della scansione deve restare"
    img = Image.open(io.BytesIO(fitz.Pixmap(out, info[0][0]).tobytes("png")))
    letto = pytesseract.image_to_string(img).lower()
    assert "zanfretta" not in letto and "ermenegildo" not in letto
    assert "rovereto" in letto


@serve_ocr
def test_scansione_con_poco_testo_nello_strato_va_all_ocr():
    """Uno strato di testo che copre pochissimo della scansione non basta
    a fidarsi: la pagina viene riletta con l'OCR."""
    testo = "Il sig. Ermenegildo Zanfretta abita a Rovereto."
    doc = _scansione(testo)
    doc[0].insert_text((72, 150), testo, fontsize=14, render_mode=3)
    esito, out = _esegui(doc)
    assert esito.avvisi["pagine_ocr"] == [1]
    assert "zanfretta" not in _ocr(out[0]).lower()


# ------------------------------------------------------------
# C3: la pulizia di JavaScript non tocca oggetti innocenti
# ------------------------------------------------------------

def test_carattere_con_JS_nel_nome_non_viene_azzerato():
    doc, pagina = _pagina("Testo di prova con parole normali da leggere.")
    font = pagina.get_fonts()[0][0]
    doc.xref_set_key(font, "BaseFont", "/JSABCD+Helvetica")
    copia = fitz.open(stream=doc.tobytes(), filetype="pdf")
    stat = app.sanitize_pdf_objects(copia)
    assert stat["javascript"] == 0
    assert "BaseFont" in copia.xref_object(font)


# ------------------------------------------------------------
# A8 / A9: cosa finisce nei file scaricati
# ------------------------------------------------------------

def _risultato(nome, modo="codes"):
    return {
        "redaction_mode": modo, "source_name": nome, "output_bytes": b"%PDF-1.7",
        "mapping": [{"Codice": "PER-01", "Tipo": "PERSON",
                     "Testo originale": "Zanfretta", "Occorrenze": 1}],
        "log": [{"Pagina": 1, "Tipo": "PERSON", "Testo": "Ermenegildo Zanfretta"}],
    }


def test_lo_zip_non_contiene_la_tabella_di_accoppiamento():
    import zipfile
    zip_bytes = app.build_results_zip([_risultato("atto.pdf")], shared_mapping=None)
    nomi = zipfile.ZipFile(io.BytesIO(zip_bytes)).namelist()
    assert nomi == ["pseudonimizzato_atto.pdf"]


def test_nome_del_file_neutro_se_contiene_un_dato_oscurato():
    r = _risultato("Ricorso Zanfretta c Bragadin.pdf", modo="blackout")
    assert app.nome_file_uscita(r, 1) == "anonimizzato_documento_1.pdf"


def test_nome_del_file_conservato_se_non_contiene_dati_oscurati():
    r = _risultato("ricorso_2024_bozza.pdf", modo="blackout")
    assert app.nome_file_uscita(r, 1) == "anonimizzato_ricorso_2024_bozza.pdf"


# ------------------------------------------------------------
# PDF che non si possono aprire
# ------------------------------------------------------------

def test_pdf_con_password_da_un_errore_chiaro():
    doc, _ = _pagina()
    cifrato = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="segreta", owner_pw="x")
    with pytest.raises(app.DocumentoNonElaborabile):
        redact_pdf(cifrato, ENTITA, [], AnalizzatoreFinto())


@serve_ocr
def test_ocr_senza_parole_segnalato_anche_se_altre_pagine_hanno_redazioni():
    doc, _ = _pagina()
    doc.new_page()
    esito, out = _esegui(doc, ocr_dpi=150, ocr_lang="ita" if app.ITALIAN_AVAILABLE else "eng")
    assert COGNOME not in _testo(out)
    assert esito.avvisi["pagine_ocr_senza_parole"] == [2]
    assert any("OCR senza parole" in testo for _, testo in app.messaggi_avvisi(esito.avvisi))


def test_batch_supera_cinque_isola_scansioni_e_prosegue_dopo_errori(tmp_path, monkeypatch):
    origine = tmp_path / "origine"
    origine.mkdir()
    annidato = origine / "sottocartella"
    annidato.mkdir()
    destinazione = tmp_path / "risultati"
    pdf, _ = _pagina()
    originale = pdf.tobytes()
    for indice in range(7):
        cartella = origine if indice < 6 else annidato
        (cartella / f"{indice}_{COGNOME}.PDF").write_bytes(originale)

    scansione = _scansione("Riferimento privato nella scansione di prova")
    pdf.insert_pdf(scansione)
    (origine / "8_misto.pdf").write_bytes(pdf.tobytes())
    (origine / "00_danneggiato.pdf").write_bytes(b"non e' un PDF")
    (origine / "intatto.txt").write_text("file non PDF")
    analizzatore = AnalizzatoreFinto()
    monkeypatch.setattr(app, "initialize_analyzer", lambda: analizzatore)
    argomenti = [str(origine), str(destinazione), "--ricorsivo", "--ocr", "never"]

    assert app.avvia_batch(argomenti) == 1

    with (destinazione / "riepilogo_riservato.csv").open(encoding="utf-8-sig", newline="") as report:
        righe = list(csv.DictReader(report, delimiter=";"))
    assert len(righe) == 9
    assert righe[0]["Esito"] == "errore" and not righe[0]["PDF"]
    elaborati = [riga for riga in righe if riga["Esito"] == "elaborato"]
    assert len(elaborati) == 7
    assert analizzatore.chiamate == 8
    for riga in elaborati:
        assert riga["PDF"].startswith("pdf/documento_")
        assert COGNOME not in riga["PDF"]
        with fitz.open(destinazione / riga["PDF"]) as risultato:
            assert COGNOME not in _testo(risultato)
            assert not _nei_byte(risultato, COGNOME)
    verifica, = [riga for riga in righe if riga["Esito"] == "da verificare"]
    assert verifica["PDF"].startswith("da_verificare/")
    assert "Scansioni non lette (pagine 2)" in verifica["Dettagli"]
    assert (origine / f"0_{COGNOME}.PDF").read_bytes() == originale
    with pytest.raises(SystemExit) as exc:
        app.avvia_batch(argomenti)
    assert exc.value.code == 2


@serve_ocr
@pytest.mark.parametrize("angolo", [90, 180, 9])
def test_profilo_scansioni_rileva_il_nome_e_oscuramento_su_pagine_ruotate(angolo):
    import pytesseract
    from PIL import Image

    righe = [
        "Verbale di udienza per una pratica di esempio.",
        "Il sig. Ermenegildo Zanfretta compare dinanzi al giudice.",
        "Si prosegue con la lettura dei documenti depositati.",
        "Le parti richiamano gli atti contenuti nel fascicolo.",
        "Viene quindi disposta la continuazione dell'esame.",
        "La seduta prosegue secondo il calendario stabilito.",
    ]
    with fitz.open() as base, fitz.open() as doc:
        pagina = base.new_page()
        for indice, riga in enumerate(righe):
            pagina.insert_text((60, 140 + 32 * indice), riga, fontsize=14)
        img = Image.open(io.BytesIO(pagina.get_pixmap(dpi=185).tobytes("png")))
        scala = 72 / 185
        ruotata = img.rotate(angolo, expand=True, fillcolor="white")
        dati = io.BytesIO()
        ruotata.save(dati, format="PNG")
        pagina = doc.new_page(width=ruotata.width * scala, height=ruotata.height * scala)
        pagina.insert_image(pagina.rect, stream=dati.getvalue())

        lingua = "ita" if app.ITALIAN_AVAILABLE else "eng"
        esito, out = _esegui(doc, ocr_mode="scans", ocr_lang=lingua)
        assert any(COGNOME in riga["Testo"] for riga in esito.log)
        img = Image.open(io.BytesIO(out[0].get_pixmap(dpi=250).tobytes("png")))
        riallineata = img.rotate(-angolo, expand=True, fillcolor="white")
        testo = pytesseract.image_to_string(riallineata, lang=lingua).lower()
    assert COGNOME.lower() not in testo and "fascicolo" in testo


@serve_ocr
@pytest.mark.parametrize("angolo", [0, 90])
def test_profilo_scansioni_elimina_il_nome_dal_timbro_piccolo_e_conserva_il_testo(angolo):
    import pytesseract
    from PIL import Image

    doc, pagina = _pagina("Testo digitale selezionabile del verbale di esempio.")
    with doc, fitz.open() as timbro:
        impronta = timbro.new_page(width=160, height=32)
        impronta.insert_text((8, 22), "Assistito Zanfretta", fontsize=13)
        zona = fitz.Rect(72, 650, 232, 682)
        pagina.insert_image(zona, pixmap=impronta.get_pixmap(dpi=300))
        pagina.set_rotation(angolo)
        lingua = "ita" if app.ITALIAN_AVAILABLE else "eng"
        esito, out = _esegui(doc, ocr_mode="scans", ocr_lang=lingua)
    with out:
        assert "Testo digitale selezionabile" in _testo(out)
        assert any(riga["Metodo"] == "OCR" and COGNOME in riga["Testo"] for riga in esito.log)
        immagini = out[0].get_images(full=True)
        assert immagini
        for immagine in immagini:
            dati = fitz.Pixmap(out, immagine[0]).tobytes("png")
            testo = pytesseract.image_to_string(Image.open(io.BytesIO(dati)), lang=lingua, config="--psm 7")
            assert COGNOME.lower() not in testo.lower()


@serve_ocr
def test_profilo_scansioni_segnala_il_numero_incerto_con_pagina_e_zona(tmp_path, monkeypatch):
    origine = tmp_path / "originali"
    origine.mkdir()
    destinazione = tmp_path / "risultati"
    with _scansione("Numero documento") as doc:
        doc.save(origine / "scansione.pdf")

    letture = []

    def lettura_simulata(immagine, lingua, config):
        letture.append(config)
        testo, conf = ("72", 41) if len(letture) == 1 else ("73", 88)
        return [{"text": testo, "conf": conf, "line": (1, 1, 1), "box": fitz.Rect(50, 60, 90, 84)}]

    monkeypatch.setattr(app, "_leggi_ocr", lettura_simulata)
    monkeypatch.setattr(app, "_angolo_ocr", lambda _: 0)
    # la lettura e' simulata: il controllo sull'immagine vera non c'entra con questo test
    monkeypatch.setattr(app, "_testo_non_letto", lambda *_: [])
    monkeypatch.setattr(app, "initialize_analyzer", AnalizzatoreFinto)

    assert app.avvia_batch([str(origine), str(destinazione)]) == 1
    assert len(letture) == 2 and "--psm 7" in letture[1]
    with (destinazione / "riepilogo_riservato.csv").open(encoding="utf-8-sig", newline="") as report:
        riga, = csv.DictReader(report, delimiter=";")
    assert riga["Esito"] == "da verificare"
    assert "pagina 1: alto / sinistra" in riga["Dettagli"]
    assert "72" not in riga["Dettagli"] and "73" not in riga["Dettagli"]

"""
Anonimizzatore PDF
Basato su Microsoft Presidio + PyMuPDF + Tesseract OCR
Anonimizzazione locale di documenti legali italiani (testo + scansioni).

Licenza: GNU AGPL v3.0
(la versione è in __version__, più sotto)
"""

import argparse
import streamlit as st
import fitz  # PyMuPDF
import csv
import hashlib
import math
import statistics
import os
import re
import sys
import logging
import tempfile
import time
import unicodedata
import zipfile
from io import BytesIO, StringIO
from collections import Counter
from pathlib import Path
from typing import NamedTuple
from presidio_analyzer import (
    AnalyzerEngine,
    RecognizerRegistry,
    EntityRecognizer,
    Pattern,
    PatternRecognizer,
    RecognizerResult,
)
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_analyzer.predefined_recognizers import PhoneRecognizer

__version__ = "2.3.1"
# Limite per documento: il motore PDF lavora in memoria.
MAX_PDF_BYTES = 100 * 1024 * 1024

# Logging diagnostico (sostituisce i try/except: pass)
logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("anonimizzatore-pdf")


# ============================================================
# NIENTE RETE E NIENTE RESIDUI SU DISCO DURANTE L'ANALISI (D5)
# ============================================================

def _disable_suffix_list_download():
    """
    Il riconoscitore di email di Presidio usa tldextract, che al primo
    uso scarica l'elenco dei suffissi di dominio da publicsuffix.org e lo
    salva in ~/.cache. Non esce alcun dato del documento, ma l'app
    promette di non fare chiamate di rete durante l'analisi: qui si usa
    la copia dell'elenco inclusa nella libreria, senza rete e senza cache.
    """
    try:
        import tldextract
        tldextract.extract = tldextract.TLDExtract(cache_dir=None, suffix_list_urls=())
        return True
    except Exception as e:
        logger.warning("Impossibile disattivare il download di tldextract: %s",
                       type(e).__name__)
        return False


def _use_private_temp_dir(max_age_seconds=3600):
    """
    Tesseract lavora su file: ogni pagina letta con l'OCR passa, per
    qualche istante, da un file temporaneo. Qui quei file finiscono in
    una cartella dedicata all'app (riservata all'utente dove il sistema
    lo consente) e quelli rimasti da un'esecuzione interrotta vengono
    cancellati al riavvio. Si cancellano solo i file più vecchi di
    un'ora: in modalità server un'altra sessione può essere a metà di
    un OCR.
    """
    try:
        utente = os.environ.get("USERNAME") or os.environ.get("USER") or "utente"
        utente = re.sub(r"[^A-Za-z0-9_-]", "_", utente)
        cartella = os.path.join(tempfile.gettempdir(), f"anonimizzatore-pdf-{utente}")
        if os.path.basename(os.path.normpath(tempfile.gettempdir())).startswith("anonimizzatore-pdf-"):
            cartella = tempfile.gettempdir()        # già impostata in un giro precedente
        os.makedirs(cartella, mode=0o700, exist_ok=True)
        adesso = time.time()
        for nome in os.listdir(cartella):
            percorso = os.path.join(cartella, nome)
            try:
                if os.path.isfile(percorso) and adesso - os.path.getmtime(percorso) > max_age_seconds:
                    os.remove(percorso)
            except OSError:
                pass
        tempfile.tempdir = cartella
        return cartella
    except Exception as e:
        logger.warning("Cartella temporanea dedicata non disponibile: %s", type(e).__name__)
        return None


_disable_suffix_list_download()
_use_private_temp_dir()


# PyMuPDF 2.x non è supportato (requirements.txt lo esclude): dopo una
# rimozione sposta a sinistra il testo che segue sulla riga, che finisce
# sotto il riquadro. Con la rete di sicurezza di apply_redaction_plan
# nessun dato resta estraibile, ma si perdono parole vicine. L'installer
# Mac, fino alla 2.1.7, poteva installarlo: l'app lo dice chiaramente.
PYMUPDF_VERSION = getattr(fitz, "VersionBind", "0")


def pymupdf_supported(version=None):
    """True se la versione di PyMuPDF è tra quelle provate (1.24.5 - 1.x)."""
    try:
        parti = [int(x) for x in re.findall(r"\d+", version or PYMUPDF_VERSION)[:3]]
        parti += [0] * (3 - len(parti))
        return (1, 24, 5) <= tuple(parti) < (2, 0, 0)
    except Exception:
        return False


class DocumentoNonElaborabile(Exception):
    """Il PDF non si può elaborare in modo sicuro (protetto da password,
    illeggibile, pulizia finale non riuscita). Il messaggio è pensato per
    l'utente e non contiene mai testo del documento."""


class TestoResiduo(Exception):
    """Dopo la redazione resta testo estraibile sotto un riquadro: la
    pagina non può uscire così e viene oscurata per intero."""


class EsitoRedazione(NamedTuple):
    """Risultato di redact_pdf. Si spacchetta per posizione:
    pdf, log, mapping, avvisi = redact_pdf(...)."""
    pdf: bytes
    log: list
    mapping: list
    # Tutto ciò che l'utente deve sapere prima di fidarsi del file:
    #   pagine_fallite            analisi o OCR in errore → oscurate per intero
    #   pagine_ocr                pagine lette con l'OCR e ricostruite come immagine
    #   pagine_immagini_non_lette pagine testuali con immagini non passate all'OCR
    #   pagine_senza_ocr          scansioni non lette (Tesseract assente o "Mai OCR")
    #   campi_modulo              campi compilabili trasformati in testo
    #   pagine_ocr_incerto        pagine OCR con molte parole lette male e scartate
    #   pagine_ocr_senza_parole   pagine elaborate dall'OCR senza parole utilizzabili
    #   zone_ocr_da_verificare    pagina e posizione delle zone OCR dubbie
    #   termini_non_trovati       termini specifici senza alcun riscontro
    #   cognomi_non_propagati     cognomi oscurati solo accanto al nome
    #   ocr_senza_italiano        OCR eseguito senza la lingua italiana
    #   pagine_ritaglio_non_analizzato  pagine ritagliate non estese al foglio intero
    avvisi: dict


# ============================================================
# DETECTION TESSERACT OCR
# ============================================================
# L-02: cerchiamo PRIMA nei path di sistema (Program Files),
# DOPO in %LOCALAPPDATA% per evitare path hijacking
# L-01: niente try/except: pass cieco — logghiamo gli errori

TESSERACT_AVAILABLE = False
TESSERACT_PATH = None
TESSERACT_VERSION = None
ITALIAN_AVAILABLE = False
TESSERACT_INIT_ERROR = None

try:
    import pytesseract
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    if sys.platform == "win32":
        # ORDINE IMPORTANTE: prima i path di sistema (richiedono admin per
        # essere modificati), poi quelli utente. Mai il contrario.
        possible_paths = [
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
            os.path.expanduser(r"~\AppData\Local\Programs\Tesseract-OCR\tesseract.exe"),
            os.path.expanduser(r"~\AppData\Local\Tesseract-OCR\tesseract.exe"),
        ]
        for path in possible_paths:
            if os.path.exists(path):
                pytesseract.pytesseract.tesseract_cmd = path
                TESSERACT_PATH = path
                break

    TESSERACT_VERSION = str(pytesseract.get_tesseract_version())
    TESSERACT_AVAILABLE = True

    available_langs = pytesseract.get_languages(config="")
    ITALIAN_AVAILABLE = "ita" in available_langs

except ImportError as e:
    TESSERACT_INIT_ERROR = f"Modulo non disponibile: {type(e).__name__}"
    logger.warning("Tesseract/PIL non importabili: %s", e)
except Exception as e:
    # Niente più 'pass' silenzioso: registriamo l'errore
    TESSERACT_INIT_ERROR = f"{type(e).__name__}"
    logger.warning("Inizializzazione Tesseract fallita: %s", e)


# ============================================================
# FILTRO FALSI POSITIVI (R-01)
# ============================================================
# Il NER statistico (spaCy) scambia regolarmente parole di
# intestazione dei provvedimenti per nomi di persona o luoghi:
# "Firmato Da", "Emesso Da", "Numero", "Data", "SE'", "CAUSA"...
# Queste vanno scartate PRIMA della redazione, ma SOLO per le
# entità NER: le entità a pattern (codice fiscale, IBAN, ecc.)
# non producono questo tipo di falso positivo e non vanno filtrate.

# Tipi di entità prodotti dal NER statistico (filtrabili)
# R-25: DATE_TIME non c'è più. In italiano le date le produce solo il
# riconoscitore a pattern ItDateRecognizer, e i filtri pensati per i
# nomi (almeno tre lettere) le scartavano tutte.
NER_ENTITY_TYPES = {"PERSON", "LOCATION", "NRP", "ORGANIZATION"}

# Lunghezza minima di un token perché sia "sostanziale"
MIN_TOKEN_LEN = 3

# Parole di boilerplate legale/documentale che NON sono mai
# di per sé un dato personale (tutte minuscole, senza punteggiatura)
FALSE_POSITIVE_STOPWORDS = {
    # intestazioni e campi documento
    "numero", "data", "firmato", "emesso", "serial", "registro",
    "generale", "sezionale", "raccolta", "pubblicazione", "copia",
    "originale", "pagina", "oggetto", "conclusioni", "premesso",
    "rilevato", "ritenuto", "osserva", "letto", "visto",
    # istituzioni e ruoli
    "repubblica", "italiana", "italiano", "italia", "popolo",
    "corte", "appello", "cassazione", "tribunale", "giudice",
    "presidente", "consigliere", "consiglieri", "estensore",
    "relatore", "magistrato", "magistrati", "sezione", "sezioni",
    "civile", "penale", "unite", "collegio", "camera", "consiglio",
    "cancelliere", "cancelleria", "procura", "procuratore",
    "ministero", "pubblico",
    # abbreviazioni di citazione e formule di rito (R-07)
    "cass", "cassazione", "sez", "civ", "pen", "pqm", "epigrafe",
    "vero", "stato", "illustrissimi", "illustrissimo", "signori",
    "signore", "signora", "lussemburgo", "strasburgo", "giustizia",
    "cedu", "cgue", "corte", "europea", "unione", "trib", "app",
    "autorita", "autorità", "giudiziaria", "giudiziario",
    "giurisdizioni", "superiori", "foro", "patrocinante", "patrocinio",
    # intestazioni di contatto e fiscali (R-13)
    "tel", "fax", "cell", "cellulare", "pec", "mail", "email", "web",
    "piva", "iva",
    # formule di rito, ruoli e onorifici degli atti di parte (R-14)
    "contro", "premessa", "premesse", "codesto", "codesta",
    "assicurato", "assicurata", "assicurati", "assicurate",
    "contraente", "danneggiato", "danneggiata", "danneggiati",
    "ill", "illmo", "illma", "lillmo", "lillma", "illmi",
    "spett", "spettle", "spettabile", "onorevole", "sigg",
    "targa", "targhe", "targato", "targata", "targati", "targate",
    # atti, ruoli tecnici e lessico assicurativo/medico (R-15)
    "comparsa", "comparse", "costituzione", "citazione", "memoria",
    "conclusionale", "ctu", "ctp", "ausiliario", "avvti", "dottssa",
    "lucro", "cessante", "polizza", "polizze", "indennizzo",
    "massimale", "franchigia", "frattura", "fratture", "scoppio",
    "lesione", "lesioni", "postumi", "invalidita", "invalidità",
    "inabilita", "inabilità",
    # prefissi di indirizzo: l'odonimo resta protetto, il prefisso no
    "via", "viale", "piazza", "piazzale", "corso", "largo", "vicolo",
    "strada", "località", "localita", "frazione", "contrada",
    # termini processuali
    "sentenza", "ordinanza", "decreto", "ricorso", "controricorso",
    "interlocutoria", "interlocutorio", "appellante", "appellata",
    "appellato", "appellati", "appellate", "ricorrente", "ricorrenti",
    "resistente", "resistenti", "controricorrente", "controricorrenti",
    "convenuto", "convenuta", "attore", "attrice", "contumace",
    "contumaci", "interveniente", "intervenuta", "intervenuto",
    "difensore", "difensori", "udienza", "giudizio", "causa",
    "merito", "istruttoria", "dispositivo", "motivi", "motivazione",
    "fatto", "fatti", "diritto", "svolgimento", "processo",
    "procedimento", "legge", "articolo", "artt", "art", "comma",
    "codice", "fiscale", "spese", "compensi", "interessi",
    "rivalutazione",
    # R-18: intestazioni dei piani di ammortamento bancari, che il NER
    # scambia per luoghi ("Rata Importo Quota" → LOCATION)
    "rata", "rate", "importo", "quota", "residuo", "scadenza",
    "ammortamento", "rientro", "capitale", "totale", "totali",
    "mutuo", "mutuataria",
    "mutuatario", "mutuante", "garante", "ipotecaria", "ipoteca",
    # R-22: lessico delle cessioni di crediti ("Banca Cedente")
    "cedente", "cedenti", "cessionaria", "cessionario", "ottenere",
    # titoli professionali e abbreviazioni di ruolo
    "avv", "avvocato", "avvocati", "dott", "ssa", "sig", "sigra",
    "prof", "ing", "geom", "rag", "notaio", "rel", "est", "cons",
    "pres",
    # enti ricorrenti nei documenti legali
    "istituto", "nazionale", "assicurazione", "assicurazioni",
    "infortuni", "lavoro", "inail", "inps", "agenzia", "entrate",
    "comune", "provincia", "regione", "societa", "società", "soc",
    "coop", "srl", "spa", "sas", "snc",
    # preposizioni/congiunzioni che finiscono dentro le entità
    "da", "di", "del", "della", "dei", "delle", "il", "lo", "la",
    "le", "ed", "in", "per", "con", "su", "al", "ai", "gia", "già",
    "nome", "se",
}

# Punteggiatura da rimuovere ai bordi dei token
_TOKEN_PUNCT = ".,;:()[]{}'\"«»–—-’‘“”/\\"

# R-07: numeri romani validi (sezioni, capi, articoli: "III", "XVI"...)
# Regex stretta: accetta solo numeri romani ben formati, non parole
# che usano per caso solo le lettere I/V/X/L/C/D/M.
_ROMAN_NUMERAL_RE = re.compile(
    r"m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})"
)

# R-07: date italiane scambiate dal pattern PHONE_NUMBER per telefoni
# (es. "3.9.2009")
_DATE_LIKE_RE = re.compile(r"\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4}")

# R-25/R-26: una data vera — numerica (20/05/1989, 20.05.89) o con il
# mese in lettere (20 maggio 1989, 3 apr. 1988).
_MESI = (r"gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|"
         r"settembre|ottobre|novembre|dicembre|gen|feb|mar|apr|mag|giu|"
         r"lug|ago|set|sett|ott|nov|dic")
_DATE_FULL_RE = re.compile(
    r"\b\d{1,2}\s*[./\-]\s*\d{1,2}\s*[./\-]\s*(?:\d{4}|\d{2})\b"
    rf"|\b\d{{1,2}}(?:°|º)?\s+(?i:{_MESI})\.?\s+\d{{4}}\b"
)


def restrict_date_span(full_text, start, end):
    """
    R-25: riduce un'entità DATE_TIME alla data vera che contiene.

    Prima le date passavano dal filtro dei nomi (trim_ner_span), che
    tiene solo le parole con almeno tre lettere: "20/05/1989" non ne ha
    nessuna e veniva scartata. Per questo la casella "Date" non oscurava
    praticamente nulla, a qualunque soglia. Ritorna (start, end) della
    data, o None se l'entità non contiene una data completa (un anno da
    solo, un orario, "mercoledì").
    """
    m = _DATE_FULL_RE.search(full_text, start, end)
    if not m:
        return None
    return m.start(), m.end()

# R-13: numeri di ruolo/registro scambiati per telefoni ("3 26972/2008"):
# qualsiasi cosa che termina con /anno è una citazione, non un telefono
_DOCKET_LIKE_RE = re.compile(r".*\d\s*/\s*(19|20)\d{2}\b.*")

# R-18: importi in valuta scambiati per telefoni nei piani di
# ammortamento ("8.765,42", "337,83"). Il discriminante è la virgola
# decimale: nessun numero di telefono la contiene.
_AMOUNT_LIKE_RE = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{1,2}")


def _clean_token(token):
    """Normalizza un token: rimuove punteggiatura ai bordi e minuscolizza."""
    return token.strip(_TOKEN_PUNCT).lower()


def _is_substantive_token(token):
    """
    True se il token "conta" per giudicare un'entità NER: almeno 3
    lettere, non boilerplate legale, non un numero romano.
    """
    clean = _clean_token(token)
    letters = "".join(c for c in clean if c.isalpha())
    if len(letters) < MIN_TOKEN_LEN:
        return False
    if clean in FALSE_POSITIVE_STOPWORDS or letters in FALSE_POSITIVE_STOPWORDS:
        return False
    if _ROMAN_NUMERAL_RE.fullmatch(letters):
        return False
    return True


# B1: parole della stoplist che sono anche cognomi italiani diffusi.
# "Mario Piazza", "Giuseppe Giudice", "Anna Corso", "Rosa Italiano":
# tagliare il bordo dell'entità lasciava in chiaro il cognome (e, non
# essendo propagato, lo lasciava in chiaro in tutto l'atto).
_STOPWORDS_ANCHE_COGNOMI = {
    "piazza", "corso", "strada", "largo", "giudice", "corte", "camera",
    "consiglio", "italiano", "italia", "signore", "causa", "comune",
    "civile", "generale", "capitale", "garante", "popolo", "giustizia",
    "notaio", "merito", "lavoro", "stato", "vero",
}
# dopo un prefisso di via, l'indirizzo prosegue: "Piazza Dante 3",
# "Corso Italia 12", "Piazza delle Donne Lavoratrici"
_ADDRESS_CONTINUES_RE = re.compile(
    r"\s*,?\s*(?:(?:di|del|della|dello|dei|degli|delle)\s+)?(?:[A-ZÀ-Ý]|\d)")
_APOSTROFI = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})
# forme elise: "dell'Alonzi", "all'Amico", "D'Alonzi"
_ELISIONE_RE = re.compile(r"^(?:d|l|dell|all|nell|sull|dall|coll)'(.+)$", re.IGNORECASE)


def _norm_token(token):
    """Token normalizzato per i confronti: apostrofi tipografici resi
    dritti, punteggiatura ai bordi tolta, minuscolo."""
    return unicodedata.normalize("NFKC", token).translate(_APOSTROFI).strip(_TOKEN_PUNCT).lower()


def _is_short_name_token(token):
    """Cognome di due lettere ("Re", "Fo", "Hu", "Li"): iniziale
    maiuscola, solo lettere, non una preposizione della stoplist."""
    grezzo = token.strip(_TOKEN_PUNCT)
    return (len(grezzo) == 2 and grezzo.isalpha() and grezzo[:1].isupper()
            and grezzo.lower() not in FALSE_POSITIVE_STOPWORDS)


def _is_surname_like_stopword(token, following=""):
    """
    True se una parola della stoplist qui fa da cognome: iniziale
    maiuscola, è tra quelle che sono anche cognomi e — se è un prefisso
    di via — l'indirizzo non prosegue ("Mario Piazza in udienza" sì,
    "Mario Piazza Dante 3" no).
    """
    grezzo = token.strip(_TOKEN_PUNCT)
    pulito = grezzo.lower()
    if not grezzo[:1].isupper() or pulito not in _STOPWORDS_ANCHE_COGNOMI:
        return False
    if pulito in _STREET_PREFIXES and _ADDRESS_CONTINUES_RE.match(following):
        return False
    return True


def _keeps_name_whole(tokens, indice, following=""):
    """
    B1: il token al bordo va tenuto perché è il cognome (o il nome) di
    un'entità di due parole: toglierlo lascerebbe un solo token.
    Vale per le parole comuni che sono anche cognomi e per i cognomi di
    due lettere. Con tre o più token il bordo è boilerplate come prima
    ("Giulio Castellani Giudice" → "Giulio Castellani").
    """
    if len(tokens) != 2:
        return False
    token = tokens[indice].group()
    altro = tokens[1 - indice].group()
    if not (_is_substantive_token(altro) and altro.strip(_TOKEN_PUNCT)[:1].isupper()):
        return False
    if _is_short_name_token(token):
        return True
    # le parole comuni si salvano solo in coda: in testa "Giudice Rossi",
    # "Notaio Verdi" sono quasi sempre ruolo + cognome
    return indice == 1 and _is_surname_like_stopword(token, following)


def _is_name_remainder(text):
    """
    B1: ciò che resta di un'entità già in parte oscurata è ancora un
    pezzo di nome? "Giudice" dopo che "Giuseppe" è stato coperto da
    un'altra entità è il cognome, non boilerplate: il resto dell'entità
    ha superato i filtri proprio perché quella parola fa da cognome.
    """
    parole = text.split()
    return bool(parole) and all(
        _is_short_name_token(t)
        or (t.strip(_TOKEN_PUNCT)[:1].isupper()
            and t.strip(_TOKEN_PUNCT).lower() in _STOPWORDS_ANCHE_COGNOMI)
        for t in parole)


def is_false_positive(entity_type, text):
    """
    R-01: True se l'entità rilevata è quasi certamente un falso positivo.

    Per le entità NER (PERSON, LOCATION, ...):
    - testo troppo corto ("SE'", "S", "Da") → falso positivo
    - nessun token sostanziale: solo frammenti, numeri, numeri romani
      ("III") o boilerplate legale ("Firmato Da", "Cass", "Sez",
      "P.q.m", "Ordinanza Interlocutoria") → falso positivo

    R-07: un PHONE_NUMBER con la forma di una data ("3.9.2009") è una
    data, non un telefono.
    """
    stripped = text.strip()
    if entity_type == "PHONE_NUMBER" and (
            _DATE_LIKE_RE.fullmatch(stripped)
            or _DOCKET_LIKE_RE.fullmatch(stripped)
            # R-14: un numero nudo di ≤7 cifre senza separatori né
            # prefisso non è un telefono italiano ("n. 16990" è una
            # massima di Cassazione)
            or re.fullmatch(r"\d{1,7}", stripped)
            # R-18: importi in valuta ("8.765,42", "337,83 288,58")
            or all(_AMOUNT_LIKE_RE.fullmatch(t) for t in stripped.split())):
        return True
    if entity_type not in NER_ENTITY_TYPES:
        return False
    if len(stripped) < MIN_TOKEN_LEN:
        return True
    parole = stripped.split()
    # B1: due o più cognomi corti di fila sono un nome ("Hu Bo")
    if (entity_type == "PERSON" and len(parole) >= 2
            and all(_is_short_name_token(t) for t in parole)):
        return False
    return not any(_is_substantive_token(t) for t in parole)


# R-14: i prefissi di indirizzo restano nell'entità quando sono in
# TESTA ("Piazza delle Donne Lavoratrici" non deve diventare "Donne
# Lavoratrici"), ma vengono trimmati quando sono in CODA, incollati a
# un nome ("Sandro Carlo Ferretti Via" → "Sandro Carlo Ferretti").
_STREET_PREFIXES = {
    "via", "viale", "piazza", "piazzale", "corso", "largo", "vicolo",
    "strada", "località", "localita", "frazione", "contrada",
}


def trim_ner_span(full_text, start, end):
    """
    R-07: restringe un'entità NER ai soli token sostanziali, eliminando
    dai BORDI il boilerplate catturato per errore dal modello:
    "BELTRAMI Emesso Da" → "BELTRAMI"; "Ottavio Beltrami - Presidente dott"
    → "Ottavio Beltrami". (Migliora anche la coerenza dei codici di
    pseudonimizzazione: "Zanardi - Consigliere" e "Zanardi" diventano
    la stessa entità.)

    Ritorna (start, end) aggiustati, o None se non resta nulla.
    """
    tokens = list(re.finditer(r"\S+", full_text[start:end]))
    # B1: "Hu Bo" — solo cognomi corti, nessun token "sostanziale"
    if len(tokens) >= 2 and all(_is_short_name_token(t.group()) for t in tokens):
        return start + tokens[0].start(), start + tokens[-1].end()
    while tokens and not _is_substantive_token(tokens[0].group()):
        # R-14: "Piazza/Via/..." in testa apre un indirizzo: si tiene
        if _clean_token(tokens[0].group()) in _STREET_PREFIXES:
            break
        # B1: "Hu Wei" — il nome di due lettere resta con il cognome
        if _keeps_name_whole(tokens, 0):
            break
        # R-22: la particella di un cognome composto resta nel nome
        # ("DE LUCA MARIO", "Di Pietro"): toglierla lascerebbe in
        # chiaro un indizio sul cognome.
        if (_clean_token(tokens[0].group()) in _SURNAME_PARTICLES
                and tokens[0].group()[:1].isupper() and len(tokens) > 1
                and _is_substantive_token(tokens[1].group())):
            break
        tokens.pop(0)
    while tokens and not _is_substantive_token(tokens[-1].group()):
        # B1: "Mario Piazza", "Giuseppe Giudice", "Giovanni Re" — la
        # parola comune (o di due lettere) qui è il cognome
        dopo = full_text[start + tokens[-1].end():start + tokens[-1].end() + 24]
        if _keeps_name_whole(tokens, len(tokens) - 1, dopo):
            break
        tokens.pop()
    if not tokens:
        return None
    new_start = start + tokens[0].start()
    new_end = start + tokens[-1].end()
    # R-13: la punteggiatura ai bordi non entra nell'entità
    # ("Milano," → "Milano")
    span = full_text[new_start:new_end]
    lead = len(span) - len(span.lstrip(_TOKEN_PUNCT))
    trail = len(span) - len(span.rstrip(_TOKEN_PUNCT))
    if lead + trail >= len(span):
        return None
    return new_start + lead, new_end - trail


# R-08: citazioni giurisprudenziali — nomi di precedenti pubblicati
# (Köbler, Lucchini, "FY c. Profi Credit Polska"...), non dati personali
# da proteggere. Anonimizzarli distruggerebbe le citazioni. Li
# riconosciamo dal contesto: numero di causa CGUE ("C-224/01", anche
# spezzato dall'a-capo: "C- 869/19", "C-40/") o marcatori tipici
# ("CGUE", "in causa", "cause riunite") nelle vicinanze, oppure il
# formato "X c. Y" tipico delle cause.
#
# Rete di sicurezza: se un nome di PARTE compare per caso vicino a una
# citazione, quell'occorrenza viene comunque coperta dalla propagazione
# dei nomi (R-04), che lavora su tutte le altre occorrenze rilevate.
_ECJ_CASE_RE = re.compile(r"\bC\s?[-‑]\s?\d{1,4}\s?/\s?\d{0,4}")
# R-13: aggiunti i marcatori delle citazioni nazionali — "Cass., n.
# 12908/2004; Trib. Bari, 25.05.2005" è giurisprudenza, non un luogo
# da proteggere.
#
# B2: i marcatori sono di due tipi, con regole diverse.
# - Europei (CGUE, CEDU, "cause riunite", numero di causa): i precedenti
#   si citano col NOME ("Köbler"), quindi valgono per le persone, in una
#   finestra di 90 caratteri.
# - Nazionali ("Cass.", "Trib.", "Sez. Un."): si citano con la sede e la
#   data ("Trib. Bari, 25.05.2005"), mai col nome di una persona. Valgono
#   solo per luoghi e date, e solo se il marcatore sta SUBITO PRIMA.
#   Prima bastava un "Trib." entro 90 caratteri — da una parte o
#   dall'altra — per lasciare in chiaro il nome di una parte ("Trib.
#   Trento, R.G. 123/2024 - ricorrente Carla Nerozzi").
# "in causa" non è più un marcatore: "la chiamata in causa di Giovanni
# Verdolin" è un atto del processo, non una citazione; le cause europee
# sono già riconosciute dal numero ("nella causa C-224/01").
_EU_CITATION_MARKER_RE = re.compile(
    r"\b(CGUE|CEDU|Corte\s+giust\w*|cause\s+riunite)", re.IGNORECASE
)
_NATIONAL_CITATION_MARKER_RE = re.compile(
    r"\b(Cass\.|Trib\.|Sez\.\s*Un)", re.IGNORECASE
)
_VERSUS_RE = re.compile(r"\s[cC]\.\s")
_CITATION_WINDOW = 90
_NATIONAL_CITATION_BEFORE = 40


def is_case_citation(full_text, start, end, entity_type=None):
    """
    True se l'entità è (quasi certamente) parte di un precedente citato.
    `entity_type` "PERSON" esclude i marcatori nazionali (vedi sopra).
    """
    span = full_text[start:end]
    if _VERSUS_RE.search(span):
        return True  # "Farrell c. Whitty", "FY c. Profi Credit Polska"
    window = full_text[max(0, start - _CITATION_WINDOW):end + _CITATION_WINDOW]
    if _ECJ_CASE_RE.search(window) or _EU_CITATION_MARKER_RE.search(window):
        return True
    if entity_type == "PERSON":
        return False
    prima = full_text[max(0, start - _NATIONAL_CITATION_BEFORE):start]
    return bool(_NATIONAL_CITATION_MARKER_RE.search(prima))


# ============================================================
# RI-TIPO CITTÀ (R-13)
# ============================================================
# spaCy a volte etichetta le città come PERSON ("Milano", "San
# Martino"): l'entità viene comunque redatta, ma nella tabella di
# accoppiamento il tipo (e il prefisso del codice) risultano sbagliati
# e il token finirebbe nella propagazione dei nomi di persona.
# Ri-tipizziamo a LOCATION i capoluoghi e i toponimi "San/Santa...".

_CAPOLUOGHI = {
    "agrigento", "alessandria", "ancona", "aosta", "arezzo", "ascoli piceno",
    "asti", "avellino", "bari", "barletta", "belluno", "benevento", "bergamo",
    "biella", "bologna", "bolzano", "brescia", "brindisi", "cagliari",
    "caltanissetta", "campobasso", "caserta", "catania", "catanzaro", "chieti",
    "como", "cosenza", "cremona", "crotone", "cuneo", "enna", "fermo",
    "ferrara", "firenze", "foggia", "forlì", "forli", "frosinone", "genova",
    "gorizia", "grosseto", "imperia", "isernia", "la spezia", "l'aquila",
    "laquila", "latina", "lecce", "lecco", "livorno", "lodi", "lucca",
    "macerata", "mantova", "massa", "matera", "messina", "milano", "modena",
    "monza", "napoli", "novara", "nuoro", "oristano", "padova", "palermo",
    "parma", "pavia", "perugia", "pesaro", "pescara", "piacenza", "pisa",
    "pistoia", "pordenone", "potenza", "prato", "ragusa", "ravenna",
    "reggio calabria", "reggio emilia", "rieti", "rimini", "roma", "rovigo",
    "salerno", "sassari", "savona", "siena", "siracusa", "sondrio", "taranto",
    "teramo", "terni", "torino", "trani", "trapani", "trento", "treviso",
    "trieste", "udine", "varese", "venezia", "verbania", "vercelli", "verona",
    "vibo valentia", "vicenza", "viterbo",
}

_SAN_PREFIXES = {"san", "santa", "santo", "sant"}


# R-14: società etichettate come persone ("ITAS", "CARROZZERIA
# MODERNA"). Il marcatore societario può stare dentro l'entità o
# subito dopo ("ITAS" seguita da "Mutua", "MODERNA" seguita da
# "S.N.C."): in entrambi i casi il tipo giusto è ORGANIZATION.
# L'entità resta redatta (codice [ORG-nn]) ma non inquina più la
# propagazione dei nomi di persona.
_ORG_MARKERS = {
    "mutua", "spa", "srl", "srls", "snc", "sas", "sapa", "scarl",
    "scpa", "coop", "cooperativa", "consorzio", "assicurazione",
    "assicurazioni", "banca", "carrozzeria", "officina",
    "ditta", "azienda", "gruppo", "holding", "fondazione",
    "associazione", "condominio", "istituto", "ente", "societa",
    "società", "compagnia",
}


def _has_org_marker(token):
    clean = _clean_token(token)
    letters = "".join(c for c in clean if c.isalpha())
    return clean in _ORG_MARKERS or letters in _ORG_MARKERS


def retype_company_as_org(entity_type, text, following_text=""):
    """PERSON che è in realtà una società → ORGANIZATION."""
    if entity_type != "PERSON":
        return entity_type
    if any(_has_org_marker(t) for t in text.split()):
        return "ORGANIZATION"
    # marcatore subito dopo l'entità ("ITAS ⌇Mutua", "MODERNA ⌇S.N.C.")
    following = following_text.split()
    if following and _has_org_marker(following[0]):
        return "ORGANIZATION"
    return entity_type


# R-14: marca/modello del veicolo non sono dati di persona
# ("automezzo Jeep Compass"): se l'entità segue DIRETTAMENTE una
# parola-veicolo, non va redatta (la targa è protetta a parte).
_VEHICLE_BEFORE_RE = re.compile(
    r"(automezzo|autovettura|vettura|veicolo|automobile|autocarro"
    r"|motociclo|ciclomotore|modello|marca)\s+$", re.IGNORECASE
)


# B2: marche e modelli diffusi. Dopo "autovettura" può venire una marca
# ("autovettura Fiat Panda") ma anche una persona ("il conducente
# dell'autovettura Luigi Bianchetti"): un'entità di più parole senza
# una marca nota è una persona e va oscurata.
_MARCHE_VEICOLI = {
    "abarth", "alfa", "romeo", "audi", "bmw", "byd", "chevrolet", "citroen",
    "citroën", "cupra", "dacia", "daewoo", "daihatsu", "ducati", "ferrari",
    "fiat", "ford", "honda", "hyundai", "iveco", "jaguar", "jeep", "kawasaki",
    "kia", "ktm", "lamborghini", "lancia", "land", "rover", "lexus", "maserati",
    "mazda", "mercedes", "mercedes-benz", "mini", "mitsubishi", "nissan",
    "opel", "peugeot", "piaggio", "porsche", "renault", "seat", "skoda",
    "smart", "ssangyong", "subaru", "suzuki", "tesla", "toyota", "vespa",
    "volkswagen", "volvo", "yamaha",
    # modelli che il NER scambia più spesso per nomi
    "panda", "punto", "tipo", "compass", "renegade", "golf", "polo", "clio",
    "corsa", "fiesta", "focus", "giulia", "giulietta", "stelvio", "ypsilon",
    "duster", "sandero", "qashqai", "yaris", "ducato", "doblo", "doblò",
}


def is_vehicle_description(full_text, start, end=None):
    """
    True se l'entità è marca/modello di un veicolo: segue direttamente
    una parola-veicolo e — conoscendone la fine — è una parola sola
    ("il veicolo Punto") oppure contiene una marca nota.
    """
    if not _VEHICLE_BEFORE_RE.search(full_text[max(0, start - 25):start]):
        return False
    if end is None:
        return True
    parole = [t for t in (_clean_token(t) for t in full_text[start:end].split()) if t]
    if len(parole) <= 1:
        return True
    return any(t in _MARCHE_VEICOLI for t in parole)


# Parole che precedono un marcatore societario senza essere il nome
# della società ("detta società", "la compagnia")
_ORG_TOKEN_EXCLUDE = {
    "detta", "predetta", "suddetta", "tale", "altra", "stessa",
    "medesima", "citata", "propria", "nostra", "vostra", "loro",
}

# R-17: parole che possono precedere una forma giuridica senza far parte
# della ragione sociale. NB: NON si usa qui l'intera stoplist legale,
# perché contiene parole che nei nomi societari sono legittime
# ("Italia", "Nazionale", "Assicurazioni"): scartarle spezzerebbe il nome.
_ORG_NAME_BOILERPLATE = {
    "spett", "spettle", "spettabile", "signori", "signora", "signor",
    "contro", "presso", "sede", "cliente", "controparte", "convenuta",
    "attrice", "ricorrente", "resistente", "terza", "terzo",
    "creditrice", "debitrice", "cedente", "cessionaria",
    # struttura giudiziaria: mai parte di una ragione sociale
    "sezione", "sezioni", "tribunale", "corte", "procura", "ufficio",
    "camera", "collegio", "giudice", "cancelleria",
}

# Quanti token risalire al massimo per ricostruire la ragione sociale
_ORG_NAME_MAX_TOKENS = 4


def trim_org_span(full_text, start, end):
    """
    R-17: trim dedicato alle ORGANIZZAZIONI.

    Il trim generico (trim_ner_span) toglie dai bordi tutto ciò che è
    nella stoplist legale: su una ragione sociale distruggerebbe il
    nome ("Società MONDI ITALIA SRL" → "MONDI", perché "italia" è in
    stoplist). Qui togliamo SOLO la forma giuridica e i generici
    ("Società", "S.r.l.", "Banca", "Carrozzeria"...), preservando
    intatto il nome distintivo — che è il dato da proteggere.
    """
    tokens = list(re.finditer(r"\S+", full_text[start:end]))
    while tokens and _has_org_marker(tokens[0].group()):
        tokens.pop(0)
    while tokens and _has_org_marker(tokens[-1].group()):
        tokens.pop()
    # via la punteggiatura ai bordi e i token senza lettere
    while tokens and not any(c.isalnum() for c in tokens[0].group()):
        tokens.pop(0)
    while tokens and not any(c.isalnum() for c in tokens[-1].group()):
        tokens.pop()
    if not tokens:
        return None
    new_start = start + tokens[0].start()
    new_end = start + tokens[-1].end()
    span = full_text[new_start:new_end]
    lead = len(span) - len(span.lstrip(_TOKEN_PUNCT))
    trail = len(span) - len(span.rstrip(_TOKEN_PUNCT))
    if lead + trail >= len(span):
        return None
    return new_start + lead, new_end - trail


def collect_org_tokens(analysis):
    """
    R-14: token delle società, per la propagazione doc-wide
    ("ITAS Mutua" a pag. 1 rende ORGANIZATION anche la "ITAS" nuda a
    pag. 3). Due fonti:
    1. entità già ri-tipizzate ORGANIZATION;
    2. scansione del testo semplice: parola maiuscola seguita da un
       marcatore societario ("ITAS ⌇Mutua", "MODERNA ⌇S.N.C.") — copre
       i casi in cui il NER non ha prodotto alcuna entità lì.
    """
    tokens = set()
    full_text = analysis["full_text"]
    for r in analysis["results"]:
        if r.entity_type != "ORGANIZATION":
            continue
        for token in full_text[r.start:r.end].split():
            clean = _clean_token(token)
            if len(clean) >= MIN_TOKEN_LEN and clean not in _ORG_MARKERS:
                tokens.add(clean)
    entries = analysis["entries"]
    # R-17: dalla forma giuridica si risale all'INTERA ragione sociale.
    # Prima si guardava solo la parola immediatamente precedente al
    # marcatore: "MONDI ITALIA SRL" perdeva "MONDI", perché il vicino di
    # "SRL" era "ITALIA" — che è in stoplist (Repubblica Italiana...) e
    # veniva scartato, azzerando il rilevamento dell'intera società.
    # Ora si risale la catena di token con iniziale maiuscola, saltando i
    # marcatori intermedi ("Findomestic Banca S.p.A." → "Findomestic").
    for i, entry in enumerate(entries):
        if not _has_org_marker(entry["text"]):
            continue
        nome = []
        j = i - 1
        while j >= 0 and len(nome) < _ORG_NAME_MAX_TOKENS:
            testo = entries[j]["text"]
            clean = _clean_token(testo)
            if _has_org_marker(testo):
                j -= 1          # altro pezzo della forma giuridica: prosegui
                continue
            if (testo[:1].isupper()
                    and len(clean) >= MIN_TOKEN_LEN
                    and clean.replace("'", "").isalpha()
                    and clean not in _ORG_TOKEN_EXCLUDE
                    and clean not in _ORG_NAME_BOILERPLATE):
                nome.append(clean)
                j -= 1
                continue
            break
        tokens.update(nome)
    return tokens


def is_known_org(entity_text, org_tokens):
    """True se TUTTI i token sostanziali dell'entità sono di società note."""
    if not org_tokens:
        return False
    substantive = [
        _clean_token(t) for t in entity_text.split()
        if _is_substantive_token(t)
    ]
    return bool(substantive) and all(t in org_tokens for t in substantive)


def retype_city_as_location(entity_type, text):
    """Ritorna il tipo corretto: PERSON che è in realtà una città → LOCATION."""
    if entity_type != "PERSON":
        return entity_type
    norm = " ".join(t for t in (_clean_token(tok) for tok in text.split()) if t)
    if norm in _CAPOLUOGHI:
        return "LOCATION"
    first = norm.split()[0] if norm else ""
    if first in _SAN_PREFIXES or first.startswith("sant'"):
        return "LOCATION"
    return entity_type


# ============================================================
# MAPPA PAROLA → COORDINATE (R-02)
# ============================================================
# Sostituisce page.search_for(testo_trovato): search_for è
# case-insensitive e cerca SOTTOSTRINGHE, quindi un'entità "SE'"
# oscurava "se" dentro "sentenza", "spese", "pretese"...
# Con la mappa parola→rettangolo oscuriamo SOLO l'occorrenza
# effettivamente rilevata dall'analisi, alle sue coordinate.

def build_word_map(page):
    """
    Estrae le parole della pagina con le loro coordinate.

    Ritorna (full_text, entries) dove full_text è il testo
    ricostruito (parole separate da spazio) e entries è una lista
    di dict {start, end, rect, text} con gli offset di ogni parola
    dentro full_text.
    """
    words = page.get_text("words")
    # Ordine di lettura: blocco, riga, parola
    words.sort(key=lambda w: (w[5], w[6], w[7]))
    righe = _text_lines_with_direction(page)
    full_text = ""
    entries = []
    for w in words:
        token = w[4].strip()
        if not token:
            continue
        if full_text:
            full_text += " "
        start = len(full_text)
        full_text += token
        rect = fitz.Rect(w[0], w[1], w[2], w[3])
        entries.append({
            "start": start,
            "end": len(full_text),
            "rect": rect,
            "text": token,
            "line": (w[5], w[6]),  # (blocco, riga) — per raggruppare i codici
            # C1: la rimozione "a fascia" vale solo per il testo orizzontale
            "horizontal": _is_horizontal_word(rect, token, righe),
        })
    return full_text, entries


def _text_lines_with_direction(page):
    """Righe di testo della pagina come (rettangolo, direzione)."""
    righe = []
    try:
        for blocco in page.get_text("dict").get("blocks", []):
            for riga in blocco.get("lines", []):
                righe.append((fitz.Rect(riga["bbox"]), riga.get("dir", (1, 0))))
    except Exception as e:
        logger.warning("Direzione delle righe non disponibile: %s", type(e).__name__)
    return righe


def _is_horizontal_word(rect, text, righe):
    """
    True solo se la parola è scritta in orizzontale: la riga che la
    contiene ha direzione orizzontale E la forma del rettangolo è quella
    di una parola stesa (non più alta che larga). Nel dubbio False: per
    il testo ruotato — timbri verticali a margine ("Firmato Da: ..."),
    filigrane diagonali — la fascia centrale attraverserebbe solo le
    lettere di mezzo, lasciando estraibili le altre.
    """
    if len(text) > 2 and rect.width < rect.height * 0.6:
        return False
    centro = fitz.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
    scelta = None
    for bbox, direzione in righe:
        if bbox.contains(centro):
            area = abs(bbox.width * bbox.height)
            if scelta is None or area < scelta[0]:
                scelta = (area, direzione)
    if scelta is None:
        return False
    return abs(scelta[1][1]) < 0.02


def rects_for_span(entries, start, end):
    """Rettangoli delle parole che si sovrappongono allo span [start, end)."""
    return [
        (i, e["rect"]) for i, e in enumerate(entries)
        if e["start"] < end and e["end"] > start
    ]


def shrink_redact_rect(rect):
    """
    Restringe leggermente il rettangolo di redazione.

    apply_redactions() rimuove OGNI carattere il cui bounding box
    interseca il rettangolo: con interlinee strette o testo ruotato
    (es. filigrane diagonali "copia comunicata ai soli fini...")
    un rettangolo a piena altezza mutila anche i caratteri delle
    righe adiacenti. I caratteri della parola bersaglio attraversano
    comunque la fascia centrale, quindi vengono sempre rimossi.
    """
    v = min(1.0, rect.height * 0.15)
    h = min(0.3, rect.width * 0.05)
    return fitz.Rect(rect.x0 + h, rect.y0 + v, rect.x1 - h, rect.y1 - v)


def text_removal_rect(rect):
    """
    C1: fascia centrale della parola, usata SOLO per rimuovere il testo.

    Con interlinea stretta, o con caratteri dal riquadro alto, i riquadri
    delle parole si sovrappongono a quelli delle righe vicine per più dei
    2 punti che shrink_redact_rect toglie: apply_redactions cancellava
    così anche parole non sensibili delle righe sopra e sotto, lasciando
    spazi bianchi. Tutti i caratteri della parola attraversano la fascia
    centrale (il loro riquadro va dall'ascendente al discendente del
    carattere), quindi vengono rimossi comunque; quelli delle righe
    vicine non la toccano. Il riquadro nero si disegna a parte, a piena
    altezza (vedi apply_redaction_plan).
    """
    h = min(0.3, rect.width * 0.05)
    centro = (rect.y0 + rect.y1) / 2
    mezza = max(0.5, rect.height * 0.15)
    return fitz.Rect(rect.x0 + h, centro - mezza, rect.x1 - h, centro + mezza)


# Token "nome proprio": iniziale maiuscola + almeno un altro carattere
# (usato dal recognizer R-03 e dai contesti magistrato R-10)
_NAME_TOKEN = r"[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-Þà-öø-ÿ'’\-]+"
_NAME_SEQ = rf"{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,3}}"


# ============================================================
# ESCLUSIONE MAGISTRATI (R-10, opzionale)
# ============================================================
# Nella prassi di anonimizzazione dei provvedimenti (art. 52 d.lgs.
# 196/2003) si oscurano le PARTI, non i giudici. Con l'opzione attiva,
# i nomi che compaiono nei contesti tipici del collegio giudicante
# vengono riconosciuti e NON redatti, in tutto il documento.
# Default: disattivata (si anonimizza tutto — comportamento prudente).

_MAGISTRATE_CONTEXT_RES = [
    # epigrafe del collegio: "dott. Marco Zanardi - Consigliere rel."
    # "dott. ssa Clotilde Farnesi      Presidente"
    re.compile(
        rf"\bdott\.?\s*(?:(?i:ssa)\.?\s*)?({_NAME_SEQ})\s*[-–—]?\s*"
        rf"(?i:presidente|consigliere|giudice|relatore|estensore|rel\b|est\b)"
    ),
    # "udita la relazione ... dal Consigliere relatore dott. Marco Zanardi"
    re.compile(
        rf"(?i:presidente|consigliere|giudice|relatore|estensore)"
        rf"[^A-ZÀ-Ö]{{0,40}}?\bdott\.?\s*(?:(?i:ssa)\.?\s*)?({_NAME_SEQ})"
    ),
    # firma digitale a margine: "Firmato Da: OTTAVIO LUCIANO ANTONIO BELTRAMI"
    re.compile(
        r"(?i:firmato\s+da)\s*:?\s*((?:[A-ZÀ-Ö']{2,}\s+){0,4}[A-ZÀ-Ö']{2,})"
    ),
    # sottoscrizioni finali: "Il Presidente" / "Il Consigliere estensore" + nome
    re.compile(
        rf"\bIl\s+(?i:presidente|consigliere(?:\s+estensore)?|giudice)\s*:?\s*"
        rf"(?:dott\.?\s*(?:(?i:ssa)\.?\s*)?)?({_NAME_SEQ})"
    ),
]


def collect_magistrate_tokens(full_text):
    """
    R-10: raccoglie i token dei nomi che compaiono nei contesti tipici
    del collegio giudicante. Ritorna un set di token normalizzati.
    """
    tokens = set()
    for regex in _MAGISTRATE_CONTEXT_RES:
        for match in regex.finditer(full_text):
            for token in match.group(1).split():
                clean = _clean_token(token)
                if (len(clean) >= MIN_TOKEN_LEN
                        and clean not in FALSE_POSITIVE_STOPWORDS
                        and clean.isalpha()):
                    tokens.add(clean)
    return tokens


def is_magistrate(entity_text, magistrate_tokens):
    """
    True se TUTTI i token sostanziali dell'entità appartengono a nomi
    di magistrati raccolti dai contesti del collegio. (Se anche un solo
    token non è riconducibile a un magistrato, si redige: in dubbio,
    prevale la protezione del dato.)
    """
    if not magistrate_tokens:
        return False
    substantive = [
        _clean_token(t) for t in entity_text.split()
        if _is_substantive_token(t)
    ]
    if not substantive:
        return False
    return all(t in magistrate_tokens for t in substantive)


# ============================================================
# PSEUDONIMIZZAZIONE CON CODICI (R-05)
# ============================================================
# In alternativa al rettangolo nero, ogni stringa redatta può essere
# sostituita da un codice univoco ("[PER-01]"): il testo originale
# viene comunque RIMOSSO FISICAMENTE dal PDF (stessa garanzia
# dell'oscuramento), ma il documento resta leggibile e coerente.
# A parte viene prodotta la tabella di accoppiamento codice↔testo,
# che è la chiave di re-identificazione e va custodita separatamente.

ENTITY_CODE_PREFIXES = {
    "PERSON": "PER",
    "PERSON (propagato)": "PER",
    "LOCATION": "LOC",
    "DATE_TIME": "DATA",
    "NRP": "NRP",
    "ORGANIZATION": "ORG",
    "ORGANIZATION (propagato)": "ORG",
    "EMAIL_ADDRESS": "EMAIL",
    "PHONE_NUMBER": "TEL",
    "IT_FISCAL_CODE": "CF",
    "IT_VAT_CODE": "PIVA",
    "IT_IDENTITY_CARD": "CI",
    "IT_DRIVER_LICENSE": "PAT",
    "IT_PASSPORT": "PASS",
    "IT_LICENSE_PLATE": "TARGA",
    "IT_BIRTH_DATE": "NASCITA",
    "IT_ADDRESS": "IND",
    "IT_POLICY_NUMBER": "POLIZZA",
    "IBAN_CODE": "IBAN",
    "CREDIT_CARD": "CARTA",
    "URL": "URL",
    "IP_ADDRESS": "IP",
    "CRYPTO": "CRYPTO",
    "TERMINE PERSONALIZZATO": "TERM",
}


class CodeAssigner:
    """
    Assegna codici univoci e stabili alle stringhe redatte.

    - Stessa stringa (normalizzata: minuscole, punteggiatura ai bordi
      ignorata) → stesso codice in tutto il documento.
    - Prefisso per tipo di dato: PER-01, CF-01, IBAN-01, TERM-01...
    - Un token di nome propagato ("Moroni") riusa il codice della
      persona già codificata ("Moroni Antonio") se l'attribuzione è
      univoca; altrimenti riceve un codice proprio.
    """

    def __init__(self):
        self._key_to_code = {}
        self._counters = {}
        self._entries_by_code = {}
        self._person_token_codes = {}  # token -> set di codici che lo contengono
        # R-16: con un assigner condiviso tra più documenti, teniamo traccia
        # di dove ogni codice compare (colonna "Documenti" del CSV).
        self.current_document = None
        self._docs_by_code = {}

    @staticmethod
    def _normalize(text):
        tokens = (_clean_token(t) for t in text.split())
        return " ".join(t for t in tokens if t)

    def assign(self, entity_type, text):
        """Ritorna il codice per questa occorrenza (creandolo se nuovo)."""
        prefix = ENTITY_CODE_PREFIXES.get(entity_type, "DATO")
        norm = self._normalize(text) or text.strip().lower()
        if prefix == "PER":
            # R-09: nei provvedimenti la stessa persona compare sia come
            # "Cognome Nome" (epigrafe) sia come "Nome Cognome" (corpo).
            # La chiave è insensibile all'ordine dei token, così
            # "Galvani Francesco" e "Francesco Galvani" ricevono lo
            # STESSO codice. (Due persone distinte con le stesse
            # identiche parole in ordine diverso sono un caso di scuola
            # che accettiamo di non distinguere.)
            norm = " ".join(sorted(norm.split()))
        key = (prefix, norm)
        code = self._key_to_code.get(key)

        if code is None and prefix == "PER" and " " not in norm:
            # Token singolo (propagazione): riusa il codice della persona
            # SOLO se il token appartiene a una sola persona codificata.
            candidates = self._person_token_codes.get(norm)
            if candidates and len(candidates) == 1:
                code = next(iter(candidates))
                self._key_to_code[key] = code

        if code is None:
            self._counters[prefix] = self._counters.get(prefix, 0) + 1
            code = f"{prefix}-{self._counters[prefix]:02d}"
            self._key_to_code[key] = code
            self._entries_by_code[code] = {
                "Codice": code,
                "Tipo": entity_type.replace(" (propagato)", ""),
                "Testo originale": text.strip(),
                "Occorrenze": 0,
            }

        if prefix == "PER":
            for token in norm.split():
                self._person_token_codes.setdefault(token, set()).add(code)

        self._entries_by_code[code]["Occorrenze"] += 1
        if self.current_document:
            self._docs_by_code.setdefault(code, []).append(self.current_document)
        return code

    @property
    def mapping(self):
        """Tabella di accoppiamento: lista di dict ordinata per codice."""
        entries = []
        for code, entry in self._entries_by_code.items():
            row = dict(entry)
            docs = self._docs_by_code.get(code)
            if docs:
                # ordine di apparizione, senza duplicati
                row["Documenti"] = " · ".join(dict.fromkeys(docs))
            entries.append(row)
        return sorted(
            entries,
            key=lambda e: (e["Codice"].split("-")[0], e["Codice"]),
        )


def group_hits_by_line(entries, word_hits):
    """Raggruppa i (indice, rect) di un'entità per riga di testo."""
    groups = []
    current = []
    last_line = None
    for idx, rect in word_hits:
        line = entries[idx].get("line")
        if current and line != last_line:
            groups.append(current)
            current = []
        current.append((idx, rect))
        last_line = line
    if current:
        groups.append(current)
    return groups


def _fit_fontsize(text, rect):
    """Dimensione font massima che fa stare `text` dentro `rect`."""
    try:
        unit = fitz.get_text_length(text, fontname="helv", fontsize=1)
    except Exception:
        unit = 0.5 * max(1, len(text))
    if unit <= 0:
        return 6
    size = min(rect.height * 0.8, (rect.width * 0.95) / unit)
    return max(4, size)


def add_redaction_for_hits(page, entries, word_hits, mode, code=None, piano=None):
    """
    Prepara la redazione delle parole di un'occorrenza.

    - mode "blackout": rettangolo nero per parola (comportamento storico).
    - mode "codes": il testo viene rimosso e sostituito dal codice
      "[XXX-nn]" sul primo segmento di riga; gli eventuali segmenti
      successivi (entità che va a capo) restano vuoti.

    Con `piano` (lista) le coperture vengono solo annotate lì: le applica
    apply_redaction_plan in due passate, rimozione del testo con una
    fascia stretta e poi riquadri a piena altezza (C1). Senza `piano`
    la redazione viene aggiunta subito alla pagina, come un tempo.
    """
    def orizzontale(idx):
        return 0 <= idx < len(entries) and entries[idx].get("horizontal", True)

    coperture = []
    if mode != "codes":
        for idx, rect in word_hits:
            coperture.append({"rect": rect, "fill": (0, 0, 0),
                              "fascia": orizzontale(idx)})
    else:
        label = f"[{code}]"
        for gi, group in enumerate(group_hits_by_line(entries, word_hits)):
            union = fitz.Rect()
            for _idx, rect in group:
                union |= rect
            coperture.append({
                "rect": union, "fill": (1, 1, 1),
                "text": label if gi == 0 else "", "label": label,
                "fascia": all(orizzontale(idx) for idx, _r in group),
            })
    if piano is not None:
        piano.extend(coperture)
        return
    for c in coperture:
        _add_cover_annot(page, c)


def _add_cover_annot(page, copertura):
    """Annotazione di redazione a piena altezza: riquadro nero o codice."""
    rect = (copertura["rect"] if copertura.get("tutto")
            else shrink_redact_rect(copertura["rect"]))
    if "text" not in copertura:
        page.add_redact_annot(rect, fill=copertura["fill"])
        return
    page.add_redact_annot(
        rect,
        text=copertura["text"],
        fontname="helv",
        fontsize=_fit_fontsize(copertura["label"], rect),
        align=fitz.TEXT_ALIGN_CENTER,
        fill=copertura["fill"],
        text_color=(0, 0, 0),
        cross_out=False,
    )


# Il parametro `text` di apply_redactions esiste da PyMuPDF 1.24.2, le
# costanti con il nome solo da versioni successive: i valori sono 0 e 1.
_REDACT_TEXT_REMOVE = getattr(fitz, "PDF_REDACT_TEXT_REMOVE", 0)
_REDACT_TEXT_NONE = getattr(fitz, "PDF_REDACT_TEXT_NONE", 1)


def apply_redaction_plan(page, piano):
    """
    C1: applica le redazioni raccolte in `piano` in due passate.

    1. Rimozione del testo con la fascia centrale di ogni copertura:
       spariscono i caratteri della parola, non quelli delle righe
       vicine. Immagini e grafica non vengono toccate.
    2. Riquadri a piena altezza: disegnano il nero (o il codice) e
       cancellano i pixel delle immagini sottostanti, senza rimuovere
       altro testo. Nelle scansioni con strato di testo è questa
       passata a togliere le lettere dall'immagine: con la sola fascia
       ne resterebbero la parte alta e la parte bassa.

    Le coperture con "tutto": True (aree di firma) rimuovono anche il
    testo su tutta l'area, come prima.

    La fascia vale solo per il testo orizzontale ("fascia": True). Per il
    testo ruotato — timbri verticali a margine, filigrane diagonali —
    attraverserebbe solo le lettere di mezzo: lì si rimuove con l'intero
    rettangolo, come nelle versioni precedenti.

    Rete di sicurezza: dopo la prima passata, se sotto una copertura
    resta ancora del testo (un carattere il cui centro cade nel riquadro),
    quella copertura viene ripassata con l'intero rettangolo. Sotto un
    riquadro nero non deve restare testo estraibile, qualunque sia il
    motivo per cui la fascia non è bastata. Se ne resta anche dopo il
    secondo passaggio la funzione solleva TestoResiduo: chi chiama
    oscura l'intera pagina (come per le pagine non analizzate, A3).
    """
    if not piano:
        return

    def _rimuovi_testo(rettangoli):
        for r in rettangoli:
            page.add_redact_annot(r, fill=False, cross_out=False)
        page.apply_redactions(
            images=fitz.PDF_REDACT_IMAGE_NONE,
            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            text=_REDACT_TEXT_REMOVE,
        )

    def _zona(c):
        return c["rect"] if c.get("tutto") else shrink_redact_rect(c["rect"])

    _rimuovi_testo([
        text_removal_rect(c["rect"]) if (c.get("fascia", True) and not c.get("tutto"))
        else _zona(c)
        for c in piano
    ])

    def _con_testo(zone):
        """Le zone in cui cade ancora il centro di un carattere.
        Si guardano i singoli caratteri, non le parole: dopo una
        rimozione le parole ai lati del vuoto possono essere riunite in
        un'unica "parola" il cui centro cade proprio nel riquadro."""
        try:
            centri = []
            for blocco in page.get_text("rawdict").get("blocks", []):
                for riga in blocco.get("lines", []):
                    for tratto in riga.get("spans", []):
                        for car in tratto.get("chars", []):
                            if car.get("c", "").strip():
                                x0, y0, x1, y1 = car["bbox"]
                                centri.append(fitz.Point((x0 + x1) / 2, (y0 + y1) / 2))
        except Exception:
            return list(zone)                       # nel dubbio, tutte
        return [z for z in zone if any(z.contains(p) for p in centri)]

    ancora = _con_testo([_zona(c) for c in piano])
    if ancora:
        _rimuovi_testo(ancora)
        if _con_testo(ancora):
            raise TestoResiduo("testo estraibile rimasto sotto un riquadro")
    for c in piano:
        _add_cover_annot(page, c)
    page.apply_redactions(
        images=fitz.PDF_REDACT_IMAGE_PIXELS,
        text=_REDACT_TEXT_NONE,
    )


def _token_forms(token):
    """
    Forme con cui una parola del documento può corrispondere a un termine
    o a un nome noto: la parola intera, la parte dopo un'elisione
    ("dell'Amico" → "amico") e le parti di un doppio cognome
    ("Rossignoli-Bianchetti" → "rossignoli", "bianchetti").
    Sempre parole intere, mai frammenti.
    """
    base = _norm_token(token)
    if not base:
        return set()
    forme = {base}
    m = _ELISIONE_RE.match(base)
    if m:
        forme.add(m.group(1))
    if "-" in base:
        forme.update(parte for parte in base.split("-") if parte)
    return forme


def find_custom_term_matches(term, entries):
    """
    Cerca un termine personalizzato come sequenza di PAROLE INTERE
    (case-insensitive, ignorando la punteggiatura ai bordi).
    Ritorna una lista di gruppi di indici parola corrispondenti.
    Niente match di sottostringhe dentro altre parole.

    B4: l'utente si affida ai termini specifici "per certezza", quindi
    le varianti tipografiche non devono farli fallire in silenzio:
    - apostrofo dritto e tipografico sono la stessa cosa ("D'Amico"
      trova "D’AMICO");
    - trova la forma elisa ("Amico" trova "dell'Amico") e la parte di un
      doppio cognome ("Rossignoli" trova "Rossignoli-Bianchetti");
    - la punteggiatura isolata nel testo ("Via Roma, 12 - Milano") non
      interrompe la sequenza.
    """
    term_tokens = [t for t in (_norm_token(t) for t in term.split()) if t]
    if not term_tokens:
        return []
    doc = [(i, _token_forms(e["text"])) for i, e in enumerate(entries)]
    doc = [(i, forme) for i, forme in doc if forme]
    n = len(term_tokens)
    matches = []
    for k in range(len(doc) - n + 1):
        if all(term_tokens[j] in doc[k + j][1] for j in range(n)):
            matches.append([doc[k + j][0] for j in range(n)])
    return matches


# ============================================================
# RECOGNIZER NOMI IN CONTESTO LEGALE (R-03)
# ============================================================
# spaCy manca nomi con cognomi rari (es. "Tavernelli Marco").
# Nei documenti legali italiani però ci sono contesti deterministici:
#   1. "Cognome Nome (C.F. XXXXXXXXXXXXXXXX)" — un nome seguito dal
#      codice fiscale tra parentesi è quasi certamente una persona
#   2. "avv./dott./sig. Nome Cognome" — titolo professionale
# Questo recognizer li cattura con regex + trimming degli eventuali
# ruoli finali ("Presidente", "Consigliere", ...).

# (_NAME_TOKEN e _NAME_SEQ sono definiti più in alto, prima di R-10)


class ItLegalNameRecognizer(EntityRecognizer):
    """Nomi di persona in contesti tipici dei documenti legali italiani."""

    # "Tavernelli Marco (C.F. TVRMRC90L07H501X)"
    REGEX_NAME_CF = re.compile(
        rf"({_NAME_SEQ})\s*\(\s*(?i:c\.?\s?f\.?|cod\.?\s*fisc\.?|codice\s+fiscale)"
    )
    # "avv. Calogera Fontanesi", "dott. ssa Clotilde Farnesi"
    REGEX_TITLE_NAME = re.compile(
        rf"\b(?i:avv|dott|prof|sig|ing|geom|rag|not)\."
        rf"\s*(?i:(?:ssa|ra|ri|re|ti)\.?\s+)?({_NAME_SEQ})"
    )

    # R-29: "Il teste Mario ROSSI", "deposizione del teste Luca Bianchi"
    REGEX_WITNESS_NAME = re.compile(
        rf"\b(?i:teste|testimone|testi|testimoni)\s+({_NAME_SEQ})"
    )

    SCORE_NAME_CF = 0.9
    SCORE_TITLE_NAME = 0.85
    SCORE_WITNESS = 0.85

    def __init__(self):
        super().__init__(
            supported_entities=["PERSON"],
            supported_language="it",
            name="ItLegalNameRecognizer",
        )

    def load(self):
        pass

    def _trim_trailing_stopwords(self, text, start, end):
        """
        Rimuove dal fondo i token di ruolo/boilerplate catturati per
        errore ("Clotilde Farnesi Presidente" → "Clotilde Farnesi").
        Ritorna (start, end) aggiustati oppure None se non resta nulla.
        """
        span = text[start:end]
        tokens = list(re.finditer(r"\S+", span))
        while tokens and _clean_token(tokens[-1].group()) in FALSE_POSITIVE_STOPWORDS:
            # B1: "sig. Mario Piazza", "avv. Giuseppe Giudice"
            dopo = text[start + tokens[-1].end():start + tokens[-1].end() + 24]
            if _keeps_name_whole(tokens, len(tokens) - 1, dopo):
                break
            tokens.pop()
        if not tokens:
            return None
        return start + tokens[0].start(), start + tokens[-1].end()

    def analyze(self, text, entities, nlp_artifacts=None):
        results = []
        if entities and "PERSON" not in entities:
            return results
        for regex, score in (
            (self.REGEX_NAME_CF, self.SCORE_NAME_CF),
            (self.REGEX_TITLE_NAME, self.SCORE_TITLE_NAME),
            (self.REGEX_WITNESS_NAME, self.SCORE_WITNESS),
        ):
            for match in regex.finditer(text):
                trimmed = self._trim_trailing_stopwords(
                    text, match.start(1), match.end(1)
                )
                if trimmed is None:
                    continue
                start, end = trimmed
                if is_false_positive("PERSON", text[start:end]):
                    continue
                results.append(
                    RecognizerResult(
                        entity_type="PERSON",
                        start=start,
                        end=end,
                        score=score,
                    )
                )
        return results


# ============================================================
# DESTINATARI IN MAIUSCOLO (R-22)
# ============================================================
# Lettere bancarie, raccomandate e avvisi di ricevimento indicano le
# parti SOLO nel blocco indirizzo, in maiuscolo:
#     SIG.RA ROSSI ANNA
#     CONTRADA DEI MILLE 12/D
#     38060 BORGOVERDE (TN)
# Il NER statistico non riconosce i nomi in maiuscolo, e senza
# un'occorrenza "normale" altrove nel documento neppure la propagazione
# (R-04) può aiutare: il destinatario restava in chiaro.
#
# Qui si riconosce la struttura dell'indirizzo, non il nome: una
# sequenza di 1-4 parole maiuscole è un destinatario se
#   A) è seguita a breve da una parola d'indirizzo (VIA, CONTRADA,
#      PIAZZA, CORSO...) — servono almeno due parole, cognome e nome;
#   B) è preceduta da un appellativo o da un'etichetta di destinatario
#      (SIG.RA, SPETT.LE, PREG.MO, DESTINATARIO, "intestato a"...).
# Una volta riconosciuto, il nome si propaga al resto del documento
# anche quando ricompare scritto normalmente ("intestato a Rossi").

_ADDR_KEYWORDS = {
    "via", "viale", "vle", "contrada", "cda", "piazza", "pza", "pzza",
    "piazzale", "corso", "cso", "traversa", "vicolo", "largo", "localita",
    "località", "loc", "frazione", "fraz", "strada", "borgo", "salita",
    "lungomare", "rione", "casella",
}
# Appellativi ed etichette che introducono un destinatario
_RECIPIENT_MARKER_RE = re.compile(
    r"^(?:sig(?:\.?(?:ra|na|ri|g|gri|ne))?|signor[ae]?|spett(?:\.?le|abile)?|"
    r"gent(?:\.?(?:mo|ma|mi|me|ile))?|preg(?:\.?(?:mo|ma|mi|me))?|"
    r"egr(?:\.?(?:egio|egia|\.))?|ill(?:\.?(?:mo|ma))?|destinatari[oa]|"
    r"intestat[oaie]|c\.?a)$",
    re.IGNORECASE,
)
# Particelle dei cognomi composti: ammesse, ma non da sole né in coda
_SURNAME_PARTICLES = {"de", "di", "del", "della", "dello", "dei", "degli",
                      "da", "dal", "la", "lo", "li", "le", "d", "van", "von"}
# Parole maiuscole frequenti negli stessi blocchi che non sono nomi
_NOT_A_NAME = {
    "raccomandata", "ar", "rr", "oggetto", "avviso", "ricevimento",
    "destinatario", "mittente", "prodotto", "spedita", "spedizione",
    "accettazione", "online", "line", "numero", "data", "firma", "euro",
    "posta", "poste", "italiane", "pacco", "assicurata", "cap", "tel",
    "fax", "email", "pec", "presso", "attenzione", "cortese", "ufficio",
    "studio", "legale", "avvocato", "notaio", "tribunale", "corte",
    "giudice", "procura", "comune", "provincia", "regione", "agenzia",
    "credito", "cooperativo", "cooperativa", "bancario", "fondo",
    "garanzia", "sede", "filiale", "agenzia", "direzione", "servizio",
    "mutuo", "rapporto", "conto", "pratica", "ndg", "bip", "pos",
    "copia", "allegato", "allegati", "spett", "sig", "sigra",
    "ordinario", "civile", "penale", "sezione", "appello", "cassazione",
    "camera", "consiglio", "ministero", "prefettura", "questura",
    "universita", "università", "ospedale", "azienda", "asl", "inps",
}


def _token_lettere(tok):
    return "".join(c for c in tok.strip(_TOKEN_PUNCT) if c.isalpha())


def _is_upper_name_token(tok):
    """Parola tutta maiuscola, fatta di lettere (apostrofi ammessi)."""
    core = tok.strip(_TOKEN_PUNCT)
    lettere = _token_lettere(core)
    if len(lettere) < 2 or not core.replace("'", "").replace("’", "").isalpha():
        return False
    return lettere.isupper()


class ItRecipientNameRecognizer(EntityRecognizer):
    """Nomi dei destinatari scritti in maiuscolo nei blocchi indirizzo."""

    SCORE = 0.85
    FINESTRA_INDIRIZZO = 10     # parole entro cui cercare VIA/CONTRADA/...
    FINESTRA_APPELLATIVO = 2    # parole tra l'appellativo e il nome

    def __init__(self):
        super().__init__(
            supported_entities=["PERSON"],
            supported_language="it",
            name="ItRecipientNameRecognizer",
        )

    def load(self):
        pass

    @staticmethod
    def _escluso(clean):
        return (clean in _NOT_A_NAME or clean in _ADDR_KEYWORDS
                or clean in _ORG_MARKERS or clean in FALSE_POSITIVE_STOPWORDS)

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "PERSON" not in entities:
            return []
        toks = list(re.finditer(r"\S+", text))
        clean = [_clean_token(t.group()) for t in toks]
        results = []
        i = 0
        while i < len(toks):
            if not _is_upper_name_token(toks[i].group()) or self._escluso(clean[i]) \
                    and clean[i] not in _SURNAME_PARTICLES:
                i += 1
                continue
            # sequenza di parole maiuscole, al massimo 4, interrotta dalla
            # punteggiatura forte o da parole che non possono essere nomi
            j = i
            while (j < len(toks) and j - i < 4
                   and _is_upper_name_token(toks[j].group())
                   and (not self._escluso(clean[j]) or clean[j] in _SURNAME_PARTICLES)):
                j += 1
                if toks[j - 1].group().rstrip()[-1:] in ",;:":
                    break
            seq = list(range(i, j))
            while seq and clean[seq[-1]] in _SURNAME_PARTICLES:
                seq.pop()
            while seq and clean[seq[0]] in _SURNAME_PARTICLES and len(seq) == 1:
                seq.pop()
            sostanziali = [k for k in seq if len(_token_lettere(toks[k].group())) >= 3
                           and clean[k] not in _SURNAME_PARTICLES]
            if not sostanziali:
                i = j if j > i else i + 1
                continue

            # La sequenza continua il nome di un ente ("TRIBUNALE ORDINARIO
            # DI MILANO") o è la città dopo il CAP ("38062 SAN FLORIANO"):
            # non è un destinatario.
            precedente = toks[i - 1].group().strip(_TOKEN_PUNCT) if i > 0 else ""
            if (re.fullmatch(r"\d{5}", precedente)
                    or (i > 0 and _is_upper_name_token(precedente)
                        and (clean[i - 1] in _NOT_A_NAME or clean[i - 1] in _ORG_MARKERS
                             or _token_lettere(precedente).lower() in _ADDR_KEYWORDS))):
                i = j if j > i else i + 1
                continue

            prima = [clean[k] for k in range(max(0, i - self.FINESTRA_APPELLATIVO - 1), i)]
            dopo = [_token_lettere(toks[k].group()).lower()
                    for k in range(seq[-1] + 1,
                                   min(len(toks), seq[-1] + 1 + self.FINESTRA_INDIRIZZO))]
            appellativo = any(_RECIPIENT_MARKER_RE.match(c.replace(" ", "")) for c in prima)
            # "c/o" introduce chi ospita la posta, di solito un ufficio
            presso = i > 0 and re.fullmatch(r"c/[o0]", clean[i - 1] or "") is not None
            # L'indirizzo appartiene alla sequenza di nome più vicina:
            # "SAN FLORIANO, li 03/05/2011 ROSSI ANNA CONTRADA..." —
            # la contrada è di Rossi, non di San Floriano.
            indirizzo = False
            if len(sostanziali) >= 2 and not presso:
                for k, d in enumerate(dopo):
                    if d in _ADDR_KEYWORDS:
                        indirizzo = True
                        break
                    pos = seq[-1] + 1 + k
                    def nome_pieno(q):
                        return (q < len(toks) and _is_upper_name_token(toks[q].group())
                                and len(_token_lettere(toks[q].group())) >= 3
                                and not self._escluso(clean[q]))
                    if (k > 0 and nome_pieno(pos) and nome_pieno(pos + 1)
                            and not _is_upper_name_token(toks[pos - 1].group())):
                        break   # inizia un'altra sequenza di nome prima dell'indirizzo

            if appellativo or indirizzo:
                start, end = toks[seq[0]].start(), toks[seq[-1]].end()
                # niente punteggiatura appiccicata ai bordi
                while end > start and text[end - 1] in _TOKEN_PUNCT:
                    end -= 1
                if not is_false_positive("PERSON", text[start:end]):
                    results.append(RecognizerResult(
                        entity_type="PERSON", start=start, end=end, score=self.SCORE))
            i = j if j > i else i + 1
        return results


# ============================================================
# VERIFICA AGGIORNAMENTI (R-06)
# ============================================================
# SOLO su click esplicito dell'utente: l'app non fa MAI chiamate di
# rete spontanee (il claim "100% locale" riguarda i documenti, ma
# vogliamo che anche il resto sia prevedibile). Il controllo contatta
# esclusivamente api.github.com e non invia alcun dato: confronta la
# versione locale con l'ultima release e mostra il link al download.
# Nessun codice viene scaricato o eseguito dall'app: su Windows il link
# punta direttamente all'installer, che scarica il browser e avvia
# l'utente; su Mac si aggiorna con l'icona "Aggiorna" sul Desktop.

GITHUB_RELEASES_API = "https://api.github.com/repos/jacktotem/anonimizzatore-pdf/releases/latest"
GITHUB_RELEASES_URL = "https://github.com/jacktotem/anonimizzatore-pdf/releases/latest"
# Solo allegati di questo repository: un indirizzo diverso nella risposta
# non diventa un link da cliccare.
GITHUB_DOWNLOAD_PREFIX = "https://github.com/jacktotem/anonimizzatore-pdf/releases/download/"
NOME_APP_AGGIORNA_MAC = "Aggiorna Anonimizzatore PDF"


def installer_windows(assets):
    """(nome, url) dell'installer Windows tra gli allegati di una release,
    oppure None se manca o non viene da questo repository."""
    for a in assets or []:
        if not isinstance(a, dict):
            continue
        nome = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if (nome.startswith("AnonimizzatorePDF-Setup") and nome.endswith(".exe")
                and url.startswith(GITHUB_DOWNLOAD_PREFIX) and url.endswith("/" + nome)):
            return nome, url
    return None


def istruzioni_aggiornamento(piattaforma=None):
    """Come si installa la nuova versione sul sistema su cui gira l'app."""
    piattaforma = piattaforma or sys.platform
    if piattaforma.startswith("win"):
        return (
            "**Come aggiornare:** chiudi l'app, poi apri il file scaricato. "
            "Windows può chiedere conferma perché l'installer non è firmato. "
            "L'aggiornamento dura circa un minuto e non riscarica Python né il "
            "modello. Se l'app gira su un server condiviso, aggiorna chi lo gestisce."
        )
    if piattaforma == "darwin":
        return (
            f"**Come aggiornare:** fai doppio clic su **{NOME_APP_AGGIORNA_MAC}** "
            "sul Desktop, aspetta il messaggio «Fatto», poi chiudi e riapri l'app. "
            "Se l'icona non c'è, apri il Terminale nella cartella `mac` e lancia "
            "`./aggiorna.sh`."
        )
    return "**Come aggiornare:** segui le istruzioni nella pagina della release."


def parse_version(tag):
    """'v1.4.0' / '1.4.0' → (1, 4, 0). Tupla vuota se non parsabile."""
    numbers = re.findall(r"\d+", tag or "")
    return tuple(int(n) for n in numbers[:3])


def check_for_updates(timeout=6):
    """
    Interroga GitHub per l'ultima release. Ritorna un dict:
      {"status": "latest"}                      → già aggiornato
      {"status": "update", "tag", "url", "notes", "installer"} → nuova versione
                 (installer: (nome, url) dell'exe Windows, o None)
      {"status": "error", "detail"}             → offline / errore
    """
    import json
    from urllib.request import Request, urlopen

    try:
        req = Request(GITHUB_RELEASES_API, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"anonimizzatore-pdf/{__version__}",
        })
        with urlopen(req, timeout=timeout) as resp:
            data = json.load(resp)
        latest_tag = data.get("tag_name", "")
        latest = parse_version(latest_tag)
        current = parse_version(__version__)
        if not latest:
            return {"status": "error", "detail": "risposta inattesa"}
        if latest > current:
            return {
                "status": "update",
                "tag": latest_tag,
                "url": data.get("html_url") or GITHUB_RELEASES_URL,
                "notes": (data.get("body") or "").strip()[:800],
                "installer": installer_windows(data.get("assets")),
            }
        return {"status": "latest", "tag": latest_tag}
    except Exception as e:
        logger.warning("Verifica aggiornamenti fallita: %s", e)
        return {"status": "error", "detail": type(e).__name__}


# ============================================================
# TARGHE DI VEICOLI ITALIANE (R-11)
# ============================================================
# Formato auto dal 1994: due lettere + tre cifre + due lettere
# ("DR 456 EN", "DR456EN", "DR-456-EN"). L'alfabeto delle targhe
# esclude I, O, Q, U — il vincolo rende il pattern molto specifico e
# riduce i falsi positivi. Il contesto ("targa", "autovettura", ...)
# alza ulteriormente la confidenza quando presente.
# NON copriamo il vecchio formato provinciale pre-1994 ("MI 123456"):
# collide con numeri di registro e protocolli.

_PLATE_ALPHABET = "ABCDEFGHJKLMNPRSTVWXYZ"


# R-12: le targhe non italiane e quelle di moto/ciclomotori/rimorchi
# seguono formati troppo eterogenei per una regex per-formato. La
# strategia è duplice:
#   1. formato auto italiano (AA 000 AA) → riconosciuto ANCHE senza
#      contesto, perché il pattern è di per sé molto specifico;
#   2. QUALSIASI codice alfanumerico introdotto da "targa/targato/
#      targata/targhe/..." (o da un veicolo + "immatricolato") →
#      riconosciuto grazie al CONTESTO, qualunque sia il formato.
# Il contesto è obbligatorio per i formati ambigui: una targa moto
# ("AB 12345") è tipograficamente identica a un numero di registro
# scritto senza punti ("RG 17354"), e senza la parola-spia non c'è modo
# di distinguerli.

# Parole che introducono una targa
_PLATE_TRIGGER_RE = re.compile(
    r"(?:\b(?:targa|targhe|targat[oaie]|"
    r"immatricolat[oaie]|"
    r"(?:auto)?veicol[oi]|autovettur[ae]|autocarr[oi]|"
    r"motociclo|motoveicolo|ciclomotor[ei]|rimorchi[oi])\b"
    # R-28: l'abbreviazione "tg." delle sentenze ("mezzo agricolo, tg. XYZW123")
    r"|\btg\.?(?=\s))"
    r"[\s:,]*"
    r"(?:(?:n|nr|num|numero|sigla|con)\.?\s*)?",
    re.IGNORECASE,
)

# Un "pezzo" di targa: lettere maiuscole/cifre/trattini (le targhe nei
# documenti sono scritte in maiuscolo; richiederlo taglia i falsi
# positivi su parole comuni)
_PLATE_CHUNK_RE = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")

_PLATE_MIN_LEN = 4      # es. "M123"
_PLATE_MAX_LEN = 10     # oltre non è una targa
_PLATE_LOOKAHEAD = 42   # caratteri esaminati dopo la parola-spia


def _plate_span_after(text, pos):
    """
    Cerca una targa a partire da `pos` (subito dopo la parola-spia).
    Ritorna (start, end) oppure None.

    Accetta la targa spezzata in più gruppi ("DR 456 EN", "M-AB 1234",
    "AB 12345"), poi accorcia da destra finché la stringa risultante è
    plausibile: 4-10 caratteri alfanumerici con almeno una lettera E
    almeno una cifra (esclude sigle tutte-lettere come "PRA" e numeri
    puri come i protocolli).
    """
    window = text[pos:pos + _PLATE_LOOKAHEAD]
    # R-14: salta una congiunzione/lettera vagante subito dopo la
    # parola-spia ("le auto targate X e ZZ185WW" → non catturare "e")
    lead = re.match(r"\s*[A-Za-z]\s+", window)
    if lead:
        pos += lead.end()
        window = text[pos:pos + _PLATE_LOOKAHEAD]
    tokens = []
    for m in re.finditer(r"\S+", window):
        chunk = m.group().strip(".,;:()[]«»\"'")
        if not chunk or not _PLATE_CHUNK_RE.fullmatch(chunk):
            break  # la sequenza di gruppi "da targa" è finita
        tokens.append((pos + m.start(), pos + m.start() + len(chunk), chunk))
        if sum(len(t[2].replace("-", "")) for t in tokens) > _PLATE_MAX_LEN:
            break
        if len(tokens) >= 4:
            break

    while tokens:
        joined = "".join(t[2] for t in tokens).replace("-", "")
        if (_PLATE_MIN_LEN <= len(joined) <= _PLATE_MAX_LEN
                and any(c.isdigit() for c in joined)
                and any(c.isalpha() for c in joined)):
            return tokens[0][0], tokens[-1][1]
        tokens.pop()
    return None


class ItLicensePlateRecognizer(EntityRecognizer):
    """Targhe di veicoli: formato auto italiano + qualsiasi formato in contesto."""

    # Formato auto italiano post-1994: AA 000 AA (alfabeto senza I/O/Q/U)
    REGEX_CAR = re.compile(
        rf"\b[{_PLATE_ALPHABET}]{{2}}[\s\-]?\d{{3}}[\s\-]?[{_PLATE_ALPHABET}]{{2}}\b"
    )

    SCORE_CAR = 0.6          # pattern autosufficiente
    SCORE_CONTEXT = 0.85     # introdotta da "targa/targato/..."

    def __init__(self):
        super().__init__(
            supported_entities=["IT_LICENSE_PLATE"],
            supported_language="it",
            name="ItLicensePlateRecognizer",
        )

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IT_LICENSE_PLATE" not in entities:
            return []

        results = []
        taken = []  # span già coperti, per non duplicare

        def _add(start, end, score):
            if any(s < end and e > start for s, e in taken):
                return
            taken.append((start, end))
            results.append(RecognizerResult(
                entity_type="IT_LICENSE_PLATE",
                start=start, end=end, score=score,
            ))

        # 1. Targhe introdotte da una parola-spia: qualsiasi formato
        #    (moto, ciclomotori, rimorchi, targhe estere).
        for match in _PLATE_TRIGGER_RE.finditer(text):
            span = _plate_span_after(text, match.end())
            if span:
                _add(span[0], span[1], self.SCORE_CONTEXT)

        # 2. Formato auto italiano, riconoscibile anche da solo.
        for match in self.REGEX_CAR.finditer(text):
            _add(match.start(), match.end(), self.SCORE_CAR)

        return results


# ============================================================
# CODICE FISCALE SPEZZATO DA SPAZI (R-18)
# ============================================================
# Gli atti notarili e bancari dattiloscritti scrivono il codice
# fiscale a gruppi: "VRD NNA 81A41 H501X" invece di
# "VRDNNA81A41H501X". Nei PDF scansionati l'OCR restituisce quei
# gruppi come parole distinte, quindi il recognizer predefinito di
# Presidio — che pretende 16 caratteri attaccati — non vede nulla.
#
# Qui ricomponiamo i token adiacenti e verifichiamo la struttura del
# codice; quando torna anche il carattere di controllo lo score è
# alto, perché un falso positivo diventa statisticamente trascurabile.

_CF_BODY_RE = re.compile(
    r"^[A-Z]{6}\d{2}[ABCDEHLMPRST]\d{2}[A-Z]\d{3}[A-Z]$"
)
# Token candidati: lettere/cifre maiuscole, da soli o a gruppi.
_CF_TOKEN_RE = re.compile(r"[A-Z0-9]{1,16}")
_CF_MAX_TOKENS = 6

# Tabella ufficiale per il carattere di controllo (DM 23/12/1976).
_CF_ODD = {
    "0": 1, "1": 0, "2": 5, "3": 7, "4": 9, "5": 13, "6": 15, "7": 17,
    "8": 19, "9": 21, "A": 1, "B": 0, "C": 5, "D": 7, "E": 9, "F": 13,
    "G": 15, "H": 17, "I": 19, "J": 21, "K": 2, "L": 4, "M": 18, "N": 20,
    "O": 11, "P": 3, "Q": 6, "R": 8, "S": 12, "T": 14, "U": 16, "V": 10,
    "W": 22, "X": 25, "Y": 24, "Z": 23,
}
_CF_EVEN = {
    "0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7,
    "8": 8, "9": 9, "A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5,
    "G": 6, "H": 7, "I": 8, "J": 9, "K": 10, "L": 11, "M": 12, "N": 13,
    "O": 14, "P": 15, "Q": 16, "R": 17, "S": 18, "T": 19, "U": 20,
    "V": 21, "W": 22, "X": 23, "Y": 24, "Z": 25,
}


def is_valid_fiscal_code(code):
    """True se il carattere di controllo del codice fiscale torna."""
    if not _CF_BODY_RE.match(code):
        return False
    total = 0
    for i, ch in enumerate(code[:15]):
        total += _CF_ODD[ch] if i % 2 == 0 else _CF_EVEN[ch]
    return chr(ord("A") + total % 26) == code[15]


class ItSpacedFiscalCodeRecognizer(EntityRecognizer):
    """Codice fiscale anche quando è spezzato in gruppi da spazi."""

    SCORE_VALID = 0.95       # struttura + carattere di controllo
    SCORE_STRUCTURE = 0.6    # solo struttura (OCR può sbagliare una lettera)

    def __init__(self):
        super().__init__(
            supported_entities=["IT_FISCAL_CODE"],
            supported_language="it",
            name="ItSpacedFiscalCodeRecognizer",
        )

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IT_FISCAL_CODE" not in entities:
            return []

        tokens = list(_CF_TOKEN_RE.finditer(text))
        results = []
        taken = []

        for i, first in enumerate(tokens):
            joined = ""
            for j in range(i, min(i + _CF_MAX_TOKENS, len(tokens))):
                tok = tokens[j]
                # I token devono essere separati solo da spazi orizzontali
                # o da un a capo: un punto o una virgola in mezzo
                # significa che sono due cose diverse.
                if j > i and text[tokens[j - 1].end():tok.start()].strip():
                    break
                joined += tok.group()
                if len(joined) > 16:
                    break
                if len(joined) < 16:
                    continue
                start, end = first.start(), tok.end()
                if any(s < end and e > start for s, e in taken):
                    break
                if not _CF_BODY_RE.match(joined):
                    break
                score = (self.SCORE_VALID if is_valid_fiscal_code(joined)
                         else self.SCORE_STRUCTURE)
                taken.append((start, end))
                results.append(RecognizerResult(
                    entity_type="IT_FISCAL_CODE",
                    start=start, end=end, score=score,
                ))
                break

        return results


# ============================================================
# DATE DI NASCITA, POLIZZE, LOCALITÀ (R-26, R-27, R-30)
# ============================================================

class ItBirthDateRecognizer(EntityRecognizer):
    """
    R-26: data di nascita — la data che segue "nato/nata/nati",
    eventualmente con il luogo ("nato a Trento il 10/01/1980"). Si
    oscura solo la data: le altre date dell'atto (sinistro, udienze)
    restano leggibili, perché quasi sempre servono a capire la vicenda.
    """

    # B3: forme comuni che la prima versione non copriva — "nato a Roma
    # l'11/08/1975", toponimi con particelle minuscole ("Bassano del
    # Grappa"), abbreviazioni ("S. Giovanni in Persiceto"), doppio nome
    # ("Bolzano/Bozen"), sigla della provincia, "nato/a", "n. a", e
    # l'etichetta dei moduli "Data di nascita:".
    _LUOGO_INIZIO = r"(?:[A-ZÀ-Ý]\.|[A-ZÀ-Ý][\w'’\-/]*)"
    _LUOGO_SEGUITO = (
        r"(?:[A-ZÀ-Ý]\.|[A-ZÀ-Ý][\w'’\-/]*|\([A-Za-z]{2}\)|d['’][A-ZÀ-Ý][\w'’\-]*"
        r"|(?:di|del|della|dello|dei|degli|delle|in|sul|sulla|al|alla|de|la|lo|le)"
        r"(?=\s+[A-ZÀ-Ý]))"
    )
    REGEX = re.compile(
        r"(?:\b(?i:nat[oaie])(?:/[aei])?|\b[nN]\.(?=\s+(?:a|in|ad)\s+[A-ZÀ-Ý]))"
        # [^\w\s]{0,2}: sulle scansioni sporche l'OCR mette virgolette o punti
        # spuri attorno alla preposizione ("nato ‘a’ Rimini").
        rf"(?:\s+[^\w\s]{{0,2}}(?i:a|in|ad)[^\w\s]{{0,2}}\s+{_LUOGO_INIZIO}(?:\s+{_LUOGO_SEGUITO}){{0,5}})?"
        # Sulle scansioni l'OCR legge spesso "l'11/08/1975" come "1'11/08/1975"
    # o "1l'8/3/1962": l'articolo eliso si accetta anche in queste forme.
    r"\s*,?\s*(?:(?i:il|in\s+data(?:\s+del)?|addì|lì)\s+|[lL1I|]{1,2}\s?['’‘`´]\s*)?"
        rf"({_DATE_FULL_RE.pattern})"
    )
    REGEX_ETICHETTA = re.compile(
        r"\b(?i:data\s+(?:di\s+)?nascita)\s*[:\-–]?\s*"
        rf"({_DATE_FULL_RE.pattern})"
    )
    # Nei moduli battuti a macchina: "ROSSI MARIO N. 12/3/58". La "N."
    # deve seguire cognome e nome (due parole con la maiuscola) e precedere
    # subito una data completa; sulle righe puntinate l'OCR legge i
    # puntini come punti ("N....12/3/58"). "Sentenza n. 12/3/2021" e
    # simili sono numeri di atti, non nascite.
    REGEX_N = re.compile(
        r"(?P<nome1>[A-ZÀ-Ý][A-Za-zÀ-ÿ'’]+)[\s.,]{1,4}(?P<nome2>[A-ZÀ-Ý][A-Za-zÀ-ÿ'’]+)"
        r"[\s.,]{1,6}[nN]\.[\s.]{0,8}"
        rf"({_DATE_FULL_RE.pattern})"
    )
    _NON_NOMI = frozenset({
        "sentenza", "ordinanza", "decreto", "fattura", "protocollo", "prot",
        "delibera", "determina", "ricorso", "pratica", "verbale", "atto",
        "rep", "repertorio", "raccolta", "registro", "nota", "lettera",
        "circolare", "legge", "art", "articolo", "pos", "posizione", "doc",
        "presentazione", "distinta", "ricevuta", "bolla", "assegno", "effetto",
        "effetti", "bonifico", "disposizione", "operazione", "ordine", "contratto",
        "mandato", "richiesta", "domanda", "rif", "riferimento", "conto", "fido",
    })
    SCORE = 0.9

    def __init__(self):
        super().__init__(supported_entities=["IT_BIRTH_DATE"],
                         supported_language="it", name="ItBirthDateRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IT_BIRTH_DATE" not in entities:
            return []
        trovate = {}
        for regex in (self.REGEX, self.REGEX_ETICHETTA):
            for m in regex.finditer(text):
                trovate[(m.start(1), m.end(1))] = None
        for m in self.REGEX_N.finditer(text):
            # Cognome e nome prima della "N.": due parole con la maiuscola,
            # nessuna delle quali è un tipo di documento ("Distinta
            # Presentazione n. 12/03/02" è un numero di distinta).
            if not {m.group("nome1").casefold(), m.group("nome2").casefold()} & self._NON_NOMI:
                trovate[(m.start(3), m.end(3))] = None
        return [RecognizerResult(entity_type="IT_BIRTH_DATE", start=a, end=b,
                                 score=self.SCORE)
                for a, b in sorted(trovate)]


class ItIbanRecognizer(EntityRecognizer):
    """
    IBAN italiano riconosciuto dalla forma, anche se le cifre di
    controllo non tornano. Il riconoscitore predefinito scarta gli IBAN
    che non superano il controllo: sulle scansioni basta una lettera
    letta come cifra ("IT42L…" → "IT421…", "IT…" → "1T…") perché
    l'IBAN resti in chiaro, senza alcun avviso. Un IBAN con un errore di
    battitura in un documento digitale resta comunque un dato da coprire.
    """

    # IT + 2 cifre di controllo + CIN + ABI (5) + CAB (5) + conto (12).
    # Solo le tre scritture in uso: di seguito, a gruppi di quattro, oppure
    # per componenti. Spazi liberi fra i caratteri farebbero scambiare per
    # IBAN una partita IVA seguita da altri numeri ("IT01234567890 REA 123456").
    _INIZIO = r"(?<![A-Za-z0-9])[I1l|]T"
    REGEX = re.compile(
        rf"{_INIZIO}[0-9OIl]{{2}}[A-Z0-9]{{23}}(?![A-Za-z0-9])"
        rf"|{_INIZIO}[0-9OIl]{{2}}(?: [A-Z0-9]{{4}}){{5}} [A-Z0-9]{{3}}(?![A-Za-z0-9])"
        rf"|{_INIZIO} ?[0-9OIl]{{2}} ?[A-Z0-9] ?[0-9OIlSB]{{5}} ?[0-9OIlSB]{{5}} ?[A-Z0-9]{{12}}(?![A-Za-z0-9])"
        # Nelle tabelle delle coordinate bancarie ogni componente sta in
        # una casella: l'OCR le legge separate da spazi o barre e spesso
        # spezza il numero di conto, la cui coda finisce più avanti nel
        # testo. Con CIN, ABI e CAB al loro posto la forma è inconfondibile
        # anche se del conto restano solo le prime 8 cifre.
        rf"|{_INIZIO}[ |]{{1,3}}[0-9OIl]{{2}}[ |]{{1,3}}[A-Z][ |]{{1,3}}[0-9OIlSB]{{5}}[ |]{{1,3}}[0-9OIlSB]{{5}}"
        r"[ |]{1,3}[A-Z0-9]{8,12}(?![A-Za-z0-9])"
    )
    # Stampe ad aghi: l'IBAN a gruppi di quattro esce con qualche carattere
    # sbagliato, spesso proprio "IT" ("7724 QI12 3412 ..."). La sequenza di
    # cinque o sei gruppi da quattro più uno da tre, quasi tutta di cifre,
    # ha comunque la forma inconfondibile dell'IBAN italiano.
    REGEX_GRUPPI = re.compile(
        r"(?<![A-Za-z0-9])(?:[A-Z0-9]{4} ){5,6}[A-Z0-9]{3}(?![A-Za-z0-9])"
    )
    SCORE = 0.6

    def __init__(self):
        super().__init__(supported_entities=["IBAN_CODE"],
                         supported_language="it", name="ItIbanRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IBAN_CODE" not in entities:
            return []
        trovati = []
        for m in self.REGEX.finditer(text):
            coda = m.group().replace(" ", "")[5:]
            if sum(c.isdigit() for c in coda) >= 12:      # non una sequenza di parole maiuscole
                trovati.append(RecognizerResult(entity_type="IBAN_CODE", start=m.start(),
                                                end=m.end(), score=self.SCORE))
        for m in self.REGEX_GRUPPI.finditer(text):
            if (sum(c.isdigit() for c in m.group()) >= 16
                    and not any(r.start < m.end() and m.start() < r.end for r in trovati)):
                trovati.append(RecognizerResult(entity_type="IBAN_CODE", start=m.start(),
                                                end=m.end(), score=self.SCORE))
        return trovati


class ItBankAccountRecognizer(EntityRecognizer):
    """
    Numero di conto corrente dopo la sua etichetta ("conto n. 000000123456",
    "c/c 1234567"). Negli estratti conto il numero compare da solo, senza
    l'IBAN, e identifica il correntista quanto l'IBAN: per questo rientra
    nella casella IBAN. Servono almeno 6 cifre: "conto n. 3" è un elenco.
    """

    REGEX = re.compile(
        r"\b(?:(?i:c/c|conto\s+corrente)\s*(?i:n\.?|nr\.?|n°|numero)?"
        r"|(?i:conto)\s*(?i:n\.?|nr\.?|n°|numero)(?![a-z]))\s*[:.]?\s*"
        r"(\d(?:[\d ]{4,18})\d)(?![\d/])"
    )
    SCORE = 0.6

    def __init__(self):
        super().__init__(supported_entities=["IBAN_CODE"],
                         supported_language="it", name="ItBankAccountRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IBAN_CODE" not in entities:
            return []
        return [RecognizerResult(entity_type="IBAN_CODE", start=m.start(1), end=m.end(1),
                                 score=self.SCORE)
                for m in self.REGEX.finditer(text)
                if sum(c.isdigit() for c in m.group(1)) >= 6]


class ItDateRecognizer(EntityRecognizer):
    """
    R-25: date in italiano. Presidio ha un riconoscitore di date solo per
    l'inglese e il modello italiano di spaCy non ha una categoria "data":
    per l'italiano nessuno produceva DATE_TIME, e la casella "Date" non
    oscurava nulla a qualunque soglia (segnalato su una sentenza).
    """

    SCORE = 0.85

    def __init__(self):
        super().__init__(supported_entities=["DATE_TIME"],
                         supported_language="it", name="ItDateRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "DATE_TIME" not in entities:
            return []
        return [RecognizerResult(entity_type="DATE_TIME", start=m.start(),
                                 end=m.end(), score=self.SCORE)
                for m in _DATE_FULL_RE.finditer(text)]


class ItPolicyNumberRecognizer(EntityRecognizer):
    """
    R-27: numero di polizza assicurativa ("n. polizza 123456789",
    "polizza n. 123456789"). Serve un codice vero: almeno 4 cifre, così
    "polizza RC auto" o "massimale di polizza" non producono nulla.
    """

    _CODICE = r"([A-Z0-9][A-Z0-9./\-]{3,24}[A-Z0-9])"
    REGEX = re.compile(
        r"\b(?:(?i:polizz[ae])(?:\s+(?i:assicurativ[ae]))?\s*(?:(?i:n\.?|nr\.?|n°|num\.?|numero)\s*)?"
        r"|(?i:n\.?|nr\.?|n°|numero)\s*(?i:di\s+)?(?i:polizz[ae])\s*)"
        rf"{_CODICE}"
    )
    SCORE = 0.85

    def __init__(self):
        super().__init__(supported_entities=["IT_POLICY_NUMBER"],
                         supported_language="it", name="ItPolicyNumberRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IT_POLICY_NUMBER" not in entities:
            return []
        out = []
        for m in self.REGEX.finditer(text):
            codice = m.group(1).rstrip(".-/")
            if sum(c.isdigit() for c in codice) < 4:
                continue
            out.append(RecognizerResult(entity_type="IT_POLICY_NUMBER", start=m.start(1),
                                        end=m.start(1) + len(codice), score=self.SCORE))
        return out


class ItLocalityRecognizer(EntityRecognizer):
    """
    R-30: toponimi introdotti da "località", "frazione", "regione"...
    ("in località “Pian dei Larici”", "loc. Prato Alto"). Sono spesso nomi
    rurali o dialettali che il NER non conosce, e indicano con
    precisione il luogo di un fatto.
    """

    _TRIGGER = (r"\b(?i:località|localita|loc\.|frazione|fraz\.|regione|reg\.|"
                r"contrada|c\.da|c/da|borgata)")
    REGEX_VIRGOLETTE = re.compile(_TRIGGER + r"\s*[“\"«‘']([^”\"»’'\n]{2,40})[”\"»’']")
    REGEX_NOME = re.compile(
        _TRIGGER + r"\s+((?:[A-ZÀ-Ý][\w'’\-]*)(?:\s+(?:[A-ZÀ-Ý][\w'’\-]*|de|di|del|della|sa|su|is|sos|sas)){0,3})"
    )
    _NON_TOPONIMI = {"ignota", "imprecisata", "sconosciuta", "non", "indicata", "Ignota"}
    SCORE = 0.85

    def __init__(self):
        super().__init__(supported_entities=["LOCATION"],
                         supported_language="it", name="ItLocalityRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "LOCATION" not in entities:
            return []
        out, presi = [], []
        for regex in (self.REGEX_VIRGOLETTE, self.REGEX_NOME):
            for m in regex.finditer(text):
                s, e = m.start(1), m.end(1)
                nome = text[s:e].strip()
                if not nome or nome.split()[0].lower() in self._NON_TOPONIMI:
                    continue
                # niente parole minuscole in coda ("Prato Alto di", "Fondo del")
                while e > s and text[s:e].split()[-1].islower():
                    e = s + text[s:e].rstrip().rfind(" ")
                    if e <= s:
                        break
                if e <= s or any(a < e and b > s for a, b in presi):
                    continue
                presi.append((s, e))
                out.append(RecognizerResult(entity_type="LOCATION", start=s, end=e,
                                            score=self.SCORE))
        return out


class ItStreetAddressRecognizer(EntityRecognizer):
    """
    B5: nome della via, numero civico e CAP di un indirizzo.

    La casella "Località e indirizzi" oscurava il nome della via e il
    comune ma lasciava "27/B, 38051": abbastanza, con il resto dell'atto,
    per ritrovare l'abitazione. Qui si riconoscono il civico che segue
    un odonimo ("via Giuseppe Verdi n. 27/B", "Piazza Dante 3") e il CAP
    che segue il civico. L'odonimo deve cominciare con la maiuscola (o
    con una particella seguita da maiuscola): "il corso di formazione
    2021" e "così via 3 volte" non sono indirizzi.
    """

    _STRADA = (r"(?:[Vv]ia|[Vv]iale|[Vv]\.le|[Pp]iazza|[Pp]\.zza|[Pp]iazzale|[Cc]orso"
               r"|[Cc]\.so|[Ll]argo|[Vv]icolo|[Ss]trada|[Cc]ontrada|[Cc]\.da"
               r"|[Ll]ocalit[àa]|[Ff]razione|[Tt]raversa"
               r"|VIA|VIALE|PIAZZA|PIAZZALE|CORSO|LARGO|VICOLO|STRADA|CONTRADA|TRAVERSA)")
    _ODONIMO = (r"(?:[A-ZÀ-Ý][\w'’\-.]*"
                r"|(?:di|del|della|dello|dei|degli|delle|de)(?=\s+[A-ZÀ-Ý]))")
    REGEX = re.compile(
        rf"\b{_STRADA}\s+(?P<odonimo>{_ODONIMO}(?:\s+{_ODONIMO}){{0,4}}?)"
        r"\s*,?\s*(?:(?i:n\.?|nr\.?|num\.?|civico)\s*)?"
        r"(?P<civico>\d{1,4}(?:\s?/\s?[A-Za-z0-9]{1,3}|[A-Za-z](?![A-Za-zÀ-ÿ]))?)(?!\d)"
        r"(?:\s*[,\-–]?\s*(?P<cap>\d{5})(?!\d))?"
    )
    SCORE = 0.6

    def __init__(self):
        super().__init__(supported_entities=["IT_ADDRESS"],
                         supported_language="it", name="ItStreetAddressRecognizer")

    def load(self):
        pass

    def analyze(self, text, entities, nlp_artifacts=None):
        if entities and "IT_ADDRESS" not in entities:
            return []
        risultati = []
        for m in self.REGEX.finditer(text):
            # Il nome della via si copre insieme al civico: "via ***** n. **"
            # lasciava leggere la strada, e in un paese piccolo la strada
            # basta a ritrovare la casa. Resta leggibile solo "via".
            for gruppo in ("odonimo", "civico", "cap"):
                if m.group(gruppo):
                    risultati.append(RecognizerResult(
                        entity_type="IT_ADDRESS", start=m.start(gruppo),
                        end=m.end(gruppo), score=self.SCORE))
        return risultati


def build_license_plate_recognizer():
    """Recognizer per targhe di veicoli (entità IT_LICENSE_PLATE)."""
    return ItLicensePlateRecognizer()


# ============================================================
# INIZIALIZZAZIONE MOTORE DI ANALISI
# ============================================================

def initialize_analyzer():
    """Inizializza l'analyzer di Presidio con modello italiano."""
    configuration = {
        "nlp_engine_name": "spacy",
        "models": [{"lang_code": "it", "model_name": "it_core_news_lg"}],
    }
    provider = NlpEngineProvider(nlp_configuration=configuration)
    nlp_engine = provider.create_engine()

    registry = RecognizerRegistry(supported_languages=["it"])
    registry.load_predefined_recognizers(languages=["it"])
    # R-03: nomi in contesti legali che il NER statistico manca
    registry.add_recognizer(ItLegalNameRecognizer())
    # R-11: targhe di veicoli italiane
    registry.add_recognizer(build_license_plate_recognizer())
    # R-18: codice fiscale scritto a gruppi ("VRD NNA 81A41 H501X")
    registry.add_recognizer(ItSpacedFiscalCodeRecognizer())
    # R-22: destinatari in maiuscolo nei blocchi indirizzo
    registry.add_recognizer(ItRecipientNameRecognizer())
    # R-26/R-27/R-30: date di nascita, numeri di polizza, località
    registry.add_recognizer(ItBirthDateRecognizer())
    registry.add_recognizer(ItDateRecognizer())
    registry.add_recognizer(ItPolicyNumberRecognizer())
    registry.add_recognizer(ItLocalityRecognizer())
    # B5: numero civico e CAP
    registry.add_recognizer(ItStreetAddressRecognizer())
    # IBAN italiano letto male dall'OCR (cifre di controllo che non tornano)
    registry.add_recognizer(ItIbanRecognizer())
    registry.add_recognizer(ItBankAccountRecognizer())
    # B6: il riconoscitore di telefoni predefinito copre US, GB, DE, FR,
    # IL, IN, CA, BR — non l'Italia: i numeri senza +39 venivano presi
    # solo se per caso validi in uno di quei Paesi.
    registry.add_recognizer(PhoneRecognizer(
        supported_regions=("IT",), supported_language="it"))

    analyzer = AnalyzerEngine(
        nlp_engine=nlp_engine,
        registry=registry,
        supported_languages=["it"],
    )
    return analyzer


# ============================================================
# SANITIZZAZIONE PDF (M-01, M-03)
# ============================================================

def sanitize_pdf_metadata(doc, strict=False):
    """
    M-01: Rimuove TUTTI i metadata del PDF (autore, titolo, oggetto,
    creator, producer) e l'XMP metadata stream.

    Un PDF generato da Word può avere autore "Mario Rossi" nei metadata;
    pdfinfo o qualsiasi PDF reader li mostra. Vanno azzerati.
    """
    try:
        # Azzera tutti i metadata standard
        doc.set_metadata({
            "title": "",
            "author": "",
            "subject": "",
            "keywords": "",
            "creator": "",
            "producer": "",
            "creationDate": "",
            "modDate": "",
        })
        # Rimuove anche l'XMP metadata stream (Adobe Extensible Metadata)
        doc.del_xml_metadata()
        logger.info("Metadata sanitizzati")
    except Exception as e:
        logger.warning("Sanitizzazione metadata fallita: %s", e)
        if strict:
            # A11: redact_pdf non consegna un file che non ha potuto pulire
            raise


def _is_javascript_object(doc, xref):
    """
    C3: True se l'oggetto è un'azione JavaScript o ne porta il codice.

    Si guardano le CHIAVI del dizionario, non il testo dell'oggetto: la
    vecchia ricerca della sottostringa "/JS" azzerava anche oggetti
    innocenti, per esempio un carattere chiamato "/JSABCD+Helvetica".
    """
    try:
        chiavi = doc.xref_get_keys(xref)
    except Exception:
        return False
    if "JS" in chiavi or "JavaScript" in chiavi:
        return True
    if "S" in chiavi:
        try:
            return doc.xref_get_key(xref, "S") == ("name", "/JavaScript")
        except Exception:
            return False
    return False


def sanitize_pdf_objects(doc, strict=False):
    """
    M-03: Rimuove annotazioni, link, campi modulo, allegati e JavaScript.

    Per documenti legali è critico: i commenti spesso contengono nomi,
    gli allegati possono essere CV/contratti, i campi form contengono
    dati inseriti, i link indirizzi email e percorsi di file, JavaScript
    può estrarre informazioni.

    Con strict=True (lo usa redact_pdf) un errore, o qualcosa che resta
    dopo la pulizia, solleva un'eccezione invece di finire solo nel log:
    il documento non viene consegnato (A11).
    """
    annotations_removed = 0
    forms_cleared = 0
    js_removed = 0

    try:
        # 1. Annotazioni (commenti, sticky note, evidenziature) su ogni pagina
        for page in doc:
            annots = list(page.annots() or [])
            for annot in annots:
                try:
                    page.delete_annot(annot)
                    annotations_removed += 1
                except Exception as e:
                    logger.warning("Rimozione annotazione fallita: %s", e)

        # 2. Campi modulo. A1: vanno ELIMINATI, non svuotati —
        # `widget.field_value = ""` seguito da update() non cancella nulla
        # (PyMuPDF ignora la stringa vuota), e resterebbero comunque nome
        # del campo e suggerimento. redact_pdf li ha già trasformati in
        # testo della pagina prima dell'analisi; qui si toglie ciò che
        # fosse rimasto, e il modulo dal catalogo.
        for page in doc:
            for widget in list(page.widgets() or []):
                try:
                    page.delete_widget(widget)
                    forms_cleared += 1
                except Exception as e:
                    logger.warning("Rimozione campo modulo fallita: %s", type(e).__name__)
        try:
            catalogo = doc.pdf_catalog()
            if doc.xref_get_key(catalogo, "AcroForm")[0] != "null":
                doc.xref_set_key(catalogo, "AcroForm", "null")
        except Exception as e:
            logger.warning("Rimozione AcroForm fallita: %s", type(e).__name__)
            if strict:
                raise

        # 2b. A6: link (mailto con nome e cognome, percorsi di file...).
        # page.annots() non li comprende: vanno tolti a parte.
        for page in doc:
            for link in list(page.get_links() or []):
                try:
                    page.delete_link(link)
                except Exception as e:
                    logger.warning("Rimozione link fallita: %s", type(e).__name__)

        # 3. Allegati embedded (file collegati al PDF)
        attachments_removed = 0
        # M-03-R3 (#4): cancelliamo per indice, non per nome. embfile_del(name)
        # rimuove solo la prima occorrenza con quel nome — PDF prodotti fuori
        # PyMuPDF (Acrobat, Word) possono avere allegati con nomi duplicati.
        # L'eliminazione rinumera gli indici, quindi rileggiamo il count a
        # ogni iterazione e rimuoviamo sempre l'ultimo.
        try:
            max_iterations = doc.embfile_count() + 10  # safety cap
            iteration = 0
            while doc.embfile_count() > 0 and iteration < max_iterations:
                iteration += 1
                last_idx = doc.embfile_count() - 1
                try:
                    doc.embfile_del(last_idx)
                    attachments_removed += 1
                except Exception as e:
                    logger.warning(
                        "Rimozione allegato indice %d fallita: %s", last_idx, e
                    )
                    break  # evita loop infinito se un entry rifiuta di essere cancellato
        except Exception as e:
            logger.warning("Enumerazione allegati fallita: %s", e)

        # 4. JavaScript a livello documento (può eseguire codice all'apertura)
        # M-03-R1 (#2): doc.get_js() NON esiste in PyMuPDF — il vecchio guard
        # sollevava AttributeError che veniva ingoiato silenziosamente, quindi
        # questa branca non è mai eseguita dalla v1.0.0. Eseguiamo il loop xref
        # direttamente e logghiamo le singole eccezioni invece di nasconderle.
        for xref in range(1, doc.xref_length()):
            try:
                if _is_javascript_object(doc, xref):
                    # Sostituisce il contenuto con dict vuoto
                    doc.update_object(xref, "<<>>")
                    js_removed += 1
            except Exception as e:
                logger.warning("xref %d cleanup fallito: %s", xref, e)

        # M-03-R2 (#3): defense in depth. Anche con gli xref svuotati, il
        # catalog continua a riferire /Names/JavaScript e /OpenAction —
        # comportamento dei reader su dict vuoti è undefined (PDF spec) e in
        # ogni caso il documento "anonimizzato" continuerebbe ad annunciare
        # che conteneva JS. Strippiamo i riferimenti dal catalog.
        try:
            catalog_xref = doc.pdf_catalog()
            for catalog_key in ("OpenAction", "AA"):
                try:
                    doc.xref_set_key(catalog_xref, catalog_key, "null")
                except Exception as e:
                    logger.debug("Catalog /%s cleanup skipped: %s", catalog_key, e)
            # Per /Names rimuoviamo solo la subkey JavaScript (altri /Names
            # possono essere legittimi per dest, EmbeddedFiles ecc.).
            try:
                names_obj = doc.xref_get_key(catalog_xref, "Names")
                # xref_get_key restituisce ("xref","<xref> 0 R") oppure
                # ("dict","<< ... >>"); in entrambi i casi usiamo set_key
                # per rimuovere la subkey JavaScript se presente.
                if names_obj and len(names_obj) >= 2 and "JavaScript" in str(names_obj[1]):
                    doc.xref_set_key(catalog_xref, "Names", "null")
            except Exception as e:
                logger.debug("Catalog /Names cleanup skipped: %s", e)
            # xref_set_key(..., "null") NON cancella la chiave: lascia la
            # coppia "/Chiave null" nel dict (implementazione rebased,
            # PyMuPDF >= 1.24). Un valore null equivale a chiave assente per
            # la PDF spec (ISO 32000-1 §7.3.7), ma la coppia sopravvive anche
            # al save e il catalog continuerebbe ad annunciare che il
            # documento aveva OpenAction/JS. Il passaggio via set_key però
            # normalizza qualunque valore (ref indiretto, dict annidato) al
            # letterale "null", quindi ora possiamo rimuovere le coppie
            # testualmente in modo sicuro.
            try:
                catalog_text = doc.xref_object(catalog_xref, compressed=True)
                cleaned = re.sub(
                    r"/(?:OpenAction|AA|Names)\s+null", "", catalog_text
                )
                if cleaned != catalog_text:
                    doc.update_object(catalog_xref, cleaned)
            except Exception as e:
                logger.debug("Catalog null-key strip skipped: %s", e)
        except Exception as e:
            logger.warning("Catalog cleanup fallito: %s", e)

        logger.info(
            "Sanitizzazione: %d annotazioni, %d form fields, %d allegati, %d JS rimossi",
            annotations_removed, forms_cleared, attachments_removed, js_removed
        )

        if strict:
            # A11: controllo finale — nulla di ciò che andava tolto resta
            for page in doc:
                if (list(page.annots() or []) or list(page.widgets() or [])
                        or page.get_links()):
                    raise RuntimeError("annotazioni, campi o link residui dopo la pulizia")
            if doc.embfile_count() > 0:
                raise RuntimeError("allegati residui dopo la pulizia")

        return {
            "annotations": annotations_removed,
            "forms": forms_cleared,
            "attachments": attachments_removed,
            "javascript": js_removed,
        }

    except Exception as e:
        logger.warning("Sanitizzazione oggetti fallita: %s", e)
        if strict:
            raise
        return {"annotations": 0, "forms": 0, "attachments": 0, "javascript": 0}


# ============================================================
# UTILITY
# ============================================================

def is_scanned_page(page, threshold_chars=50):
    """Heuristica: pagina con pochissimo testo estraibile = probabilmente scansionata."""
    text = page.get_text()
    return len(text.strip()) < threshold_chars


def has_inline_images(page, min_image_area_ratio=0.05):
    """
    M-02: Detect immagini inline significative in una pagina testuale.

    Una pagina di contratto con testo + foto di carta d'identità
    NON viene rilevata come "scansionata" (ha abbondante testo),
    ma l'immagine contiene PII che vanno OCRate.

    Ritorna True se ci sono immagini che occupano almeno il 5%
    dell'area della pagina (escludiamo logo piccoli, watermark, ecc.).
    """
    try:
        images = page.get_images(full=True)
        if not images:
            return False

        page_area = abs(page.mediabox.width) * abs(page.mediabox.height)
        if page_area <= 0:
            return False

        # Calcola area totale delle immagini significative
        for img in images:
            xref = img[0]
            # Trova i bounding box dell'immagine sulla pagina
            try:
                bbox_list = page.get_image_bbox(img)
                if not isinstance(bbox_list, list):
                    bbox_list = [bbox_list]
                for bbox in bbox_list:
                    if hasattr(bbox, "width") and hasattr(bbox, "height"):
                        img_area = abs(bbox.width) * abs(bbox.height)
                        if img_area / page_area >= min_image_area_ratio:
                            return True
            except Exception:
                # Se non riusciamo a calcolare il bbox, conservativo: True
                return True

        return False
    except Exception as e:
        logger.warning("Detection immagini fallita: %s", e)
        return False


# Soglie per le immagini nelle pagine con testo (audit A2, A7).
# - Un'immagine che copre almeno un quarto della pagina e ha pochissimo
#   testo sopra è una scansione, anche se la pagina ha del testo vero a
#   margine (timbro di deposito, numero di protocollo, glifo di firma).
# - Sopra il 2% della pagina un'immagine può contenere dati (firma,
#   timbro con nome, foto di un documento): se non passa dall'OCR, la
#   pagina va segnalata. Sotto restano i loghi piccoli.
AREA_IMMAGINE_DOMINANTE = 0.25
COPERTURA_TESTO_MINIMA = 0.03
AREA_IMMAGINE_DA_SEGNALARE = 0.02


def _immagini_della_pagina(page, *, strict=False):
    """Rettangoli delle immagini visibili sulla pagina."""
    rettangoli = []
    area_pagina = page.rect * page.derotation_matrix
    try:
        for info in page.get_image_info():
            r = fitz.Rect(info["bbox"]) & area_pagina
            if not r.is_empty and r.width > 1 and r.height > 1:
                rettangoli.append(r)
    except Exception as e:
        logger.warning("Elenco immagini fallito: %s", type(e).__name__)
        if strict:
            raise
    return rettangoli


def has_image_dominated_content(page):
    """
    A2: True se la pagina è in sostanza una scansione, qualunque sia la
    quantità di testo estraibile.

    La vecchia regola guardava solo i caratteri: bastavano 50 caratteri
    di testo vero (un timbro "Copia conforme... depositato nel fascicolo
    telematico") perché una pagina-immagine fosse trattata come testuale
    e uscisse interamente in chiaro. Qui si guarda la copertura: una
    grande immagine con quasi nessuna parola sopra va letta con l'OCR.
    Una pagina digitale con un'immagine di sfondo (carta intestata) ha
    invece molto testo sopra l'immagine e resta testuale.
    """
    area_pagina = abs(page.rect.width * page.rect.height)
    if area_pagina <= 0:
        return False
    grandi = [r for r in _immagini_della_pagina(page)
              if abs(r.width * r.height) / area_pagina >= AREA_IMMAGINE_DOMINANTE]
    if not grandi:
        return False
    try:
        parole = [fitz.Rect(w[:4]) for w in page.get_text("words")]
    except Exception:
        return True   # nel dubbio, OCR
    for img in grandi:
        coperta = 0.0
        for w in parole:
            inter = w & img
            if not inter.is_empty:
                coperta += abs(inter.width * inter.height)
        if coperta / abs(img.width * img.height) < COPERTURA_TESTO_MINIMA:
            return True
    return False


def open_source_document(input_bytes):
    """
    Apre il PDF da elaborare. Solleva DocumentoNonElaborabile, con un
    messaggio per l'utente, invece di lasciar arrivare all'interfaccia
    un'eccezione con la traccia dello stack.
    """
    try:
        doc = fitz.open(stream=input_bytes, filetype="pdf")
    except Exception as e:
        logger.error("Apertura PDF fallita: %s", type(e).__name__)
        raise DocumentoNonElaborabile(
            "il file non è un PDF leggibile (potrebbe essere danneggiato)") from None
    if doc.needs_pass:
        doc.close()
        raise DocumentoNonElaborabile(
            "il PDF è protetto da una password di apertura: "
            "rimuovila e carica di nuovo il file")
    return doc


def prepare_source_document(doc):
    """
    Porta nel contenuto delle pagine tutto ciò che l'estrazione del testo
    altrimenti non vedrebbe, così che venga analizzato come il resto.

    Regola dell'intero percorso: il PDF prodotto contiene solo ciò che
    l'analisi ha visto.

    - A4 livelli nascosti: vengono resi visibili. Nel PDF prodotto la
      definizione dei livelli non c'è più, quindi il loro contenuto
      sarebbe comunque visibile: deve passare dall'analisi.
    - A1/A10 campi modulo: i valori digitati in un modulo compilabile
      vivono nei campi, non nella pagina. Svuotarli non funzionava (e
      avrebbe restituito un modulo in bianco): qui diventano testo della
      pagina, che viene poi analizzato e oscurato come ogni altro testo.
      Il modulo interattivo sparisce, e con lui nomi dei campi,
      suggerimenti, dati XFA e dizionari di firma digitale.

    Ritorna (documento, numero di campi trasformati in testo). Il
    documento può essere una NUOVA istanza: dopo queste modifiche viene
    riletto da capo, perché MuPDF tiene in memoria lo stato dei livelli
    e le pagine già caricate.
    """
    modificato = False

    # I livelli per primi, prima che qualunque pagina venga caricata.
    try:
        # Senza /OCProperties tutto il contenuto è visibile: è lo stato in
        # cui si troverà il PDF prodotto (set_layer non basta: l'estrazione
        # del testo continua a ignorare i livelli spenti).
        catalogo = doc.pdf_catalog()
        if doc.xref_get_key(catalogo, "OCProperties")[0] != "null":
            doc.xref_set_key(catalogo, "OCProperties", "null")
            modificato = True
    except Exception as e:
        logger.error("Attivazione livelli fallita: %s", type(e).__name__)
        raise DocumentoNonElaborabile(
            "il PDF contiene livelli nascosti che non si possono "
            "rendere visibili: stampalo in PDF e carica la copia") from None

    campi = 0
    try:
        for page in doc:
            campi += sum(1 for _ in (page.widgets() or []))
    except Exception as e:
        logger.warning("Conteggio campi modulo fallito: %s", type(e).__name__)
        campi = -1   # ignoto: si procede comunque con l'appiattimento

    if campi != 0:
        try:
            doc.bake(annots=False, widgets=True)
            modificato = True
        except Exception as e:
            logger.error("Appiattimento campi modulo fallito: %s", type(e).__name__)
            raise DocumentoNonElaborabile(
                "il modulo compilabile contenuto nel PDF non si può "
                "trasformare in testo: stampalo in PDF e carica la copia") from None
        campi = max(campi, 0)

    if modificato:
        try:
            riletto = fitz.open(stream=doc.tobytes(), filetype="pdf")
        except Exception as e:
            logger.error("Rilettura dopo la preparazione fallita: %s", type(e).__name__)
            raise DocumentoNonElaborabile(
                "il PDF non si può preparare per l'analisi: "
                "stampalo in PDF e carica la copia") from None
        doc.close()
        doc = riletto
    return doc, campi


def expand_to_full_page(page):
    """
    A5: porta l'area visibile a coincidere con la pagina fisica.

    In una pagina ritagliata (con Anteprima o Acrobat) il testo fuori dal
    ritaglio non si vede e non veniva estratto, ma restava nel file e
    ricompariva togliendo il ritaglio. Analizzando l'intera pagina fisica
    viene oscurato come il resto. Ritorna (ritaglio, riuscito): il
    ritaglio originale da ripristinare sulla pagina prodotta (None se non
    c'era) e False se la pagina è ritagliata ma non si è potuta estendere
    — in quel caso ciò che sta fuori dal ritaglio NON viene analizzato e
    redact_pdf lo segnala.
    """
    try:
        originale = fitz.Rect(page.cropbox)
        mb = page.mediabox
        # set_cropbox misura la y dal bordo superiore della pagina fisica
        intera = fitz.Rect(mb.x0, 0, mb.x1, mb.y1 - mb.y0)
        if (abs(originale.x0 - intera.x0) < 0.5 and abs(originale.y0 - intera.y0) < 0.5
                and abs(originale.x1 - intera.x1) < 0.5 and abs(originale.y1 - intera.y1) < 0.5):
            return None, True
        page.set_cropbox(intera)
        return originale, True
    except Exception as e:
        logger.warning("Estensione area visibile fallita: %s", type(e).__name__)
        return None, False


def restore_crop(page, originale):
    """Rimette il ritaglio originale sulla pagina (vedi expand_to_full_page)."""
    if originale is None:
        return
    try:
        page.set_cropbox(originale)
    except Exception as e:
        logger.warning("Ripristino ritaglio fallito: %s", type(e).__name__)


def safe_error_message(action, exception):
    """
    L-03: Restituisce un messaggio di errore SENZA esporre dettagli
    sensibili (stacktrace può contenere frammenti del PDF processato).
    """
    error_type = type(exception).__name__
    logger.error("%s: %s", action, error_type)
    return f"❌ {action}: {error_type}."


# ============================================================
# REDAZIONE PAGINA TESTUALE (standard)
# ============================================================
# R-02: due fasi separate.
#   1. analyze_text_page  → analizza il testo ricostruito dalla
#      mappa parole e ritorna i risultati filtrati
#   2. apply_text_redactions → oscura SOLO le parole alle coordinate
#      dell'occorrenza rilevata (niente più search_for globale)

def analyze_text_page(page, selected_entities, analyzer, min_score,
                      page_num, debug_first=False, ui=st):
    """
    Analizza una pagina testuale. Ritorna un dict con la mappa parole,
    i risultati validi e i contatori diagnostici.
    """
    full_text, entries = build_word_map(page)

    if debug_first:
        ui.write(f"🔍 Pagina {page_num} (testuale) — primi 200 caratteri: `{full_text[:200]}`")

    raw_count = 0
    results = []
    dropped_fp = 0
    failed = False

    if full_text.strip() and selected_entities:
        try:
            all_results = analyzer.analyze(
                text=full_text,
                entities=selected_entities,
                language="it",
            )
            raw_count = len(all_results)

            if debug_first and all_results:
                debug_sample = [
                    f"{r.entity_type}={full_text[r.start:r.end][:25]!r}(s={r.score:.2f})"
                    for r in all_results[:6]
                ]
                ui.write(f"   Esempi grezzi: {' | '.join(debug_sample)}")

            for r in all_results:
                if r.score < min_score:
                    continue
                # R-25: le date si riducono alla data vera, senza passare
                # dal filtro dei nomi (che le scartava tutte)
                if r.entity_type == "DATE_TIME":
                    span = restrict_date_span(full_text, r.start, r.end)
                    if span is None or is_case_citation(full_text, *span):
                        dropped_fp += 1
                        continue
                    r.start, r.end = span
                    results.append(r)
                    continue
                # R-07: restringe l'entità NER ai token sostanziali
                if r.entity_type in NER_ENTITY_TYPES:
                    # R-17: le ragioni sociali usano un trim dedicato
                    trimmed = (trim_org_span(full_text, r.start, r.end)
                               if r.entity_type == "ORGANIZATION"
                               else trim_ner_span(full_text, r.start, r.end))
                    if trimmed is None:
                        dropped_fp += 1
                        continue
                    r.start, r.end = trimmed
                # R-01: scarta i falsi positivi del NER
                if is_false_positive(r.entity_type, full_text[r.start:r.end]):
                    dropped_fp += 1
                    continue
                # R-08: non redigere le citazioni giurisprudenziali
                if (r.entity_type in NER_ENTITY_TYPES
                        and is_case_citation(full_text, r.start, r.end, r.entity_type)):
                    dropped_fp += 1
                    continue
                # R-14: marca/modello dopo "automezzo/vettura/..." non si redige
                if (r.entity_type in NER_ENTITY_TYPES
                        and is_vehicle_description(full_text, r.start, r.end)):
                    dropped_fp += 1
                    continue
                # R-13/R-14: città → LOCATION, società → ORGANIZATION
                r.entity_type = retype_city_as_location(
                    r.entity_type, full_text[r.start:r.end])
                r.entity_type = retype_company_as_org(
                    r.entity_type, full_text[r.start:r.end],
                    full_text[r.end:r.end + 25])
                results.append(r)

        except Exception as e:
            # L-03: messaggio sanitizzato, dettagli solo nei log.
            # A3: la pagina NON va avanti senza analisi — redact_pdf la
            # oscura per intero e la riporta tra le pagine fallite.
            ui.error(safe_error_message(f"Analisi pagina {page_num}", e))
            results = []
            failed = True

    return {
        "full_text": full_text,
        "entries": entries,
        "results": results,
        "raw": raw_count,
        "filtered": len(results),
        "dropped_fp": dropped_fp,
        "failed": failed,
    }


def _name_token_ok(pulito):
    """Token di nome propagabile: almeno tre lettere, fatto di lettere
    (con eventuali apostrofi o trattini interni), non boilerplate."""
    lettere = "".join(c for c in pulito if c.isalpha())
    return (len(lettere) >= MIN_TOKEN_LEN
            and pulito not in FALSE_POSITIVE_STOPWORDS
            and all(c.isalpha() or c in "'-" for c in pulito))


def collect_person_tokens(analysis):
    """
    R-04: raccoglie i token dei nomi di persona rilevati, per
    propagarli a tutto il documento (es. "Tavernelli" rilevato a
    pagina 1 viene oscurato anche dove il NER lo manca).

    B8: entrano anche i cognomi con apostrofo o trattino ("D'Alonzi",
    "Rossignoli-Bianchetti"), insieme alle loro parti, così da coprire
    "Alonzi" e "Rossignoli" scritti da soli.
    Restano fuori le parole comuni che sono anche cognomi ("Piazza") e
    i cognomi di due lettere ("Re"): propagati da soli coprirebbero
    ogni piazza e ogni re dell'atto. Vedi collect_ambiguous_surnames.
    """
    tokens = set()
    full_text = analysis["full_text"]
    for r in analysis["results"]:
        if r.entity_type != "PERSON":
            continue
        for token in full_text[r.start:r.end].split():
            if not token.strip(_TOKEN_PUNCT)[:1].isupper():
                continue
            for forma in _token_forms(token):
                if _name_token_ok(forma):
                    tokens.add(forma)
    return tokens


def collect_ambiguous_surnames(analysis):
    """
    B1: cognomi rilevati che NON vengono propagati al resto dell'atto,
    perché coincidono con una parola comune ("Piazza", "Giudice") o
    hanno due lettere ("Re"). Dove compaiono col nome vengono oscurati;
    scritti da soli ("il Piazza") no. L'elenco serve ad avvisare
    l'utente, che può aggiungerli ai termini specifici.
    """
    ambigui = set()
    full_text = analysis["full_text"]
    for r in analysis["results"]:
        if r.entity_type != "PERSON":
            continue
        parole = full_text[r.start:r.end].split()
        if len(parole) < 2:
            continue
        for parola in parole:
            grezzo = parola.strip(_TOKEN_PUNCT)
            if _is_short_name_token(parola) or (
                    grezzo[:1].isupper() and grezzo.lower() in _STOPWORDS_ANCHE_COGNOMI):
                ambigui.add(grezzo)
    return ambigui


def propagation_type(text, known_person_tokens, known_org_tokens):
    """
    R-04/R-14: tipo di propagazione per una parola del documento, o None.
    Solo parole intere con iniziale maiuscola, mai sottostringhe.
    B8: valgono anche la parte dopo un'elisione ("dell'Alonzi") e le
    parti di un doppio cognome, purché a loro volta maiuscole.
    """
    grezzo = unicodedata.normalize("NFKC", text).translate(_APOSTROFI).strip(_TOKEN_PUNCT)
    candidati = []
    if grezzo[:1].isupper():
        candidati.append(grezzo.lower())
    m = _ELISIONE_RE.match(grezzo)
    if m and m.group(1)[:1].isupper():
        candidati.append(m.group(1).lower())
    if "-" in grezzo:
        candidati.extend(p.lower() for p in grezzo.split("-") if p[:1].isupper())
    for c in candidati:
        if c in known_org_tokens:
            return "ORGANIZATION (propagato)"
    for c in candidati:
        if c in known_person_tokens:
            return "PERSON (propagato)"
    return None


def detect_handwriting_on_text_page(page, entries, dpi=300):
    """
    R-23: firme e scritte a mano incollate come IMMAGINI in un PDF
    digitale (la firma scansionata in calce a una lettera generata dal
    gestionale). Prima l'opzione firme agiva solo sulle pagine
    scansionate e queste restavano visibili, a meno di forzare l'OCR su
    tutto — che però trasforma la pagina in un'immagine.

    Si usa lo stesso rilevatore delle scansioni, con le parole del
    livello di testo come prova di stampa, e si tengono solo le aree
    che cadono su un'immagine: il testo vero resta testo.
    Ritorna rettangoli in punti PDF, già ritagliati sull'immagine.
    Il render è a 300 dpi come per l'OCR: il rilevatore è tarato su quella
    risoluzione, e a 150 dpi il tratto di una firma rimpicciolita sparisce.
    La pagina viene renderizzata solo se contiene immagini.
    """
    immagini = []
    try:
        for info in page.get_image_info():
            r = fitz.Rect(info["bbox"]) & page.rect
            if r.width >= 20 and r.height >= 10:
                immagini.append(r)
    except Exception:
        return []
    if not immagini:
        return []

    zoom = dpi / 72
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    img = Image.open(BytesIO(pix.tobytes("png")))
    parole = [{
        "text": e["text"], "conf": 100,
        "x": e["rect"].x0 * zoom, "y": e["rect"].y0 * zoom,
        "w": e["rect"].width * zoom, "h": e["rect"].height * zoom,
    } for e in entries]

    aree = []
    for x0, y0, x1, y1 in detect_handwriting_regions(img, parole, dpi):
        area = fitz.Rect(x0 / zoom, y0 / zoom, x1 / zoom, y1 / zoom)
        for im in immagini:
            sovrapp = area & im
            if not sovrapp.is_empty and sovrapp.width > 2 and sovrapp.height > 2:
                aree.append(sovrapp)
    return aree


def apply_text_redactions(page, analysis, custom_terms, known_person_tokens,
                          log, page_num, redaction_mode="blackout",
                          assigner=None, known_org_tokens=None,
                          redact_handwriting=False):
    """
    Applica le redazioni a una pagina testuale usando le coordinate.

    redaction_mode:
      - "blackout": rettangoli neri (default storico)
      - "codes": pseudonimizzazione — il testo è sostituito dal codice
        univoco assegnato da `assigner` (CodeAssigner)
    """
    full_text = analysis["full_text"]
    entries = analysis["entries"]
    use_codes = redaction_mode == "codes" and assigner is not None
    redacted_word_idx = set()
    piano = []   # coperture da applicare in due passate (C1)

    def _log(tipo, testo, confidenza, code, indici=()):
        row = {
            "Pagina": page_num,
            "Tipo": tipo,
            "Testo": testo,
            "Confidenza": confidenza,
            "Metodo": "OCR" if any(entries[i].get("ocr") for i in indici) else "Testo",
        }
        if use_codes:
            row["Codice"] = code
        log.append(row)

    # Ogni parola riceve UNA sola redazione (in modalità codici i label
    # non devono mai accavallarsi). Ordine di priorità:
    #   1. termini personalizzati (scelta esplicita dell'utente → codice
    #      TERM coerente in tutto il documento)
    #   2. entità deterministiche (CF, IBAN, ...)
    #   3. entità NER
    #   4. propagazione nomi

    # 1. Termini personalizzati: match per PAROLE INTERE
    for term in custom_terms:
        term = term.strip()
        if not term:
            continue
        for match_indexes in find_custom_term_matches(term, entries):
            word_hits = [(i, entries[i]["rect"]) for i in match_indexes]
            code = assigner.assign("TERMINE PERSONALIZZATO", term) if use_codes else None
            add_redaction_for_hits(page, entries, word_hits, redaction_mode, code, piano)
            redacted_word_idx.update(match_indexes)
            _log("TERMINE PERSONALIZZATO", term, "100%", code, match_indexes)

    # 2-3. Entità rilevate dall'analisi (solo l'occorrenza alle sue coordinate)
    pattern_results = [r for r in analysis["results"]
                       if r.entity_type not in NER_ENTITY_TYPES]
    ner_results = [r for r in analysis["results"]
                   if r.entity_type in NER_ENTITY_TYPES]
    ordered_results = (
        sorted(pattern_results, key=lambda r: r.start)
        + sorted(ner_results, key=lambda r: r.start)
    )

    for result in ordered_results:
        found_text = full_text[result.start:result.end].strip()
        if not found_text:
            continue
        word_hits = rects_for_span(entries, result.start, result.end)
        # scarta le parole già redatte da un'entità precedente
        word_hits = [(i, r) for i, r in word_hits if i not in redacted_word_idx]
        if not word_hits:
            continue
        # se di un'entità NER resta solo un residuo non sostanziale
        # (es. "(C.F." dopo che il codice fiscale è già stato redatto), salta
        remaining_text = " ".join(entries[i]["text"] for i, _r in word_hits)
        if (result.entity_type in NER_ENTITY_TYPES
                and is_false_positive(result.entity_type, remaining_text)
                and not (len(found_text.split()) == 2
                         and _is_name_remainder(remaining_text))):
            continue
        code = assigner.assign(result.entity_type, found_text) if use_codes else None
        add_redaction_for_hits(page, entries, word_hits, redaction_mode, code, piano)
        redacted_word_idx.update(idx for idx, _r in word_hits)
        _log(result.entity_type, found_text, f"{result.score:.0%}", code, (i for i, _ in word_hits))

    # 4. R-04/R-14: propagazione di nomi e società rilevati altrove
    #    (solo parole intere con iniziale maiuscola, mai sottostringhe)
    known_org_tokens = known_org_tokens or set()
    for idx, entry in enumerate(entries):
        if idx in redacted_word_idx:
            continue
        prop_type = propagation_type(entry["text"], known_person_tokens, known_org_tokens)
        if prop_type is None:
            continue
        # R-15: nel log/tabella niente punteggiatura appiccicata ("Sartori," → "Sartori")
        display = entry["text"].strip(_TOKEN_PUNCT)
        code = assigner.assign(prop_type, display) if use_codes else None
        add_redaction_for_hits(
            page, entries, [(idx, entry["rect"])], redaction_mode, code, piano
        )
        redacted_word_idx.add(idx)
        _log(prop_type, display, "—", code, (idx,))

    # Parole dei riquadri immagine lette male ma con la forma di un dato
    # (vedi apply_scanned_redactions, passo 5).
    for w in analysis.get("incerte", []):
        piano.append({"rect": w["rect"], "fill": (0, 0, 0), "tutto": True})
        _log(TIPO_LETTURA_INCERTA, w["text"], f"{w['conf']:.0f}%", None)
        log[-1]["Metodo"] = "OCR"

    # 5. R-23: firme incollate come immagine nei PDF digitali. Sempre
    #    rettangolo nero, anche in pseudonimizzazione (come sulle
    #    scansioni: una firma non ha un testo da accoppiare a un codice).
    if redact_handwriting:
        for area in detect_handwriting_on_text_page(page, entries):
            piano.append({"rect": area, "fill": (0, 0, 0), "tutto": True})
            _log("FIRMA / SCRITTA A MANO", "(immagine)", "—", None)

    apply_redaction_plan(page, piano)


# ============================================================
# FIRME E SCRITTE A MANO (R-20)
# ============================================================
# Una firma autografa è un'immagine, non testo: Tesseract non legge
# il corsivo e quindi nessuna entità viene mai rilevata lì. In un
# rogito o in un piano di ammortamento le firme in calce rivelano
# però esattamente i nomi che il resto del documento ha oscurato.
#
# Niente modelli: si lavora sui pixel. L'inchiostro manoscritto ha
# tre caratteristiche che lo separano dalla stampa:
#   1. forma componenti connesse GRANDI (una firma è un tratto solo,
#      una lettera stampata no);
#   2. è RADO — il tratto riempie poco del proprio rettangolo, al
#      contrario di un blocco nero pieno o di un logo;
#   3. non è coperto da parole OCR affidabili.
# Le componenti superstiti vengono raggruppate per vicinanza, così
# una firma spezzata in dieci tratti diventa un'area sola.
#
# È un'euristica, perciò l'opzione è DISATTIVATA di default e
# l'interfaccia lo dice: oscura anche timbri e annotazioni a mano.

_HW_SCALE = 6              # analisi a 1/6 della risoluzione di render
_HW_DARK = 160             # soglia di binarizzazione (0-255)
_HW_MIN_W_PT = 5.0         # componente più stretta: rumore o lettera
_HW_MIN_H_PT = 3.5
_HW_MAX_FILL = 0.80        # oltre: blocco pieno (logo, barra, foto)
_HW_OCR_COVER = 0.45       # oltre: la componente è testo stampato
_HW_OCR_CONF = 30          # confidenza minima perché una parola "copra" l'area
_HW_MERGE_PT = 14.0        # distanza di raggruppamento
_HW_CLUSTER_MIN_W_PT = 25.0
_HW_CLUSTER_MIN_H_PT = 9.0
_HW_CLUSTER_MAX_FILL = 0.45   # un'area densa è stampa o grafica, non un tratto
_HW_CLUSTER_MIN_INK = 0.012   # sotto: due granelli di sporco della scansione
_HW_PAD_PT = 3.0
# R-21: "parole" OCR con proporzioni impossibili per un testo stampato
_HW_OCR_MAX_H = 3.5        # altezza oltre 3,5 volte quella tipica della pagina
_HW_OCR_MAX_PASSO = 3.5    # larghezza per carattere oltre 3,5 volte la tipica
_HW_OCR_MAX_H_PT = 28.0    # tetto assoluto, se le parole sono troppo poche per una media
_HW_OCR_MAX_PASSO_PT = 20.0
# R-21: righe di tabelle e cornici
_HW_LINEA_PIENA = 0.7      # riga o colonna coperta d'inchiostro per oltre il 70%
_HW_QUOTA_LINEE = 0.5      # componente fatta per metà o più di linee dritte
_HW_LINEA_MIN_PT = 60.0    # R-24: righe dritte più lunghe di così vanno tolte


def _connected_components(mask):
    """
    Componenti connesse (8-vicini) di una maschera booleana HxW.
    Union-find sulle sequenze di pixel accesi di ogni riga: le
    sequenze sono poche migliaia, i pixel milioni.
    Ritorna una lista di [x0, y0, x1, y1, pixel_accesi].
    """
    import numpy as np

    parent = []

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    runs = []
    prev = []
    for y in range(mask.shape[0]):
        row = mask[y]
        if not row.any():
            prev = []
            continue
        delta = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        cur = []
        for s, e in zip(np.flatnonzero(delta == 1), np.flatnonzero(delta == -1)):
            s, e = int(s), int(e)
            rid = len(parent)
            parent.append(rid)
            runs.append((y, s, e, rid))
            cur.append((s, e, rid))
            for ps, pe, pid in prev:
                if ps <= e and pe >= s:      # 8-connessione
                    union(rid, pid)
        prev = cur

    boxes = {}
    for y, s, e, rid in runs:
        root = find(rid)
        box = boxes.get(root)
        if box is None:
            boxes[root] = [s, y, e, y + 1, e - s]
        else:
            box[0] = min(box[0], s)
            box[1] = min(box[1], y)
            box[2] = max(box[2], e)
            box[3] = max(box[3], y + 1)
            box[4] += e - s
    return list(boxes.values())


def _overlap_area(a, b):
    """Area di sovrapposizione fra due rettangoli (x0, y0, x1, y1)."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


def _merge_nearby(boxes, gap):
    """Fonde i rettangoli che distano meno di `gap` su entrambi gli assi."""
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        out = []
        for box in boxes:
            for other in out:
                near_x = box[0] - gap <= other[2] and other[0] - gap <= box[2]
                near_y = box[1] - gap <= other[3] and other[1] - gap <= box[3]
                if near_x and near_y:
                    other[0] = min(other[0], box[0])
                    other[1] = min(other[1], box[1])
                    other[2] = max(other[2], box[2])
                    other[3] = max(other[3], box[3])
                    other[4] += box[4]
                    changed = True
                    break
            else:
                out.append(box)
        boxes = out
    return boxes


def _parole_stampate(words, px):
    """
    R-21: le parole OCR che provano davvero la presenza di stampa.

    Sopra una firma Tesseract a volte "legge" parole inventate ("ANTON",
    "O") con confidenza 50-60%, in riquadri alti quanto quattro righe o
    larghi mezza pagina per una lettera sola. Prese per buone, coprivano
    la firma e il rilevatore la scambiava per testo stampato. Si scartano
    le parole con proporzioni impossibili per un testo stampato, rispetto
    alla misura tipica della pagina (o a un tetto assoluto se le parole
    sono troppo poche per una media).
    """
    parole = [w for w in (words or [])
              if w.get("conf", 100) >= _HW_OCR_CONF and w.get("text", "").strip()]
    if not parole:
        return []

    def passo(w):
        return w["w"] / max(1, len(w["text"].strip()))

    if len(parole) >= 5:
        # Misura relativa: la stampa della pagina fa da riferimento, così
        # anche un documento a caratteri grandi resta coerente.
        alt = sorted(w["h"] for w in parole)
        pas = sorted(passo(w) for w in parole)
        max_h = _HW_OCR_MAX_H * alt[len(alt) // 2]
        max_passo = _HW_OCR_MAX_PASSO * pas[len(pas) // 2]
    else:
        # Troppo poche parole per una media (per esempio una pagina con
        # le sole firme): tetto assoluto in punti tipografici.
        max_h = _HW_OCR_MAX_H_PT * px
        max_passo = _HW_OCR_MAX_PASSO_PT * px
    return [w for w in parole if w["h"] <= max_h and passo(w) <= max_passo]


def _rimuovi_righe(mask, min_len):
    """
    R-24: cancella dalla maschera le righe dritte lunghe, orizzontali e
    verticali (linee prestampate di moduli, cornici, tabelle).

    Su una cartolina di ritorno l'indirizzo scritto a mano poggia sulle
    righe prestampate ("Destinatario ____", "Via ____"): tratto e riga
    formavano un pezzo unico, scartato come cornice, e l'indirizzo
    restava visibile. Tolte le righe, resta l'inchiostro a mano.
    """
    import numpy as np

    def togli(m):
        out = m.copy()
        for r in range(m.shape[0]):
            riga = m[r]
            if not riga.any():
                continue
            d = np.diff(np.concatenate(([0], riga.view(np.int8), [0])))
            for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
                if e - s >= min_len:
                    out[r, s:e] = False
        return out

    return togli(togli(mask).T).T


def _quota_linee(mask, x0, y0, x1, y1, ink):
    """
    R-21: quanta parte dell'inchiostro della componente sta in linee
    dritte (orizzontali o verticali). Cornici e griglie di tabelle sono
    fatte quasi solo di linee; una firma quasi mai. Le righe si guardano
    con una tolleranza di un pixel sopra e sotto, per reggere una
    scansione leggermente storta.
    """
    import numpy as np

    sub = mask[y0:y1, x0:x1]
    h, w = sub.shape
    if h < 3 or w < 3 or ink <= 0:
        return 0.0
    righe = sub[:-2] | sub[1:-1] | sub[2:]
    colonne = sub[:, :-2] | sub[:, 1:-1] | sub[:, 2:]

    def linee(piene):
        # La tolleranza fa risultare "piena" la stessa linea su tre righe
        # vicine: si contano i gruppi di righe consecutive, non le righe,
        # altrimenti lo svolazzo sotto una firma conterebbe tre volte.
        piene = np.asarray(piene, dtype=np.int8)
        return int(np.count_nonzero(np.diff(np.concatenate(([0], piene))) == 1))

    n_r = linee(righe.mean(axis=1) > _HW_LINEA_PIENA)
    n_c = linee(colonne.mean(axis=0) > _HW_LINEA_PIENA)
    return min(1.0, (n_r * w + n_c * h) / float(ink))


def detect_handwriting_regions(img, words, dpi):
    """
    Aree della pagina occupate da inchiostro manoscritto (firme,
    sigle, timbri, annotazioni a margine).

    img:   immagine della pagina come renderizzata per l'OCR
    words: parole OCR con le loro coordinate, nella stessa scala
    dpi:   risoluzione di render, per ragionare in punti tipografici

    Ritorna una lista di rettangoli (x0, y0, x1, y1) in pixel.
    """
    try:
        import numpy as np
    except ImportError:          # numpy arriva con spaCy, ma non diamolo per scontato
        return []

    px = dpi / 72.0              # pixel per punto tipografico
    scale = max(1, int(_HW_SCALE))

    # Riduzione prendendo il pixel PIÙ SCURO di ogni blocco, non la
    # media: una firma a penna biro è un tratto sottile e una media
    # bilineare la sbiadisce fino a farla sparire sotto la soglia.
    gray = np.asarray(img.convert("L"))
    h = (gray.shape[0] // scale) * scale
    w = (gray.shape[1] // scale) * scale
    if h == 0 or w == 0:
        return []
    mask = gray[:h, :w].reshape(
        h // scale, scale, w // scale, scale
    ).min(axis=(1, 3)) < _HW_DARK
    mask = _rimuovi_righe(mask, max(8, int(_HW_LINEA_MIN_PT * px / scale)))
    if not mask.any():
        return []

    sh, sw = mask.shape
    # Parole lette dall'OCR, nella scala ridotta: tutto ciò che vi
    # ricade dentro è testo stampato, già coperto dalle entità.
    # La soglia è bassa di proposito — anche una parola letta male è
    # pur sempre la prova che lì c'è stampa, non inchiostro a mano.
    ocr_boxes = [
        (w["x"] / scale, w["y"] / scale,
         (w["x"] + w["w"]) / scale, (w["y"] + w["h"]) / scale)
        for w in _parole_stampate(words, px)
    ]

    min_w = _HW_MIN_W_PT * px / scale
    min_h = _HW_MIN_H_PT * px / scale

    candidates = []
    for x0, y0, x1, y1, ink in _connected_components(mask):
        w, h = x1 - x0, y1 - y0
        if w < min_w or h < min_h:
            continue                                   # lettera stampata o rumore
        if w >= sw * 0.9 and h >= sh * 0.9:
            continue                                   # bordo/cornice della scansione
        if ink / float(w * h) > _HW_MAX_FILL:
            continue                                   # blocco pieno, non un tratto
        if _quota_linee(mask, x0, y0, x1, y1, ink) >= _HW_QUOTA_LINEE:
            continue                                   # cornice o griglia di tabella
        box = (x0, y0, x1, y1)
        covered = sum(_overlap_area(box, o) for o in ocr_boxes)
        if covered / float(w * h) > _HW_OCR_COVER:
            continue                                   # è testo stampato
        candidates.append([x0, y0, x1, y1, ink])

    if not candidates:
        return []

    regions = []
    min_cw = _HW_CLUSTER_MIN_W_PT * px / scale
    min_ch = _HW_CLUSTER_MIN_H_PT * px / scale
    pad = _HW_PAD_PT * px / scale
    for x0, y0, x1, y1, ink in _merge_nearby(candidates, _HW_MERGE_PT * px / scale):
        if (x1 - x0) < min_cw or (y1 - y0) < min_ch:
            continue
        density = ink / float((x1 - x0) * (y1 - y0))
        if density > _HW_CLUSTER_MAX_FILL or density < _HW_CLUSTER_MIN_INK:
            continue
        regions.append((
            max(0, int((x0 - pad) * scale)),
            max(0, int((y0 - pad) * scale)),
            min(img.width, int((x1 + pad) * scale)),
            min(img.height, int((y1 + pad) * scale)),
        ))
    return regions


# ============================================================
# REDAZIONE PAGINA SCANSIONATA (OCR)
# ============================================================
# Come per le pagine testuali, il lavoro è diviso in due fasi:
#   analyze_scanned_page()      → OCR + riconoscimento entità
#   apply_scanned_redactions()  → disegno dei rettangoli
#
# R-19: la separazione non è estetica. Prima le pagine OCR venivano
# analizzate e redatte in un colpo solo, nella seconda passata: non
# contribuivano quindi alla propagazione dei nomi a livello di
# documento (R-04). In un PDF interamente scansionato — una scansione
# notarile, il caso tipico — NESSUNA pagina alimentava quel set e la
# propagazione era di fatto spenta: un nome letto correttamente a
# pagina 2 non veniva oscurato a pagina 27, dove compariva in
# maiuscolo e il NER statistico non lo riconosceva.


def _leggi_ocr(img, lang, config):
    ocr_data = pytesseract.image_to_data(
        img, lang=lang, config=config, output_type=pytesseract.Output.DICT, timeout=45,
    )
    parole = []
    for i in range(len(ocr_data["text"])):
        word = ocr_data["text"][i].strip()
        if not word:
            continue
        try:
            conf = float(ocr_data["conf"][i])
        except (ValueError, TypeError):
            conf = 0
        x, y, w, h = (ocr_data[chiave][i] for chiave in ("left", "top", "width", "height"))
        if w > 0 and h > 0:
            parole.append({"text": word, "conf": conf, "box": fitz.Rect(x, y, x + w, y + h),
                           "line": tuple(ocr_data[k][i] for k in ("block_num", "par_num", "line_num"))})
    return parole


def _angolo_ocr(img):
    """Cerca una piccola inclinazione tramite il profilo orizzontale dell'inchiostro."""
    import numpy as np

    ridotta = img.copy()
    ridotta.thumbnail((600, 600))
    ridotta = ImageOps.autocontrast(ridotta)
    if np.count_nonzero(np.asarray(ridotta) < 160) < 80:
        return 0

    def punteggio(angolo):
        ruotata = ridotta.rotate(angolo, resample=Image.Resampling.BILINEAR, fillcolor=255)
        righe = (np.asarray(ruotata) < 160).sum(axis=1)
        return np.square(righe).sum()

    base = punteggio(0)
    migliore = max(range(-12, 13, 3), key=punteggio)
    migliore = max(range(migliore - 1, migliore + 2), key=punteggio)
    return migliore if punteggio(migliore) > 1.15 * base else 0


def _rileggi_numero(img, parola, lang, dpi):
    """Seconda lettura di un frammento numerico debole e della sua posizione."""
    box = parola["box"]
    bordo = max(4, math.ceil(box.height / 4))
    zona = fitz.Rect(box.x0 - bordo, box.y0 - bordo, box.x1 + bordo, box.y1 + bordo).irect
    zoom = 2
    ritaglio = img.crop((max(0, zona.x0), max(0, zona.y0),
                        min(img.width, zona.x1), min(img.height, zona.y1)))
    ritaglio = ImageOps.expand(ImageOps.autocontrast(ritaglio), border=8, fill=255)
    ritaglio = ritaglio.resize((ritaglio.width * zoom, ritaglio.height * zoom), Image.Resampling.BICUBIC)
    try:
        seconda = _leggi_ocr(ritaglio, lang, f"--psm 7 --dpi {min(600, dpi * zoom)}")
    except RuntimeError:
        return False
    if len(seconda) != 1 or seconda[0]["conf"] < 65:
        return False
    nuova = seconda[0]["text"]
    concorde = nuova.casefold() == parola["text"].casefold()
    if any(c.isdigit() for c in nuova):
        parola.update(text=nuova, conf=seconda[0]["conf"])
    return concorde


def _spiana_fondo(img):
    """Toglie ombre e luce non uniforme: divide la pagina per il suo sfondo."""
    import numpy as np
    from PIL import ImageFilter

    piccola = img.copy()
    piccola.thumbnail((400, 400))
    # Il massimo locale cancella i tratti dei caratteri e lascia la carta.
    fondo = piccola.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(6))
    fondo = fondo.resize(img.size, Image.Resampling.BILINEAR)
    pagina = np.asarray(img, dtype=np.float32)
    sfondo = np.maximum(np.asarray(fondo, dtype=np.float32), 1)
    return Image.fromarray(np.clip(pagina / sfondo * 255, 0, 255).astype(np.uint8))


def _ripulisci_scansione(img):
    """Immagine per la seconda lettura: fondo uniforme e puntini isolati rimossi."""
    from PIL import ImageFilter

    return _spiana_fondo(img).filter(ImageFilter.MedianFilter(3))


def _soglia_otsu(grigi):
    """Soglia che separa inchiostro e carta (Otsu), o None se non c'è contrasto."""
    import numpy as np

    conteggi = np.bincount(grigi.ravel(), minlength=256).astype(np.float64)
    livelli = np.arange(256)
    peso = np.cumsum(conteggi)
    somma = np.cumsum(conteggi * livelli)
    with np.errstate(divide="ignore", invalid="ignore"):
        media_scura = somma / peso
        media_chiara = (somma[-1] - somma) / (peso[-1] - peso)
        separazione = peso * (peso[-1] - peso) * (media_scura - media_chiara) ** 2
    if not np.isfinite(separazione).any():
        return None
    soglia = int(np.nanargmax(separazione))
    if media_chiara[soglia] - media_scura[soglia] < 40:
        return None
    return soglia


def _allarga(maschera, raggio, asse):
    """Dilatazione di una maschera booleana lungo un asse (finestra 2*raggio+1)."""
    import numpy as np

    bordo = [(0, 0), (0, 0)]
    bordo[asse] = (raggio + 1, raggio)
    somme = np.cumsum(np.pad(maschera, bordo), axis=asse, dtype=np.int32)
    finestra = 2 * raggio + 1
    if asse == 0:
        return (somme[finestra:] - somme[:-finestra]) > 0
    return (somme[:, finestra:] - somme[:, :-finestra]) > 0


def _stringi(maschera, raggio, asse):
    """Erosione lungo un asse: il contrario della dilatazione dello sfondo."""
    return ~_allarga(~maschera, raggio, asse)


def _senza_righe(img, dpi):
    """
    Toglie le righe orizzontali, anche puntinate, su cui è battuto il testo
    dei moduli. Sopra una riga di puntini l'OCR vede una fila di punti e
    salta il nome o la data che la attraversano.

    Si chiudono i piccoli spazi in orizzontale (i puntini diventano una
    linea), si tengono solo le strutture lunghe almeno 4 cm circa e
    sottili (una riga di testo chiusa è alta come le lettere e resta), e
    si cancella il loro inchiostro. Il resto dell'immagine non cambia.
    """
    import numpy as np

    grigi = np.asarray(_spiana_fondo(img))
    soglia = _soglia_otsu(grigi)
    if soglia is None:
        return img
    inchiostro = grigi <= soglia
    giunta = max(2, round(dpi / 30))        # spazio fra i puntini di una riga
    lunga = max(20, round(dpi * 0.8))       # mezza lunghezza minima di una riga
    spessa = max(2, round(dpi / 50))        # mezza altezza oltre la quale è testo
    chiusa = _stringi(_allarga(inchiostro, giunta, 1), giunta, 1)
    righe = _allarga(_stringi(chiusa, lunga, 1), lunga, 1)
    grosse = _allarga(_stringi(righe, spessa, 0), spessa, 0)
    da_togliere = _allarga(righe & ~grosse, 2, 0) & inchiostro
    if not da_togliere.any():
        return img
    pulita = grigi.copy()
    pulita[da_togliere] = 255
    return Image.fromarray(pulita)


def _aghi_uniti(img):
    """
    Stampe ad aghi: ogni lettera è fatta di puntini staccati che l'OCR non
    riconosce. A metà risoluzione i puntini vicini si fondono in tratti
    pieni; la soglia toglie poi il fondo (anche un logo ripetuto chiaro).
    """
    import numpy as np

    piccola = _spiana_fondo(img).resize((max(1, img.width // 2), max(1, img.height // 2)),
                                        Image.Resampling.BOX)
    grigi = np.asarray(piccola)
    soglia = _soglia_otsu(grigi)
    if soglia is None:
        return piccola
    return Image.fromarray(np.where(grigi <= soglia, 0, 255).astype(np.uint8))


_NL_DPI = 100               # risoluzione di lavoro del controllo
_NL_MAX_SEQUENZE = 40000    # oltre: pagina troppo sporca per distinguere il testo
_NL_PAROLA = 2.0            # larghezza minima di un frammento, in altezze di riga
_NL_TOTALE = 8.0            # larghezza complessiva oltre la quale si segnala


def _testo_non_letto(img, parole, dpi):
    """
    Cerca testo stampato che l'OCR non ha restituito.

    Una lettura parziale non lascia tracce nei punteggi: su una pagina
    con un'ombra laterale Tesseract legge bene la metà chiara e ignora
    l'altra, e le parole lette hanno tutte buona confidenza. Qui si
    guarda l'immagine: l'inchiostro fuori dai riquadri delle parole
    lette, se ha la forma di righe di testo (alto come le parole lette,
    largo almeno come una parola), è testo rimasto fuori dall'analisi.

    Ritorna rettangoli nel sistema di coordinate di `img`. Linee, bordi
    di tabella, puntini e macchie grandi (foto, firme, loghi) non hanno
    quella forma e non vengono segnalati.
    """
    import numpy as np

    if not parole:
        return []        # pagina senza parole: è già segnalata come tale
    scala = min(1.0, _NL_DPI / dpi)
    larghezza, altezza = max(1, round(img.width * scala)), max(1, round(img.height * scala))
    grigi = np.asarray(_spiana_fondo(img.resize((larghezza, altezza), Image.Resampling.BILINEAR)))
    # Soglia di Otsu sulla pagina a fondo uniforme: separa inchiostro e carta
    # anche quando l'inchiostro è sbiadito.
    conteggi = np.bincount(grigi.ravel(), minlength=256).astype(np.float64)
    livelli = np.arange(256)
    peso = np.cumsum(conteggi)
    somma = np.cumsum(conteggi * livelli)
    with np.errstate(divide="ignore", invalid="ignore"):
        media_scura = somma / peso
        media_chiara = (somma[-1] - somma) / (peso[-1] - peso)
        separazione = peso * (peso[-1] - peso) * (media_scura - media_chiara) ** 2
    soglia = int(np.nanargmax(separazione))
    if media_chiara[soglia] - media_scura[soglia] < 40:
        return []        # nessun contrasto: pagina vuota o uniforme
    inchiostro = grigi <= soglia
    if inchiostro.mean() > 0.35:
        return []        # pagina in gran parte scura: non è testo su carta

    scatole = [p["box"] for p in parole if p["box"].width > 0 and p["box"].height > 0]
    # Su una pagina girata di 90 gradi le righe sono verticali: si lavora
    # sulla trasposta, così il resto del controllo vede sempre righe orizzontali.
    lunghe = [b for b in scatole if max(b.width, b.height) >= 2 * min(b.width, b.height)]
    verticale = bool(lunghe) and sum(b.height > b.width for b in lunghe) > len(lunghe) / 2
    letta = np.zeros_like(inchiostro)
    spessori = []
    for b in scatole:
        spessore = (b.width if verticale else b.height) * scala
        spessori.append(spessore)
        margine = max(2, 0.4 * spessore)
        letta[max(0, int(b.y0 * scala - margine)): int(b.y1 * scala + margine) + 1,
              max(0, int(b.x0 * scala - margine)): int(b.x1 * scala + margine) + 1] = True
    resto = inchiostro & ~letta
    if verticale:
        resto = resto.T
    riga = min(40.0, max(6.0, float(np.median(spessori))))

    # Unisce in orizzontale i caratteri vicini: ogni parola diventa una macchia.
    unito = resto.copy()
    for passo in range(1, max(2, round(0.7 * riga)) + 1):
        unito[:, passo:] |= resto[:, :-passo]
        unito[:, :-passo] |= resto[:, passo:]
    sequenze = np.count_nonzero(unito[:, 1:] & ~unito[:, :-1]) + np.count_nonzero(unito[:, 0])
    if sequenze > _NL_MAX_SEQUENZE:
        return [fitz.Rect(0, 0, img.width, img.height)]   # troppo sporca: tutta da verificare

    frammenti = []
    for x0, y0, x1, y1, pixel in _connected_components(unito):
        larga, alta = x1 - x0, y1 - y0
        if (0.45 * riga <= alta <= 2.5 * riga and larga >= _NL_PAROLA * riga
                and pixel >= 0.25 * larga * alta):
            frammenti.append((x0, y0, x1, y1))
    if sum(x1 - x0 for x0, _, x1, _ in frammenti) < _NL_TOTALE * riga:
        return []
    if verticale:
        frammenti = [(y0, x0, y1, x1) for x0, y0, x1, y1 in frammenti]
    return [fitz.Rect(x0 / scala, y0 / scala, x1 / scala, y1 / scala) for x0, y0, x1, y1 in frammenti]


_QUOTA_BUONE_MIN = 0.5      # sotto: lettura debole (stampa ad aghi, pagina rimpicciolita)


def _parole_buone(parole):
    """Parole lette con sicurezza: almeno due caratteri alfanumerici e confidenza >= 70."""
    return [p for p in parole if p["conf"] >= 70 and sum(c.isalnum() for c in p["text"]) >= 2]


def _lettura_debole(parole):
    """
    Su una stampa ad aghi o una pagina rimpicciolita l'OCR non lascia
    inchiostro "non letto": restituisce parole sbagliate, o migliaia di
    frammenti di rumore che coprono tutta la pagina. Lo si riconosce dalla
    quota di parole lette con sicurezza: sulle pagine leggibili è sopra il
    70%, su queste sotto il 40%.
    """
    return bool(parole) and len(_parole_buone(parole)) < _QUOTA_BUONE_MIN * len(parole)


def _migliore_lettura(prima, riletture, dpi, riferimento=None, anche_se_debole=False):
    """
    `prima` è (parole, zone dubbie, immagine letta, ...). Se sull'immagine
    resta testo non letto si provano, una alla volta e finché ne resta,
    le `riletture` (funzioni senza argomenti che leggono un'immagine
    ripulita in modo diverso); si tiene per intero la lettura che lascia
    meno testo fuori (mai un misto: l'ordine delle parole serve al
    riconoscimento dei nomi) e ciò che resta non letto finisce tra le
    zone da verificare. Senza testo non letto la prima lettura resta
    com'è.

    Il testo non letto si misura su `riferimento(lettura)`, l'immagine
    originale nella posizione di quella lettura: una pulizia che cancella
    inchiostro (le righe dei moduli) non deve sembrare migliore solo
    perché ha cancellato anche del testo.

    Con `anche_se_debole` si riprova anche quando non resta inchiostro
    fuori ma la lettura è debole (_lettura_debole); a parità di testo non
    letto vince la lettura con più caratteri letti con sicurezza.
    """
    def estensione(zone):
        return sum(z.width * z.height for z in zone)

    def caratteri_buoni(lettura):
        return sum(sum(c.isalnum() for c in p["text"]) for p in _parole_buone(lettura[0]))

    def migliore(seconda, resto):
        if estensione(resto) != estensione(non_letto):
            return estensione(resto) < estensione(non_letto)
        return caratteri_buoni(seconda) > caratteri_buoni(prima)

    def da_rileggere(lettura, resto):
        return bool(resto) or (anche_se_debole and _lettura_debole(lettura[0]))

    immagine = riferimento or (lambda lettura: lettura[2])
    non_letto = _testo_non_letto(immagine(prima), prima[0], dpi)
    for rileggi in riletture:
        if not da_rileggere(prima, non_letto):
            break
        try:
            seconda = rileggi()
        except RuntimeError:
            continue             # resta la lettura migliore finora, con le sue zone
        if seconda is None or not seconda[0]:
            continue
        resto = _testo_non_letto(immagine(seconda), seconda[0], dpi)
        if migliore(seconda, resto):
            prima, non_letto = seconda, resto
    return (prima[0], list(prima[1]) + non_letto, *prima[2:])


def _ocr_scansioni(img, dpi, lang, ritaglio):
    lettura = _lettura_scansione(img, dpi, lang, ritaglio)
    if not ritaglio:
        def originale(lettura):
            return (img.rotate(lettura[3], resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
                    if lettura[3] else img)

        def aghi():
            # lettura a metà risoluzione, coordinate riportate alla pagina
            parole, zone, _, angolo = _lettura_scansione(_aghi_uniti(img), max(70, dpi // 2), lang, ritaglio)
            doppio = fitz.Matrix(2, 2)
            for parola in parole:
                parola["box"] = parola["box"] * doppio
            return parole, [z * doppio for z in zone], None, angolo

        # L'inclinazione si ristima su ogni immagine ripulita: con un'ombra
        # il profilo dell'inchiostro non la vede.
        lettura = _migliore_lettura(lettura, [
            lambda: _lettura_scansione(_ripulisci_scansione(img), dpi, lang, ritaglio),
            lambda: _lettura_scansione(_senza_righe(img, dpi), dpi, lang, ritaglio),
            aghi,
        ], dpi, riferimento=originale, anche_se_debole=True)
        lettura = (*lettura[:2], originale(lettura), lettura[3])
    parole, zone, preparata, angolo = lettura
    return parole, zone, preparata.size, angolo


def _lettura_scansione(img, dpi, lang, ritaglio):
    angolo = _angolo_ocr(img)
    preparata = (img.rotate(angolo, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
                 if angolo else img)
    psm = 11 if ritaglio else 1  # testo sparso nei riquadri, orientamento automatico sulla pagina
    parole = _leggi_ocr(preparata, lang, f"--psm {psm} --dpi {dpi}")
    dubbie = sum(p["conf"] <= 30 for p in parole)
    if not parole or dubbie >= max(2, len(parole) / 5):
        try:
            alternativa = _leggi_ocr(ImageOps.autocontrast(preparata), lang,
                                      f"--psm {6 if ritaglio else 12} --dpi {dpi}")

            def qualita(letta):
                return sum(max(0, p["conf"] - 30) for p in letta if any(c.isalnum() for c in p["text"]))

            if qualita(alternativa) > qualita(parole):
                parole = alternativa
        except RuntimeError:
            pass  # resta la prima lettura con i relativi avvisi

    numeri_dubbi = [p for p in parole if p["conf"] < 55 and any(c.isdigit() for c in p["text"])]
    zone = []
    for indice, parola in enumerate(numeri_dubbi):
        if indice >= 6 or not _rileggi_numero(preparata, parola, lang, dpi):
            zone.append(parola["box"])
    zone.extend(p["box"] for p in parole if p["conf"] <= 30
                and sum(c.isalnum() for c in p["text"]) >= 3)
    return parole, zone, preparata, angolo


def _zona_ocr(rect, pagina):
    """Indica la zona visibile nel PDF senza riportare testo riconosciuto."""
    x = (rect.tl.x + rect.br.x) / 2 - pagina.x0
    y = (rect.tl.y + rect.br.y) / 2 - pagina.y0
    riga = ("alto", "centro", "basso")[max(0, min(2, int(3 * y / pagina.height)))]
    colonna = ("sinistra", "centro", "destra")[max(0, min(2, int(3 * x / pagina.width)))]
    return f"{riga} / {colonna}"


TIPO_LETTURA_INCERTA = "LETTURA OCR INCERTA (coperta per prudenza)"


def sembra_un_dato(testo):
    """
    Parola letta male che potrebbe essere un dato personale: contiene
    almeno due cifre (pezzi di IBAN, codici, date, numeri di conto)
    oppure ha la forma di un nome (almeno tre lettere, la prima
    maiuscola, quasi solo lettere). Serve per le parole che l'OCR
    restituisce con confidenza troppo bassa per riconoscerle: se ne
    conosce la posizione ma non il testo esatto.
    """
    pulito = testo.strip(_TOKEN_PUNCT + "|‘’“”«»")
    if sum(c.isdigit() for c in pulito) >= 2:
        return True
    lettere = sum(c.isalpha() for c in pulito)
    return (lettere >= 3 and pulito[:1].isupper()
            and lettere >= 0.8 * len(pulito))


_INCERTA_MAX_H = 2.5       # altezza oltre 2,5 volte quella tipica: timbro, logo, bordo
_INCERTA_MAX_PASSO = 3.5   # larghezza per carattere oltre 3,5 volte la tipica


def _solo_forma_di_testo(incerte, parole):
    """
    Tiene le parole incerte con le proporzioni di una riga di testo. Su
    scansioni vere l'OCR restituisce come "parole" incerte anche timbri,
    loghi e bordi di tabella: alti molte righe o larghi molto più dei
    caratteri che dichiarano. Non sono dati, e annerirli toglie leggibilità
    alla pagina (R-21, stesso principio). Senza parole affidabili per un
    confronto si tengono tutte.
    """
    if len(parole) < 5:
        return incerte
    altezza = statistics.median(p["h"] for p in parole)
    passo = statistics.median(p["w"] / max(1, len(p["text"])) for p in parole)
    return [p for p in incerte
            if p["h"] <= _INCERTA_MAX_H * altezza
            and p["w"] / max(1, len(p["text"])) <= _INCERTA_MAX_PASSO * passo]


def _ocr_page_words(src_page, dpi, lang, page_num, ui, *, profilo=False, area=None):
    """Riporta le coordinate dell'OCR nei pixel del render originale e nel PDF."""
    zoom = dpi / 72
    clip = area * src_page.rotation_matrix if area is not None else None
    try:
        pix = src_page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False, clip=clip)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        if profilo:
            # Nei piccoli riquadri Tesseract fatica a stimare l'orientamento.
            # Annulla la rotazione PDF dichiarata prima di leggere il riquadro.
            rotazione_pdf = src_page.rotation if area is not None else 0
            dritta = img.rotate(rotazione_pdf, expand=True) if rotazione_pdf else img
            parole, dubbi, dimensioni, angolo = _ocr_scansioni(dritta, dpi, lang, area is not None)
            angolo += rotazione_pdf
        else:
            def rileggi():
                pulita = _ripulisci_scansione(img)
                return _leggi_ocr(pulita, lang, ""), [], pulita

            parole, dubbi, _ = _migliore_lettura((_leggi_ocr(img, lang, ""), [], img), [rileggi], dpi)
            dimensioni, angolo = img.size, 0
    except Exception as e:
        ui.warning(safe_error_message(f"OCR pagina {page_num}", e))
        return None, 0, [], []

    # Trasformazione inversa della rotazione centrata di Pillow.
    seno, coseno = math.sin(math.radians(angolo)), math.cos(math.radians(angolo))
    inversa = fitz.Matrix(coseno, seno, -seno, coseno,
                          (img.width - coseno * dimensioni[0] + seno * dimensioni[1]) / 2,
                          (img.height - seno * dimensioni[0] - coseno * dimensioni[1]) / 2)
    al_pdf = fitz.Matrix(1 / zoom, 0, 0, 1 / zoom, pix.x / zoom, pix.y / zoom)
    limiti = fitz.Rect(0, 0, img.width, img.height)
    words = []
    incerte = []
    scartate = 0
    for parola in parole:
        box = (parola["box"] * inversa) & limiti
        if box.is_empty:
            continue
        rect = fitz.Rect(box.x0 - 2, box.y0 - 2, box.x1 + 2, box.y1 + 2) & limiti
        voce = {**parola, "x": math.floor(box.x0), "y": math.floor(box.y0),
                "w": math.ceil(box.x1) - math.floor(box.x0),
                "h": math.ceil(box.y1) - math.floor(box.y0),
                "rect": rect * al_pdf * src_page.derotation_matrix}
        if parola["conf"] <= 30:
            # Letta troppo male per entrare nell'analisi: il testo è
            # spesso sbagliato e falserebbe il riconoscimento dei nomi.
            # La posizione però è giusta: si tiene da parte, e se la
            # parola ha la forma di un dato viene coperta lo stesso.
            scartate += sum(c.isalpha() for c in parola["text"]) >= 3
            if sembra_un_dato(parola["text"]):
                incerte.append(voce)
            continue
        words.append(voce)
    incerte = _solo_forma_di_testo(incerte, words)
    zone = {_zona_ocr(((box * inversa) & limiti) * al_pdf, src_page.rect) for box in dubbi}
    if area is not None and not words:
        zone.add(_zona_ocr(clip, src_page.rect))
    return words, scartate, sorted(zone), incerte


def analyze_scanned_page(src_page, selected_entities, analyzer, min_score,
                         dpi, lang, page_num, debug_first=False, ui=st,
                         *, profilo=False, area=None):
    """
    OCR + analisi di una pagina scansionata. Non disegna nulla: serve
    alla prima passata, così i nomi trovati qui si propagano al resto
    del documento. Il dict restituito ha le stesse chiavi di
    analyze_text_page(), per poter riusare i filtri a valle.
    """
    words, ocr_scartate, zone, incerte = _ocr_page_words(
        src_page, dpi, lang, page_num, ui, profilo=profilo, area=area)

    empty = {
        "words": [], "entries": [], "full_text": "", "word_positions": [],
        "results": [], "raw": 0, "filtered": 0, "dropped_fp": 0,
        "ocr_failed": words is None,
        # A3: OCR in errore = pagina non analizzata, va oscurata per intero
        "failed": words is None,
        "ocr_scartate": ocr_scartate,
        "zone_ocr": zone,
        "incerte": incerte,
    }
    if not words:
        return empty

    if debug_first:
        ui.write(f"🔍 Pagina {page_num} (OCR) — parole rilevate: {len(words)}")
        sample = " ".join([w["text"] for w in words[:20]])
        ui.write(f"   Estratto OCR: `{sample}...`")

    full_text = ""
    word_positions = []
    for idx, w in enumerate(words):
        start = len(full_text)
        full_text += w["text"]
        word_positions.append((start, len(full_text), idx))
        w.update(start=start, end=len(full_text), horizontal=False, ocr=True)
        full_text += " "

    raw_count = 0
    dropped_fp = 0
    results = []
    failed = False

    if selected_entities and full_text.strip():
        try:
            all_results = analyzer.analyze(
                text=full_text, entities=selected_entities, language="it",
            )
            raw_count = len(all_results)

            for r in all_results:
                if r.score < min_score:
                    continue
                # R-25: le date si riducono alla data vera, senza passare
                # dal filtro dei nomi (che le scartava tutte)
                if r.entity_type == "DATE_TIME":
                    span = restrict_date_span(full_text, r.start, r.end)
                    if span is None or is_case_citation(full_text, *span):
                        dropped_fp += 1
                        continue
                    r.start, r.end = span
                    results.append(r)
                    continue
                # R-07/R-17: restringe l'entità ai token sostanziali
                if r.entity_type in NER_ENTITY_TYPES:
                    trimmed = (trim_org_span(full_text, r.start, r.end)
                               if r.entity_type == "ORGANIZATION"
                               else trim_ner_span(full_text, r.start, r.end))
                    if trimmed is None:
                        dropped_fp += 1
                        continue
                    r.start, r.end = trimmed
                # R-01: falsi positivi del NER
                if is_false_positive(r.entity_type, full_text[r.start:r.end]):
                    dropped_fp += 1
                    continue
                # R-08: citazioni giurisprudenziali
                if (r.entity_type in NER_ENTITY_TYPES
                        and is_case_citation(full_text, r.start, r.end, r.entity_type)):
                    dropped_fp += 1
                    continue
                # R-14: marca/modello dopo "automezzo/vettura/..."
                if (r.entity_type in NER_ENTITY_TYPES
                        and is_vehicle_description(full_text, r.start, r.end)):
                    dropped_fp += 1
                    continue
                # R-13/R-14: città → LOCATION, società → ORGANIZATION
                r.entity_type = retype_city_as_location(
                    r.entity_type, full_text[r.start:r.end])
                r.entity_type = retype_company_as_org(
                    r.entity_type, full_text[r.start:r.end],
                    full_text[r.end:r.end + 25])
                results.append(r)

            if debug_first and all_results:
                sample = [
                    f"{r.entity_type}={full_text[r.start:r.end][:25]!r}(s={r.score:.2f})"
                    for r in all_results[:6]
                ]
                ui.write(f"   Entità grezze OCR: {' | '.join(sample)}")

        except Exception as e:
            # L-03: messaggio sanitizzato
            ui.warning(safe_error_message(f"Presidio OCR pagina {page_num}", e))
            results = []
            failed = True

    return {
        "words": words,
        # Le parole OCR fanno anche da "entries" per collect_org_tokens():
        # così R-17 (ragione sociale completa a partire dalla forma
        # giuridica) funziona anche sui documenti scansionati.
        "entries": words,
        "full_text": full_text,
        "word_positions": word_positions,
        "results": results,
        "raw": raw_count,
        "filtered": len(results),
        "dropped_fp": dropped_fp,
        "ocr_failed": False,
        "failed": failed,
        "ocr_scartate": ocr_scartate,
        "zone_ocr": zone,
        "incerte": incerte,
    }


def _aggiungi_ocr_immagini(analysis, page, selected_entities, analyzer, min_score,
                          dpi, lang, page_num, ui):
    """Analizza i riquadri immagine e li unisce al testo digitale con le coordinate PDF."""
    zone = set()
    try:
        aree = list(dict.fromkeys(tuple(r) for r in _immagini_della_pagina(page, strict=True)))
    except Exception:
        return False, ["pagina intera (elenco immagini indisponibile)"]

    for indice, confini in enumerate(aree):
        area = fitz.Rect(confini)
        if indice >= 20:
            zone.add(_zona_ocr(area * page.rotation_matrix, page.rect))
            continue
        ocr = analyze_scanned_page(page, selected_entities, analyzer, min_score, dpi, lang,
                                   page_num, ui=ui, profilo=True, area=area)
        zone.update(ocr["zone_ocr"])
        if ocr["failed"]:
            zone.add(_zona_ocr(area * page.rotation_matrix, page.rect))
            continue
        analysis.setdefault("incerte", []).extend(ocr["incerte"])
        if not ocr["entries"]:
            continue
        separatore = "\n\n"
        offset = len(analysis["full_text"]) + len(separatore)
        analysis["full_text"] += separatore + ocr["full_text"]
        for voce in ocr["entries"]:
            voce.update(start=voce["start"] + offset, end=voce["end"] + offset,
                        line=("ocr", indice, voce["line"]))
            analysis["entries"].append(voce)
        for risultato in ocr["results"]:
            risultato.start += offset
            risultato.end += offset
            analysis["results"].append(risultato)
        for chiave in ("raw", "filtered", "dropped_fp"):
            analysis[chiave] += ocr[chiave]

    return bool(aree), sorted(zone)


def apply_scanned_redactions(src_page, out_doc, analysis, custom_terms,
                             known_person_tokens, log, page_num, dpi,
                             redaction_mode="blackout", assigner=None,
                             known_org_tokens=None, redact_handwriting=False):
    """
    Disegna le redazioni sull'immagine della pagina scansionata e la
    inserisce nel documento di uscita.

    La pagina viene ri-renderizzata invece di tenere in memoria
    l'immagine della prima passata: a 300 dpi sono ~25 MB per pagina e
    un atto di 50 pagine saturerebbe la RAM. Il render costa frazioni
    di secondo, l'OCR — che NON viene rifatto — costa secondi.
    """
    known_person_tokens = known_person_tokens or set()
    known_org_tokens = known_org_tokens or set()
    use_codes = redaction_mode == "codes" and assigner is not None

    zoom = dpi / 72
    pix = src_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    img = Image.open(BytesIO(pix.tobytes("png")))

    words = analysis["words"]
    full_text = analysis["full_text"]
    word_positions = analysis["word_positions"]
    results = analysis["results"]

    draw = ImageDraw.Draw(img)

    def draw_box(box, code=None):
        """Rettangolo nero, oppure riquadro bianco col codice (pseudonimizzazione)."""
        x_min, y_min, x_max, y_max = box
        if not (use_codes and code):
            draw.rectangle([(x_min, y_min), (x_max, y_max)], fill="black")
            return
        draw.rectangle([(x_min, y_min), (x_max, y_max)], fill="white", outline="black")
        label = f"[{code}]"
        size = max(10, int((y_max - y_min) * 0.75))
        while size >= 8:
            try:
                font = ImageFont.load_default(size=size)
            except TypeError:  # Pillow < 10.1: font bitmap a dimensione fissa
                font = ImageFont.load_default()
                break
            bbox = draw.textbbox((0, 0), label, font=font)
            if bbox[2] - bbox[0] <= (x_max - x_min):
                break
            size = int(size * 0.8)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            ((x_min + x_max - tw) / 2, (y_min + y_max - th) / 2),
            label, fill="black", font=font,
        )

    def draw_redaction(matching, code=None):
        pad = 2
        draw_box((
            min(w["x"] for w in matching) - pad,
            min(w["y"] for w in matching) - pad,
            max(w["x"] + w["w"] for w in matching) + pad,
            max(w["y"] + w["h"] for w in matching) + pad,
        ), code)

    def _log_ocr(tipo, testo, confidenza, code):
        row = {
            "Pagina": page_num,
            "Tipo": tipo,
            "Testo": testo,
            "Confidenza": confidenza,
            "Metodo": "OCR",
        }
        if use_codes:
            row["Codice"] = code
        log.append(row)

    # R-20: firme e scritte a mano, prima del testo — l'area è
    # individuata sui pixel della pagina pulita, senza i rettangoli
    # appena disegnati che altrimenti verrebbero scambiati per inchiostro.
    # Se l'OCR è fallito del tutto non sappiamo dov'è la stampa: senza
    # quel riferimento il rilevamento annerirebbe l'intera pagina.
    if redact_handwriting and not analysis.get("ocr_failed"):
        for box in detect_handwriting_regions(img, words, dpi):
            # Sempre rettangolo nero, anche in pseudonimizzazione: una
            # firma non ha un testo da mettere nella tabella di
            # accoppiamento, e un codice lì sarebbe solo rumore.
            draw_box(box, None)
            _log_ocr("FIRMA / SCRITTA A MANO", "(area grafica)", "—", None)

    # Stesso ordine di priorità delle pagine testuali: ogni parola
    # riceve UNA sola redazione (termini utente → entità → propagazione)
    drawn_idx = set()

    if words:
        # 1. Termini personalizzati
        for term in custom_terms:
            term = term.strip()
            if not term:
                continue
            # B4: stesso cercatore delle pagine testuali (apostrofi,
            # forme elise, doppi cognomi, punteggiatura isolata)
            for indici in find_custom_term_matches(term, words):
                code = assigner.assign("TERMINE PERSONALIZZATO", term) if use_codes else None
                draw_redaction([words[i] for i in indici], code)
                drawn_idx.update(indici)
                _log_ocr("TERMINE PERSONALIZZATO", term, "100%", code)

        # 2-3. Entità rilevate (prima deterministiche, poi NER)
        pattern_results = [r for r in results if r.entity_type not in NER_ENTITY_TYPES]
        ner_results = [r for r in results if r.entity_type in NER_ENTITY_TYPES]
        for result in (sorted(pattern_results, key=lambda r: r.start)
                       + sorted(ner_results, key=lambda r: r.start)):
            matching_idx = [
                idx for start, end, idx in word_positions
                if start < result.end and end > result.start
                and idx not in drawn_idx
            ]
            if matching_idx:
                found_text = full_text[result.start:result.end]
                remaining_text = " ".join(words[i]["text"] for i in matching_idx)
                if (result.entity_type in NER_ENTITY_TYPES
                        and is_false_positive(result.entity_type, remaining_text)
                        and not (len(found_text.split()) == 2
                                 and _is_name_remainder(remaining_text))):
                    continue
                code = assigner.assign(result.entity_type, found_text) if use_codes else None
                draw_redaction([words[i] for i in matching_idx], code)
                drawn_idx.update(matching_idx)
                _log_ocr(result.entity_type, found_text, f"{result.score:.0%}", code)

        # 4. R-04/R-14: propagazione di nomi e società
        # (parole intere con iniziale maiuscola, mai sottostringhe)
        for idx, w in enumerate(words):
            if idx in drawn_idx:
                continue
            prop_type = propagation_type(w["text"], known_person_tokens, known_org_tokens)
            if prop_type is None:
                continue
            display = w["text"].strip(_TOKEN_PUNCT)
            code = assigner.assign(prop_type, display) if use_codes else None
            draw_redaction([w], code)
            drawn_idx.add(idx)
            _log_ocr(prop_type, display, "—", code)

    # 5. Parole lette con confidenza troppo bassa per riconoscerle ma
    #    con la forma di un dato (cifre, o maiuscola iniziale): il testo
    #    è inaffidabile, la posizione no. Sempre rettangolo nero, come le
    #    firme: un codice di pseudonimizzazione per un testo letto male
    #    accoppierebbe la parola sbagliata.
    for w in analysis.get("incerte", []):
        draw_redaction([w])
        _log_ocr(TIPO_LETTURA_INCERTA, w["text"], f"{w['conf']:.0f}%", None)

    img_bytes = BytesIO()
    img.save(img_bytes, format="JPEG", quality=85, optimize=True)
    img_bytes.seek(0)
    new_page = out_doc.new_page(width=src_page.rect.width, height=src_page.rect.height)
    new_page.insert_image(new_page.rect, stream=img_bytes.getvalue())


# ============================================================
# FUNZIONE PRINCIPALE
# ============================================================

def redact_pdf(input_bytes, selected_entities, custom_terms, analyzer,
               min_score=0.4, ocr_mode="auto", ocr_dpi=300, ocr_lang="ita",
               redaction_mode="blackout", exclude_magistrates=False,
               assigner=None, redact_handwriting=False, ui=st):
    """
    Anonimizza un PDF. Gestisce sia pagine testuali che scansionate.
    ocr_mode: 'auto' | 'scans' | 'always' | 'never'
    redaction_mode: 'blackout' (rettangoli neri) | 'codes' (pseudonimizzazione)
    exclude_magistrates: R-10 — non redigere i nomi del collegio giudicante
    assigner: R-16 — CodeAssigner condiviso, per dare gli STESSI codici a più
        documenti dello stesso fascicolo (se None ne viene creato uno nuovo).
    redact_handwriting: R-20/R-23 — oscura anche firme, sigle e timbri:
        sulle pagine scansionate e, nei PDF digitali, sulle immagini.

    Ritorna un EsitoRedazione (pdf, log, mapping, avvisi): mapping è la
    tabella di accoppiamento codice↔testo (vuota in modalità blackout),
    avvisi dice che cosa l'utente deve sapere prima di fidarsi del file.
    Solleva DocumentoNonElaborabile se il PDF non si può trattare in
    modo sicuro (password, file illeggibile, pulizia finale fallita).

    Regola: il PDF prodotto contiene solo ciò che l'analisi ha visto.
    """
    src_doc = open_source_document(input_bytes)
    src_doc, campi_modulo = prepare_source_document(src_doc)
    out_doc = fitz.open()
    log = []
    pagine_fallite = []
    pagine_ocr_elenco = []
    pagine_immagini_non_lette = []
    pagine_senza_ocr = []
    pagine_ocr_incerto = []
    pagine_ocr_senza_parole = []
    zone_ocr_da_verificare = {}
    pagine_ritaglio_non_analizzato = []
    cognomi_ambigui = set()
    # D3: l'OCR con un'altra lingua legge male accenti e nomi italiani
    ocr_senza_italiano = False
    if redaction_mode == "codes" and assigner is None:
        assigner = CodeAssigner()
    elif redaction_mode != "codes":
        assigner = None

    ui.write(f"📄 Documento: {len(src_doc)} pagine")
    ui.write(f"🎯 Entità cercate ({len(selected_entities)}): {', '.join(selected_entities)}")
    ui.write(f"📊 Soglia minima: {min_score:.0%} · Modalità OCR: **{ocr_mode}**")

    total_pages = len(src_doc)
    progress_bar = ui.progress(0.0)
    status_text = ui.empty()

    total_raw = 0
    total_filtered = 0
    total_dropped_fp = 0
    pages_ocr = 0
    pages_text = 0
    profilo_scansioni = ocr_mode == "scans" and TESSERACT_AVAILABLE

    # ---------- PASSATA 1: analisi di TUTTE le pagine ----------
    # Analizziamo PRIMA tutto il documento per raccogliere i nomi di
    # persona rilevati (R-04): così "Tavernelli" trovato a pagina 1
    # viene oscurato anche nelle pagine dove il NER lo manca.
    #
    # R-19: le pagine OCR partecipano a questa passata esattamente
    # come quelle testuali. In un PDF interamente scansionato sono le
    # UNICHE a poter alimentare la propagazione.
    page_plans = {}  # page_index -> {"use_ocr": bool, "analysis": dict|None}
    known_person_tokens = set()
    magistrate_tokens = set()
    org_tokens = set()

    for page_index, src_page in enumerate(src_doc):
        page_num = page_index + 1
        progress_bar.progress((page_index + 1) / (total_pages * 2))
        status_text.text(f"🧠 Analisi pagina {page_num}/{total_pages}...")

        # A5: si analizza l'intera pagina fisica, non solo il ritaglio
        ritaglio, esteso = expand_to_full_page(src_page)
        if not esteso:
            pagine_ritaglio_non_analizzato.append(page_num)

        # A2: scansione = poco testo OPPURE una grande immagine con quasi
        # nessuna parola sopra (scansione con timbro o protocollo a margine)
        scanned = is_scanned_page(src_page) or has_image_dominated_content(src_page)

        # M-02/A7: immagini che possono contenere dati in pagine testuali
        has_images = False
        if not scanned and not profilo_scansioni:
            has_images = has_inline_images(src_page, AREA_IMMAGINE_DA_SEGNALARE)

        # Decide se applicare OCR
        use_ocr = (
            (ocr_mode == "always" and TESSERACT_AVAILABLE) or
            (ocr_mode in ("auto", "scans") and scanned and TESSERACT_AVAILABLE)
        )

        zone_ocr = []
        if use_ocr:
            # L'OCR lavora sull'immagine della pagina: fuori dal ritaglio
            # non resta nulla nel file, quindi si torna al ritaglio originale
            restore_crop(src_page, ritaglio)
            ritaglio = None
            status_text.text(f"🔍 OCR pagina {page_num}/{total_pages}...")
            analysis = analyze_scanned_page(
                src_page, selected_entities, analyzer, min_score,
                ocr_dpi, ocr_lang, page_num, debug_first=(ui is st and page_num == 1), ui=ui,
                profilo=profilo_scansioni,
            )
            zone_ocr = analysis["zone_ocr"]
            if not analysis["words"] and not analysis["failed"]:
                pagine_ocr_senza_parole.append(page_num)
        else:
            analysis = analyze_text_page(
                src_page, selected_entities, analyzer, min_score,
                page_num, debug_first=(ui is st and page_num == 1), ui=ui,
            )
            if profilo_scansioni and not analysis["failed"]:
                ocr_immagini, zone_ocr = _aggiungi_ocr_immagini(
                    analysis, src_page, selected_entities, analyzer, min_score,
                    ocr_dpi, ocr_lang, page_num, ui)
                if ocr_immagini and ocr_lang != "ita":
                    ocr_senza_italiano = True

        if zone_ocr:
            zone_ocr_da_verificare[page_num] = zone_ocr
        known_person_tokens |= collect_person_tokens(analysis)
        cognomi_ambigui |= collect_ambiguous_surnames(analysis)
        if analysis.get("ocr_scartate", 0) >= max(5, 0.1 * len(analysis.get("words") or [])):
            pagine_ocr_incerto.append(page_num)
        org_tokens |= collect_org_tokens(analysis)
        if exclude_magistrates:
            magistrate_tokens |= collect_magistrate_tokens(analysis["full_text"])
        total_raw += analysis["raw"]
        total_filtered += analysis["filtered"]
        total_dropped_fp += analysis["dropped_fp"]

        page_plans[page_index] = {
            "use_ocr": use_ocr,
            "scanned": scanned,
            "has_images": has_images,
            "analysis": analysis,
            "ritaglio": ritaglio,
            "failed": bool(analysis.get("failed")),
        }

    # I termini personalizzati non vanno propagati come nomi, ma i
    # nomi utente sono comunque cercati parola-per-parola (vedi sotto).

    # R-14: propagazione doc-wide del tipo ORGANIZATION — "ITAS Mutua"
    # a pag. 1 identifica come società anche la "ITAS" nuda a pag. 3
    # (che altrimenti resterebbe PERSON, con un secondo codice e
    # l'inquinamento della propagazione dei nomi).
    if org_tokens:
        for plan in page_plans.values():
            analysis = plan.get("analysis")
            if not analysis:
                continue
            for r in analysis["results"]:
                if (r.entity_type == "PERSON"
                        and is_known_org(
                            analysis["full_text"][r.start:r.end], org_tokens)):
                    r.entity_type = "ORGANIZATION"
        known_person_tokens -= org_tokens

    # R-10: con l'opzione attiva, i nomi del collegio giudicante non
    # vengono redatti. Il filtro avviene QUI, a valle della passata di
    # analisi: l'epigrafe con i ruoli può stare su una pagina diversa
    # da quella in cui il nome ricompare, serve il set completo.
    magistrates_skipped = 0
    if exclude_magistrates and magistrate_tokens:
        known_person_tokens -= magistrate_tokens
        for plan in page_plans.values():
            analysis = plan.get("analysis")
            if not analysis:
                continue
            kept = []
            for r in analysis["results"]:
                if (r.entity_type in NER_ENTITY_TYPES
                        and is_magistrate(
                            analysis["full_text"][r.start:r.end],
                            magistrate_tokens)):
                    magistrates_skipped += 1
                    continue
                kept.append(r)
            analysis["results"] = kept

    # ---------- PASSATA 2: redazione ----------
    for page_index, src_page in enumerate(src_doc):
        page_num = page_index + 1
        plan = page_plans[page_index]
        progress_bar.progress(0.5 + (page_index + 1) / (total_pages * 2))

        def _pagina_nera():
            # A3: la pagina non esce in chiaro: al suo posto una pagina
            # nera della stessa misura, riportata nel report e tra gli
            # avvisi.
            restore_crop(src_page, plan["ritaglio"])
            nera = out_doc.new_page(width=src_page.rect.width, height=src_page.rect.height)
            nera.draw_rect(nera.rect, color=(0, 0, 0), fill=(0, 0, 0))
            pagine_fallite.append(page_num)
            riga = {
                "Pagina": page_num,
                "Tipo": "PAGINA NON ANALIZZATA (oscurata per intero)",
                "Testo": "—",
                "Confidenza": "—",
                "Metodo": "Errore",
            }
            if redaction_mode == "codes":
                riga["Codice"] = "—"
            log.append(riga)

        if plan["failed"]:
            # pagina non analizzata (errore del motore o dell'OCR)
            _pagina_nera()
            continue

        if plan["use_ocr"]:
            pagine_ocr_elenco.append(page_num)
            if ocr_lang != "ita":
                ocr_senza_italiano = True
            status_text.text(f"🖊️ Redazione pagina {page_num}/{total_pages}...")
            apply_scanned_redactions(
                src_page, out_doc, plan["analysis"], custom_terms,
                known_person_tokens, log, page_num, ocr_dpi,
                redaction_mode=redaction_mode,
                assigner=assigner,
                known_org_tokens=org_tokens,
                redact_handwriting=redact_handwriting,
            )
            pages_ocr += 1
        else:
            if plan["scanned"]:
                # scansione non letta: Tesseract assente o "Mai OCR"
                pagine_senza_ocr.append(page_num)
                status_text.text(f"⚠️ Pagina {page_num}/{total_pages} scansionata ma non letta con l'OCR")
            elif plan["has_images"]:
                pagine_immagini_non_lette.append(page_num)
                status_text.text(f"📄 Pagina {page_num}/{total_pages} (⚠️ contiene immagini)")
            else:
                status_text.text(f"📄 Pagina {page_num}/{total_pages}...")

            # A6: link e annotazioni non vengono copiati. I link restavano
            # nelle pagine senza redazioni ("mailto:nome.cognome@...").
            out_doc.insert_pdf(src_doc, from_page=page_index, to_page=page_index,
                               links=False, annots=False)
            new_page = out_doc[-1]
            try:
                apply_text_redactions(
                    new_page, plan["analysis"], custom_terms,
                    known_person_tokens, log, page_num,
                    redaction_mode=redaction_mode,
                    assigner=assigner,
                    known_org_tokens=org_tokens,
                    redact_handwriting=redact_handwriting,
                )
            except TestoResiduo:
                # Sotto un riquadro è rimasto testo che non si riesce a
                # togliere: la pagina copiata si butta e al suo posto va
                # una pagina nera.
                logger.error("Pagina %d: testo residuo sotto un riquadro", page_num)
                new_page = None
                out_doc.delete_page(-1)
                _pagina_nera()
                continue
            # A5: la pagina torna ritagliata come l'originale
            restore_crop(new_page, plan["ritaglio"])
            pages_text += 1

    progress_bar.empty()
    status_text.empty()

    # M-01 + M-03: sanitizzazione PDF di output.
    # A11: se la pulizia fallisce il documento non viene consegnato.
    status_text.text("🧹 Sanitizzazione metadata e oggetti residui...")
    try:
        sanitize_pdf_metadata(out_doc, strict=True)
        sanitize_stats = sanitize_pdf_objects(out_doc, strict=True)
    except Exception as e:
        logger.error("Pulizia finale fallita: %s", type(e).__name__)
        out_doc.close()
        src_doc.close()
        raise DocumentoNonElaborabile(
            "la pulizia finale del PDF (metadati, commenti, allegati) "
            "non è riuscita: il file non viene prodotto") from None
    status_text.empty()

    # Riepilogo
    ui.write(f"📈 **Riepilogo:** {pages_text} pagine testuali · {pages_ocr} pagine OCR")
    ui.write(
        f"   Presidio: {total_raw} risultati grezzi → {total_filtered} validi "
        f"(soglia ≥{min_score:.0%}, {total_dropped_fp} falsi positivi scartati)"
    )
    if known_person_tokens:
        ui.write(f"   👤 Nomi propagati a tutto il documento: {len(known_person_tokens)} token")
    if exclude_magistrates and magistrate_tokens:
        ui.write(
            f"   ⚖️ Magistrati esclusi dall'anonimizzazione: "
            f"{len(magistrate_tokens)} token ({magistrates_skipped} occorrenze risparmiate)"
        )

    sanitize_total = sum(sanitize_stats.values())
    if sanitize_total > 0:
        ui.write(
            f"   🧹 Sanitizzazione: "
            f"{sanitize_stats['annotations']} annotazioni · "
            f"{sanitize_stats['forms']} form fields · "
            f"{sanitize_stats['attachments']} allegati · "
            f"{sanitize_stats['javascript']} JavaScript rimossi"
        )

    if total_raw > 0 and total_filtered == 0:
        ui.warning(f"⚠️ Presidio ha trovato entità ma tutte con score < {min_score:.0%}. Abbassa la soglia nella sidebar.")

    output_bytes = BytesIO()
    out_doc.save(output_bytes, garbage=4, deflate=True, clean=True)
    out_doc.close()
    src_doc.close()
    output_bytes.seek(0)
    mapping = assigner.mapping if assigner else []
    # B4: un termine specifico che non trova nulla va detto all'utente
    trovati = {r["Testo"] for r in log if r["Tipo"] == "TERMINE PERSONALIZZATO"}
    termini_non_trovati = [t.strip() for t in custom_terms
                           if t.strip() and t.strip() not in trovati]
    avvisi = {
        "pagine_fallite": pagine_fallite,
        "pagine_ocr": pagine_ocr_elenco,
        "pagine_immagini_non_lette": pagine_immagini_non_lette,
        "pagine_senza_ocr": pagine_senza_ocr,
        "pagine_ocr_incerto": pagine_ocr_incerto,
        "pagine_ocr_senza_parole": pagine_ocr_senza_parole,
        "zone_ocr_da_verificare": zone_ocr_da_verificare,
        "pagine_ritaglio_non_analizzato": pagine_ritaglio_non_analizzato,
        "campi_modulo": campi_modulo,
        "termini_non_trovati": termini_non_trovati,
        "cognomi_non_propagati": sorted(cognomi_ambigui),
        "ocr_senza_italiano": ocr_senza_italiano,
    }
    return EsitoRedazione(output_bytes.getvalue(), log, mapping, avvisi)


# ============================================================
# ELABORAZIONE LOCALE DI UNA CARTELLA
# ============================================================

ENTITA_BATCH = (
    "PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", "LOCATION", "IT_ADDRESS",
    "IT_BIRTH_DATE", "IT_FISCAL_CODE", "IT_VAT_CODE", "IT_IDENTITY_CARD",
    "IT_DRIVER_LICENSE", "IT_PASSPORT", "IT_LICENSE_PLATE", "IBAN_CODE", "CREDIT_CARD",
)
AVVISI_BATCH = {
    "pagine_fallite": "Pagine oscurate per errore di analisi",
    "pagine_senza_ocr": "Scansioni non lette",
    "pagine_immagini_non_lette": "Immagini non lette",
    "pagine_ritaglio_non_analizzato": "Pagine ritagliate analizzate solo in parte",
    "pagine_ocr_incerto": "Lettura OCR incerta",
    "pagine_ocr_senza_parole": "OCR senza parole utilizzabili",
    "zone_ocr_da_verificare": "Zone OCR da verificare",
    "ocr_senza_italiano": "OCR senza lingua italiana",
    "termini_non_trovati": "Termini specifici senza riscontro",
    "cognomi_non_propagati": "Cognomi oscurati solo accanto al nome",
}


class InterfacciaSilenziosa:
    """Il comando mostra l'avanzamento per file, senza estratti del PDF."""

    def progress(self, *_):
        return self

    empty = progress

    def write(self, *_):
        pass

    text = warning = error = write


def _descrivi_zone_ocr(zone):
    return "; ".join(f"pagina {pagina}: {', '.join(posizioni)}" for pagina, posizioni in zone.items())


def anonimizza_file_batch(sorgente, destinazione, indice, analyzer, termini, opzioni):
    with sorgente.open("rb") as file_pdf:
        dati = file_pdf.read(MAX_PDF_BYTES + 1)
    if len(dati) > MAX_PDF_BYTES:
        raise DocumentoNonElaborabile(f"PDF oltre il limite di {MAX_PDF_BYTES // 1024**2} MB")

    esito = redact_pdf(
        dati, list(ENTITA_BATCH), termini, analyzer,
        ocr_mode=opzioni.ocr, ocr_dpi=opzioni.dpi,
        ocr_lang="ita" if ITALIAN_AVAILABLE else "eng",
        redact_handwriting=opzioni.firme, ui=InterfacciaSilenziosa(),
    )
    motivi = []
    for chiave, descrizione in AVVISI_BATCH.items():
        valore = esito.avvisi.get(chiave)
        if not valore:
            continue
        if chiave.startswith("pagine_"):
            descrizione += " (pagine " + ", ".join(str(p) for p in valore) + ")"
        elif chiave == "zone_ocr_da_verificare":
            descrizione += " (" + _descrivi_zone_ocr(valore) + ")"
        motivi.append(descrizione)
    redazioni = sum(riga["Metodo"] != "Errore" for riga in esito.log)
    if not redazioni:
        motivi.append("Nessuna redazione rilevata")

    stato = "da verificare" if motivi else "elaborato"
    cartella = "da_verificare" if motivi else "pdf"
    relativo = Path(cartella) / f"documento_{indice:06d}.pdf"
    percorso = destinazione / relativo
    temporaneo = percorso.with_suffix(".tmp")
    try:
        temporaneo.write_bytes(esito.pdf)
        temporaneo.replace(percorso)
    finally:
        temporaneo.unlink(missing_ok=True)
    return stato, relativo.as_posix(), redazioni, " | ".join(motivi)


def elenca_pdf_batch(origine, ricorsivo):
    def solleva_errore(errore):
        raise errore

    file = []
    for cartella, sottocartelle, nomi in origine.walk(on_error=solleva_errore):
        if not ricorsivo:
            sottocartelle.clear()
        for nome in nomi:
            percorso = cartella / nome
            if percorso.suffix.lower() == ".pdf" and not percorso.is_symlink() and percorso.is_file():
                file.append(percorso)
    return sorted(file)


RIEPILOGO_BATCH = "riepilogo_riservato.csv"
IMPOSTAZIONI_BATCH = "impostazioni_lotto.json"


def _impostazioni_batch(origine, opzioni, termini):
    """Ciò che deve restare uguale tra un lotto interrotto e la sua ripresa.
    Della cartella di origine e dei termini si conserva solo l'impronta:
    nella cartella dei risultati non finiscono né percorsi né termini."""
    def impronta(testo):
        return hashlib.sha256(testo.encode("utf-8")).hexdigest()

    return {
        "origine": impronta(str(origine)),
        "ricorsivo": bool(opzioni.ricorsivo),
        "ocr": opzioni.ocr,
        "dpi": opzioni.dpi,
        "firme": bool(opzioni.firme),
        "termini": impronta("\n".join(termini)),
    }


def _stato_lotto(destinazione, impostazioni):
    """
    Legge un lotto interrotto: gli originali già presenti nel riepilogo,
    i conteggi per esito e il numero più alto già usato per i file di
    uscita. Solleva ValueError, con un messaggio per l'utente, se il
    lotto non si può riprendere con queste opzioni.
    """
    import json

    try:
        salvate = json.loads((destinazione / IMPOSTAZIONI_BATCH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("questo lotto non si può riprendere: manca il file delle impostazioni "
                         "(lotti creati fino alla versione 2.3.0)") from None
    nomi = {"origine": "cartella di origine", "ricorsivo": "--ricorsivo", "ocr": "--ocr",
            "dpi": "--dpi", "firme": "--firme", "termini": "--termini"}
    diverse = [nome for chiave, nome in nomi.items() if salvate.get(chiave) != impostazioni[chiave]]
    if diverse:
        raise ValueError("per riprendere servono le stesse opzioni del lotto interrotto; "
                         "sono cambiate: " + ", ".join(diverse))

    riepilogo = destinazione / RIEPILOGO_BATCH
    grezzo = riepilogo.read_bytes()
    if grezzo and not grezzo.endswith(b"\n"):
        # ultima riga scritta a metà: si toglie, quel file verrà rifatto
        grezzo = grezzo[: grezzo.rfind(b"\n") + 1]
        riepilogo.write_bytes(grezzo)
    righe = list(csv.reader(StringIO(grezzo.decode("utf-8-sig"), newline=""), delimiter=";"))
    if not righe:
        raise ValueError("il riepilogo del lotto è vuoto o illeggibile: avvia un lotto nuovo")
    fatti, conteggi, ultimo = set(), Counter(), 0
    for riga in righe[1:]:
        if len(riga) < 5:
            continue
        fatti.add(riga[0])
        conteggi[riga[1]] += 1
        numero = re.search(r"documento_(\d+)\.pdf$", riga[2])
        if numero:
            ultimo = max(ultimo, int(numero.group(1)))
    # I numeri non si riusano mai: si riparte sopra il più alto, contando
    # anche un file scritto senza la sua riga di riepilogo.
    for cartella in ("pdf", "da_verificare"):
        for file in (destinazione / cartella).iterdir():
            if file.suffix == ".tmp":
                file.unlink(missing_ok=True)
                continue
            numero = re.fullmatch(r"documento_(\d+)\.pdf", file.name)
            if numero:
                ultimo = max(ultimo, int(numero.group(1)))
    return fatti, conteggi, ultimo


def avvia_batch(argomenti):
    parser = argparse.ArgumentParser(
        prog="python app.py batch", description="Anonimizza in locale i PDF di una cartella.")
    parser.add_argument("origine", type=Path, help="cartella con i PDF originali")
    parser.add_argument("destinazione", type=Path, help="nuova cartella per risultati e riepilogo")
    parser.add_argument("--ricorsivo", action="store_true", help="includi le sottocartelle")
    parser.add_argument("--termini", type=Path, help="file UTF-8 con un termine per riga")
    parser.add_argument("--ocr", choices=("scans", "auto", "always", "never"),
                        default="scans" if TESSERACT_AVAILABLE else "auto",
                        help="profilo Scansioni (predefinito con Tesseract), automatico, sempre o mai")
    parser.add_argument("--dpi", type=int, choices=(150, 200, 300, 400, 600), default=300)
    parser.add_argument("--firme", action="store_true", help="oscura firme e scritte a mano")
    parser.add_argument("--riprendi", action="store_true",
                        help="continua un lotto interrotto nella stessa cartella di destinazione")
    opzioni = parser.parse_args(argomenti)
    if not pymupdf_supported():
        parser.error(f"versione PyMuPDF non supportata: {PYMUPDF_VERSION}")
    if opzioni.ocr in ("scans", "always") and not TESSERACT_AVAILABLE:
        parser.error("Tesseract non disponibile per la modalità OCR selezionata")

    try:
        origine = opzioni.origine.resolve()
        destinazione = opzioni.destinazione.resolve()
        if not origine.is_dir():
            parser.error("la cartella di origine non esiste")
        if destinazione.is_relative_to(origine):
            parser.error("scegli una cartella di destinazione esterna all'origine")
        if opzioni.riprendi:
            if not (destinazione / RIEPILOGO_BATCH).is_file():
                parser.error("nessun lotto da riprendere nella cartella di destinazione")
        elif destinazione.exists():
            parser.error("scegli una nuova cartella di destinazione esterna all'origine "
                         "(per continuare un lotto interrotto aggiungi --riprendi)")
        file = elenca_pdf_batch(origine, opzioni.ricorsivo)
        termini = []
        if opzioni.termini:
            termini = [riga.strip() for riga in opzioni.termini.read_text(encoding="utf-8-sig").splitlines()
                       if riga.strip()]
    except (OSError, UnicodeError) as exc:
        parser.error(f"impossibile leggere cartella o termini ({type(exc).__name__})")
    if not file:
        parser.error("nessun PDF trovato nella cartella selezionata")

    impostazioni = _impostazioni_batch(origine, opzioni, termini)
    fatti, conteggi, ultimo = set(), Counter(), 0
    if opzioni.riprendi:
        try:
            fatti, conteggi, ultimo = _stato_lotto(destinazione, impostazioni)
        except ValueError as exc:
            parser.error(str(exc))
        except OSError as exc:
            parser.error(f"impossibile leggere il lotto interrotto ({type(exc).__name__})")

    def nome_nel_riepilogo(sorgente):
        # Il prefisso ./ mantiene i nomi di origine come testo anche in Excel.
        return "./" + sorgente.relative_to(origine).as_posix()

    da_fare = [sorgente for sorgente in file if nome_nel_riepilogo(sorgente) not in fatti]
    if opzioni.riprendi:
        print(f"Ripresa del lotto: {len(file) - len(da_fare)} PDF già nel riepilogo, "
              f"{len(da_fare)} da elaborare.", flush=True)
    print(f"Caricamento motore di analisi per {len(da_fare)} PDF…", flush=True)
    try:
        analyzer = initialize_analyzer()
    except Exception as exc:
        parser.error(f"motore di analisi non disponibile ({type(exc).__name__})")

    try:
        if opzioni.riprendi:
            # In coda al riepilogo esistente, senza una seconda intestazione.
            report = (destinazione / RIEPILOGO_BATCH).open("a", newline="", encoding="utf-8")
        else:
            import json

            destinazione.mkdir(mode=0o700)
            (destinazione / "pdf").mkdir()
            (destinazione / "da_verificare").mkdir()
            (destinazione / IMPOSTAZIONI_BATCH).write_text(
                json.dumps({"versione": __version__, **impostazioni}, indent=1), encoding="utf-8")
            report = (destinazione / RIEPILOGO_BATCH).open("x", newline="", encoding="utf-8-sig")
        with report:
            writer = csv.writer(report, delimiter=";")
            if not opzioni.riprendi:
                writer.writerow(["Originale", "Esito", "PDF", "Redazioni", "Dettagli"])
                report.flush()
            for posizione, sorgente in enumerate(da_fare, start=len(file) - len(da_fare) + 1):
                ultimo += 1
                try:
                    stato, uscita, redazioni, dettagli = anonimizza_file_batch(
                        sorgente, destinazione, ultimo, analyzer, termini, opzioni)
                except DocumentoNonElaborabile as exc:
                    stato, uscita, redazioni, dettagli = "errore", "", 0, str(exc)
                except Exception as exc:
                    stato, uscita, redazioni, dettagli = "errore", "", 0, type(exc).__name__
                writer.writerow([nome_nel_riepilogo(sorgente), stato, uscita, redazioni, dettagli])
                report.flush()
                conteggi[stato] += 1
                print(f"{posizione}/{len(file)}  {stato}", flush=True)
    except KeyboardInterrupt:
        # Il file in lavorazione non ha una riga nel riepilogo: verrà rifatto.
        print("\nInterrotto. Per continuare da dove si è fermato ripeti lo stesso comando "
              "aggiungendo --riprendi.", flush=True)
        return 130
    except OSError as exc:
        parser.error(f"impossibile scrivere i risultati ({type(exc).__name__})")

    print(f"{conteggi['elaborato']} elaborati, {conteggi['da verificare']} da verificare, "
          f"{conteggi['errore']} con errore. Riepilogo: riepilogo_riservato.csv")
    return int(bool(conteggi["da verificare"] or conteggi["errore"]))


if __name__ == "__main__" and sys.argv[1:2] == ["batch"]:
    sys.exit(avvia_batch(sys.argv[2:]))


# ============================================================
# INTERFACCIA UTENTE
# ============================================================
st.set_page_config(
    page_title="Anonimizzatore PDF",
    page_icon="🔒",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={},
)
initialize_analyzer = st.cache_resource(show_spinner=False)(initialize_analyzer)

st.title("🔒 Anonimizzatore PDF")
st.caption(f"Anonimizzazione documenti in locale · Powered by Microsoft Presidio + Tesseract OCR · v{__version__}")

if not pymupdf_supported():
    st.error(
        f"⚠️ **Libreria PDF non supportata (PyMuPDF {PYMUPDF_VERSION}).** "
        "Con questa versione l'oscuramento può cancellare o spostare parole "
        "vicine a quelle oscurate. Su Mac lancia `./aggiorna.sh` nella cartella "
        "`mac` (o reinstalla con `./installa.sh`); su Windows reinstalla l'ultima "
        "versione. Fino ad allora controlla con più attenzione i PDF prodotti."
    )

# Banner stato OCR
if TESSERACT_AVAILABLE and ITALIAN_AVAILABLE:
    st.success(f"✅ OCR attivo (Tesseract {TESSERACT_VERSION}) — PDF scansionati supportati in italiano")
elif TESSERACT_AVAILABLE and not ITALIAN_AVAILABLE:
    st.warning("⚠️ Tesseract installato ma lingua italiana mancante. Reinstalla Tesseract scegliendo il pacchetto italiano.")
else:
    info_msg = "ℹ️ Tesseract OCR non rilevato — funzionano solo PDF testuali."
    if TESSERACT_INIT_ERROR:
        info_msg += f" (causa: {TESSERACT_INIT_ERROR})"
    info_msg += " Per installare Tesseract, vedi README.md"
    st.info(info_msg)

# --- SIDEBAR ---
with st.sidebar:
    st.header("⚙️ Cosa anonimizzare")

    st.subheader("Dati personali")
    use_person = st.checkbox("Nomi di persona", value=True)
    exclude_magistrates = st.checkbox(
        "⚖️ Non anonimizzare i magistrati",
        value=False,
        help=(
            "Nella prassi di anonimizzazione dei provvedimenti (art. 52 "
            "d.lgs. 196/2003) si oscurano le parti, non i giudici. Con "
            "questa opzione i nomi riconosciuti come componenti del "
            "collegio (epigrafe 'dott. X - Presidente/Consigliere', "
            "relatore, firme) restano visibili in tutto il documento. "
            "Verifica sempre il risultato."
        ),
    )
    use_email = st.checkbox("Email", value=True)
    use_phone = st.checkbox("Numeri di telefono", value=True)
    use_location = st.checkbox("Località e indirizzi", value=True)
    # R-26: le date di nascita sono un dato personale; le altre date di
    # un atto quasi sempre servono a capire la vicenda.
    use_birth = st.checkbox(
        "Date di nascita", value=True,
        help="Oscura solo le date introdotte da \"nato/nata il…\". "
             "Le altre date (fatti, udienze) restano leggibili.",
    )
    use_date = st.checkbox("Tutte le date", value=False,
                           help="Disabilitato di default: spesso le date servono nei documenti legali")

    st.subheader("Documenti italiani")
    use_cf = st.checkbox("Codice fiscale", value=True)
    use_piva = st.checkbox("Partita IVA", value=True)
    use_ci = st.checkbox("Carta d'identità", value=True)
    use_patente = st.checkbox("Patente di guida", value=True)
    use_passport = st.checkbox("Passaporto", value=True)
    use_targa = st.checkbox("Targhe di veicoli", value=True,
                            help="Formato auto AA 000 AA riconosciuto ovunque; "
                                 "qualsiasi formato (moto, mezzi agricoli, estere) "
                                 "dopo \"targa\", \"targato\" o \"tg.\".")
    use_polizza = st.checkbox("Numeri di polizza", value=False,
                              help="Oscura il codice dopo \"polizza n.\" o "
                                   "\"n. polizza\". Disattivato di default.")

    st.subheader("Dati finanziari")
    use_iban = st.checkbox("IBAN", value=True)
    use_credit_card = st.checkbox("Carta di credito", value=True)

    st.subheader("Altri")
    use_url = st.checkbox("URL", value=False)
    use_ip = st.checkbox("Indirizzi IP", value=False)
    use_crypto = st.checkbox("Wallet crypto", value=False)

    st.divider()

    st.subheader("🖊️ Modalità redazione")
    redaction_mode = st.radio(
        "Come sostituire i dati sensibili",
        options=["blackout", "codes"],
        format_func=lambda x: {
            "blackout": "⬛ Oscuramento (rettangoli neri)",
            "codes": "🔖 Pseudonimizzazione con codici",
        }[x],
        help=(
            "Oscuramento: il testo viene rimosso e coperto da un rettangolo nero. "
            "Pseudonimizzazione: il testo viene rimosso e sostituito da un codice "
            "univoco (es. [PER-01]) — stessa stringa, stesso codice in tutto il "
            "documento. Viene generata a parte la tabella di accoppiamento "
            "codice↔testo originale. ATTENZIONE: il documento con i codici resta "
            "un dato personale ai sensi del GDPR finché esiste la tabella."
        ),
    )

    st.divider()

    st.subheader("🎚️ Soglia di confidenza")
    min_score = st.slider(
        "Sensibilità del rilevamento",
        min_value=0.1, max_value=0.6, value=0.4, step=0.05,
        help=(
            "Più alto = meno falsi positivi ma più dati persi. "
            "Sopra 0,40 non vengono più oscurati i numeri di telefono; "
            "il massimo è 0,60 perché oltre si perderebbero targhe, codici "
            "fiscali letti male dall'OCR e, da 0,90, tutti i nomi."
        ),
    )

    st.divider()

    st.subheader("🔍 OCR (PDF scansionati)")
    if TESSERACT_AVAILABLE:
        ocr_mode = st.radio(
            "Modalità OCR",
            options=["auto", "scans", "always", "never"],
            format_func=lambda x: {
                "auto": "🤖 Automatica",
                "scans": "📑 Scansioni e documenti misti",
                "always": "🔄 Forza OCR su tutto",
                "never": "❌ Mai OCR",
            }[x],
            help=(
                "Auto: rileva automaticamente le pagine scansionate. "
                "Scansioni: corregge l'orientamento per la lettura, legge anche i riquadri "
                "immagine e segnala le zone dubbie. "
                "Forza OCR: applica OCR a ogni pagina anche se testuale, "
                "e restituisce pagine come immagini."
            ),
        )
        ocr_dpi = st.select_slider(
            "Qualità OCR (DPI)",
            options=[150, 200, 300, 400, 600],
            value=300,
            help="Più alto = OCR più accurato ma più lento. 300 è lo standard.",
        )
        # R-20: le firme autografe sono immagini, nessun OCR le legge.
        redact_handwriting = st.checkbox(
            "✍️ Oscura firme e scritte a mano",
            value=False,
            help=(
                "Copre le aree di inchiostro manoscritto: firme in calce, sigle, "
                "annotazioni a margine, timbri. Vale per le pagine scansionate "
                "e per le firme incollate come immagine nei PDF digitali. "
                "È un riconoscimento grafico, non testuale: può coprire anche "
                "loghi o grafici. Verifica sempre il risultato."
            ),
        )
    else:
        ocr_mode = "never"
        ocr_dpi = 300
        redact_handwriting = False
        st.caption("⚠️ Tesseract non installato — vedi README.md")

    st.divider()

    st.subheader("🔄 Aggiornamenti")
    st.caption(f"Versione installata: **{__version__}**")
    if st.button("Verifica aggiornamenti", use_container_width=True):
        with st.spinner("Controllo l'ultima release su GitHub..."):
            st.session_state["esito_aggiornamenti"] = check_for_updates()
    esito_agg = st.session_state.get("esito_aggiornamenti")
    if esito_agg:
        if esito_agg["status"] == "latest":
            st.success(f"✅ Sei già all'ultima versione ({__version__}).")
        elif esito_agg["status"] == "update":
            st.warning(f"📦 È disponibile la versione **{esito_agg['tag']}**")
            installer = esito_agg.get("installer")
            if sys.platform.startswith("win") and installer:
                st.markdown(f"⬇️ [Scarica l'installer ({installer[0]})]({installer[1]})")
                st.caption(f"Oppure apri la [pagina della release]({esito_agg['url']}).")
            elif sys.platform == "darwin":
                st.caption(f"Le novità sono nella [pagina della release]({esito_agg['url']}).")
            else:
                st.markdown(f"➡️ [Scarica dalla pagina release]({esito_agg['url']})")
            st.markdown(istruzioni_aggiornamento())
            if esito_agg.get("notes"):
                with st.expander("Novità della versione"):
                    st.markdown(esito_agg["notes"])
        else:
            st.info("Impossibile contattare GitHub (sei offline?). Riprova più tardi.")
    st.caption(
        "Il controllo contatta api.github.com **solo quando premi il pulsante** "
        "e non invia alcun dato: i documenti non lasciano mai il computer."
    )

# Mappa entità - LISTA di tuple (non dict con bool come chiavi!)
entity_map = [
    (use_person, "PERSON"),
    (use_email, "EMAIL_ADDRESS"),
    (use_phone, "PHONE_NUMBER"),
    (use_location, "LOCATION"),
    (use_location, "IT_ADDRESS"),   # B5: civico e CAP con "Località e indirizzi"
    (use_date, "DATE_TIME"),
    (use_birth, "IT_BIRTH_DATE"),
    (use_cf, "IT_FISCAL_CODE"),
    (use_piva, "IT_VAT_CODE"),
    (use_ci, "IT_IDENTITY_CARD"),
    (use_patente, "IT_DRIVER_LICENSE"),
    (use_passport, "IT_PASSPORT"),
    (use_targa, "IT_LICENSE_PLATE"),
    (use_polizza, "IT_POLICY_NUMBER"),
    (use_iban, "IBAN_CODE"),
    (use_credit_card, "CREDIT_CARD"),
    (use_url, "URL"),
    (use_ip, "IP_ADDRESS"),
    (use_crypto, "CRYPTO"),
]
selected_entities = [entity for flag, entity in entity_map if flag]

# --- MAIN ---
col1, col2 = st.columns([1, 1])

MAX_BATCH_FILES = 5

with col1:
    st.subheader("📄 Documenti")
    uploaded_files = st.file_uploader(
        f"Carica fino a {MAX_BATCH_FILES} PDF da anonimizzare",
        type=["pdf"],
        accept_multiple_files=True,
        label_visibility="collapsed",
    )
    uploaded_files = uploaded_files or []
    if len(uploaded_files) > MAX_BATCH_FILES:
        st.error(
            f"⚠️ Hai caricato {len(uploaded_files)} file: il massimo è "
            f"{MAX_BATCH_FILES}. Verranno elaborati solo i primi "
            f"{MAX_BATCH_FILES}; rimuovi gli altri o falli in un secondo giro."
        )
        uploaded_files = uploaded_files[:MAX_BATCH_FILES]
    elif len(uploaded_files) > 1:
        st.caption(f"📚 {len(uploaded_files)} documenti in coda")

with col2:
    st.subheader("🎯 Termini specifici")
    custom_terms_text = st.text_area(
        "Inserisci nomi, ragioni sociali, indirizzi (uno per riga)",
        placeholder="Mario Rossi\nACME S.p.A.\nVia Roma 12, Milano",
        height=140,
        label_visibility="collapsed",
    )

custom_terms = [t for t in custom_terms_text.split("\n") if t.strip()] if custom_terms_text else []

# R-16: con più documenti in modalità codici, l'utente sceglie se i codici
# valgono per l'intero fascicolo (stessa persona = stesso codice in tutti i
# file) o se ogni documento è indipendente.
shared_codes = True
if len(uploaded_files) > 1 and redaction_mode == "codes":
    shared_codes = st.checkbox(
        "🔗 Codici condivisi tra i documenti (stesso fascicolo)",
        value=True,
        help=(
            "Attivo: la stessa persona riceve lo stesso codice in tutti i "
            "documenti caricati e viene generata un'unica tabella di "
            "accoppiamento — utile per gli atti della stessa causa. "
            "Disattivato: ogni documento ha codici e tabella indipendenti."
        ),
    )

if selected_entities or custom_terms:
    summary = []
    if selected_entities:
        summary.append(f"**{len(selected_entities)} categorie automatiche**")
    if custom_terms:
        summary.append(f"**{len(custom_terms)} termini specifici**")
    summary.append(f"OCR: **{ocr_mode}**" if TESSERACT_AVAILABLE else "OCR: **non disponibile**")
    st.info(" · ".join(summary))

st.divider()

# --- SEZIONE DIAGNOSTICA ---
with st.expander("🧪 Test e diagnostica"):
    st.markdown("**Verifica che tutti i componenti funzionino correttamente**")

    col_test1, col_test2 = st.columns(2)

    with col_test1:
        if st.button("Test Presidio (rilevamento entità)"):
            with st.spinner("Test in corso..."):
                try:
                    analyzer = initialize_analyzer()
                    test_text = """
                    Mario Rossi, nato il 15/03/1980 a Roma.
                    Email: mario.rossi@example.com
                    Telefono: +39 3201234567
                    Codice Fiscale: RSSMRA80C15H501U
                    Partita IVA: 12345678901
                    IBAN: IT60X0542811101000000123456
                    """
                    results = analyzer.analyze(
                        text=test_text,
                        entities=selected_entities if selected_entities else None,
                        language="it",
                    )
                    if results:
                        st.success(f"✅ Test OK: {len(results)} entità rilevate")
                        for r in results:
                            st.text(f"- {r.entity_type}: {test_text[r.start:r.end]} ({r.score:.0%})")
                    else:
                        st.warning("⚠️ Nessuna entità rilevata. Verifica i flag in sidebar.")
                except Exception as e:
                    st.error(safe_error_message("Test Presidio", e))

    with col_test2:
        st.markdown("**Stato componenti:**")
        st.markdown(f"- Versione app: **{__version__}**")
        st.markdown(f"- Presidio: ✅ pronto")
        st.markdown(f"- Categorie attive: **{len(selected_entities)}**")
        st.markdown(f"- Soglia: **{min_score:.0%}**")
        st.markdown(f"- Termini custom: **{len(custom_terms)}**")
        if TESSERACT_AVAILABLE:
            st.markdown(
                f"- Firme a mano: **{'oscurate' if redact_handwriting else 'non oscurate'}**"
            )
            st.markdown(f"- Tesseract: ✅ versione {TESSERACT_VERSION}")
            st.markdown(f"- Lingua italiana: {'✅' if ITALIAN_AVAILABLE else '❌'}")
            if TESSERACT_PATH:
                st.caption(f"Path: `{TESSERACT_PATH}`")
        else:
            st.markdown(f"- Tesseract: ❌ non rilevato")
            if TESSERACT_INIT_ERROR:
                st.caption(f"Errore: {TESSERACT_INIT_ERROR}")
            st.caption("Installa Tesseract per supportare PDF scansionati")

st.divider()

# --- AZIONE ---
def mapping_to_csv_bytes(mapping, with_document=False):
    """Tabella di accoppiamento in CSV (BOM utf-8, così Excel la apre bene)."""
    fields = ["Codice", "Tipo", "Testo originale", "Occorrenze"]
    if with_document:
        fields.append("Documenti")
    buf = StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, delimiter=";",
                            extrasaction="ignore")
    writer.writeheader()
    writer.writerows(
        {k: _safe_csv_cell(v) for k, v in riga.items()} for riga in mapping
    )
    return buf.getvalue().encode("utf-8-sig")


def _safe_csv_cell(valore):
    """
    Neutralizza le celle che un foglio di calcolo eseguirebbe come
    formula: il testo oscurato viene dal documento (o dal nome del file)
    e può cominciare con "=" o "@". L'apostrofo iniziale lo fa trattare
    come testo. I numeri con segno ("+39 0461...") restano come sono.
    """
    if not isinstance(valore, str) or not valore:
        return valore
    primo = valore[0]
    if primo in "=@\t\r" or (primo in "+-" and len(valore) > 1
                             and not (valore[1].isdigit() or valore[1] == " ")):
        return "'" + valore
    return valore


_PAROLA_NOME_FILE = re.compile(r"[^\W\d_]{3,}")


def nome_file_uscita(res, indice, estensione=".pdf", prefisso=None):
    """
    A9: nome del file da scaricare.

    Di norma resta il nome originale con il prefisso, comodo per
    ritrovare l'atto. Ma "Ricorso Rossi c. Bianchi.pdf" porterebbe i nomi
    delle parti nel nome del file anonimizzato: se una parola del nome
    coincide con un testo oscurato in quel documento, si usa un nome
    neutro ("anonimizzato_documento_1.pdf").
    Il nome è sempre ridotto al solo file, senza cartelle.
    """
    if prefisso is None:
        prefisso = "pseudonimizzato" if res.get("redaction_mode") == "codes" else "anonimizzato"
    nome = os.path.basename(str(res.get("source_name") or "").replace("\\", "/"))
    base = os.path.splitext(nome)[0] or f"documento_{indice}"
    oscurati = set()
    for riga in res.get("log") or []:
        oscurati.update(_PAROLA_NOME_FILE.findall(str(riga.get("Testo", "")).lower()))
    for riga in res.get("mapping") or []:
        oscurati.update(_PAROLA_NOME_FILE.findall(str(riga.get("Testo originale", "")).lower()))
    if oscurati & set(_PAROLA_NOME_FILE.findall(base.lower())):
        base = f"documento_{indice}"
    return f"{prefisso}_{base}{estensione}"


def _elenco_pagine(pagine):
    """[1, 2, 3, 7] -> "1-3, 7"."""
    gruppi, inizio, prec = [], None, None
    for n in sorted(set(pagine)):
        if inizio is None:
            inizio = prec = n
        elif n == prec + 1:
            prec = n
        else:
            gruppi.append((inizio, prec))
            inizio = prec = n
    if inizio is not None:
        gruppi.append((inizio, prec))
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in gruppi)


def messaggi_avvisi(avvisi):
    """
    Trasforma gli avvisi di redact_pdf in messaggi per l'utente.
    Ritorna una lista di (livello, testo), con livello "error", "warning"
    o "info". I messaggi restano a schermo insieme ai risultati: prima
    comparivano un istante durante l'elaborazione e sparivano al primo
    clic su un download.
    """
    avvisi = avvisi or {}
    messaggi = []
    if avvisi.get("pagine_fallite"):
        messaggi.append(("error",
            f"**Pagine non analizzate per un errore: {_elenco_pagine(avvisi['pagine_fallite'])}.** "
            "Nel PDF sono state sostituite da pagine nere, per non lasciarle in chiaro. "
            "Riprova; se l'errore si ripete, prova la modalità OCR \"Forza OCR su tutto\"."))
    if avvisi.get("pagine_senza_ocr"):
        messaggi.append(("error",
            f"**Pagine scansionate NON lette: {_elenco_pagine(avvisi['pagine_senza_ocr'])}.** "
            "Sono immagini e l'OCR non era attivo o disponibile: tutto ciò che contengono "
            "è rimasto in chiaro. Installa Tesseract o scegli una modalità OCR, poi rilancia."))
    if avvisi.get("pagine_immagini_non_lette"):
        messaggi.append(("warning",
            f"**Immagini non lette alle pagine: {_elenco_pagine(avvisi['pagine_immagini_non_lette'])}.** "
            "Firme, timbri o foto di documenti dentro pagine di testo non passano dall'OCR "
            "in modalità Automatica. Se possono contenere dati, rilancia con "
            "\"Forza OCR su tutto\" (o attiva \"Oscura firme e scritte a mano\")."))
    if avvisi.get("pagine_ritaglio_non_analizzato"):
        messaggi.append(("error",
            "**Pagine ritagliate non analizzate per intero: "
            f"{_elenco_pagine(avvisi['pagine_ritaglio_non_analizzato'])}.** "
            "Il testo fuori dal ritaglio non si vede ma può essere rimasto nel file. "
            "Rilancia con \"Forza OCR su tutto\", che ricostruisce la pagina come immagine."))
    if avvisi.get("ocr_senza_italiano"):
        messaggi.append(("error",
            "**OCR eseguito senza la lingua italiana.** Tesseract non ha il pacchetto "
            "italiano: accenti e nomi vengono letti peggio e possono essere rimasti dati "
            "in chiaro. Installa la lingua italiana di Tesseract e rilancia."))
    if avvisi.get("pagine_ocr_incerto"):
        messaggi.append(("warning",
            f"**Lettura OCR incerta alle pagine: {_elenco_pagine(avvisi['pagine_ocr_incerto'])}.** "
            "Molte parole sono state lette male e non analizzate (scansione sbiadita, "
            "timbri sovrapposti, scrittura a mano): possono essere rimasti dati in chiaro. "
            "Controlla quelle pagine o riprova con una risoluzione OCR più alta."))
    if avvisi.get("pagine_ocr_senza_parole"):
        messaggi.append(("warning",
            f"**OCR senza parole utilizzabili alle pagine: {_elenco_pagine(avvisi['pagine_ocr_senza_parole'])}.** "
            "Controlla le immagini di queste pagine: potrebbero contenere testo rimasto in chiaro."))
    if avvisi.get("zone_ocr_da_verificare"):
        messaggi.append(("warning", "**Zone OCR da verificare.** "
                         + _descrivi_zone_ocr(avvisi["zone_ocr_da_verificare"]) + "."))
    if avvisi.get("termini_non_trovati"):
        elenco = ", ".join(f"«{t}»" for t in avvisi["termini_non_trovati"])
        messaggi.append(("warning",
            f"**Termini specifici non trovati in questo documento: {elenco}.** "
            "Controlla come sono scritti nel testo (refusi, abbreviazioni, a capo)."))
    if avvisi.get("cognomi_non_propagati"):
        elenco = ", ".join(f"«{t}»" for t in avvisi["cognomi_non_propagati"])
        messaggi.append(("warning",
            f"**Cognomi oscurati solo accanto al nome: {elenco}.** "
            "Coincidono con parole comuni o sono molto corti, quindi dove compaiono "
            "da soli non vengono oscurati automaticamente. Se serve, aggiungili ai "
            "termini specifici."))
    if avvisi.get("campi_modulo"):
        messaggi.append(("info",
            f"Il PDF era un modulo compilabile ({avvisi['campi_modulo']} campi): i valori "
            "sono diventati testo della pagina e sono stati analizzati come il resto. "
            "Il file prodotto non è più compilabile."))
    return messaggi


def build_results_zip(risultati, shared_mapping=None):
    """
    R-16: ZIP con tutti i PDF elaborati.

    A8: le tabelle di accoppiamento NON entrano nello ZIP. Sono la chiave
    di re-identificazione: chi inoltrava lo ZIP consegnava documenti e
    chiave insieme, contro l'avvertenza mostrata a schermo. Si scaricano
    a parte, con i loro pulsanti. `shared_mapping` resta nella firma per
    compatibilità e non viene usato.
    I documenti non prodotti (errore) vengono saltati.
    """
    zip_buf = BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        usati = set()
        for indice, res in enumerate(risultati, start=1):
            if not res.get("output_bytes"):
                continue
            nome = nome_file_uscita(res, indice)
            if nome in usati:   # due file caricati con lo stesso nome
                nome = nome_file_uscita(res, indice).replace(".pdf", f"_{indice}.pdf")
            usati.add(nome)
            zf.writestr(nome, res["output_bytes"])
    return zip_buf.getvalue()


if uploaded_files:
    troppo_grandi = [f for f in uploaded_files if f.size > MAX_PDF_BYTES]
    if troppo_grandi:
        st.error(
            "⚠️ PDF troppo grandi (limite "
            f"{MAX_PDF_BYTES // 1024**2} MB): "
            + ", ".join(f"{f.name} ({f.size / 1024**2:.0f} MB)" for f in troppo_grandi)
            + ". Suddividili in più file."
        )
        st.stop()
    if not selected_entities and not custom_terms:
        st.error("⚠️ Seleziona almeno una categoria nella sidebar o inserisci un termine specifico.")
    else:
        n_docs = len(uploaded_files)
        etichetta = ("🔒 Anonimizza documento" if n_docs == 1
                     else f"🔒 Anonimizza {n_docs} documenti")
        # Firma di file E impostazioni: se cambia una qualunque delle due
        # i risultati a schermo non valgono più. Prima contavano solo i
        # file: aggiungendo un termine o una categoria restavano visibili
        # "completata" e i download del giro precedente.
        firma_upload = [
            [(f.name, hashlib.sha256(f.getbuffer()).digest()) for f in uploaded_files],
            sorted(selected_entities), [t.strip() for t in custom_terms],
            min_score, ocr_mode, ocr_dpi, redaction_mode,
            exclude_magistrates, redact_handwriting, shared_codes,
        ]

        if st.button(etichetta, type="primary", use_container_width=True):

            with st.status("Caricamento motore di analisi...", expanded=False) as status:
                analyzer = initialize_analyzer()
                status.update(label="✅ Motore pronto", state="complete")

            # R-16: un solo CodeAssigner per tutto il fascicolo, se richiesto
            assigner_condiviso = (
                CodeAssigner()
                if (redaction_mode == "codes" and n_docs > 1 and shared_codes)
                else None
            )

            risultati = []
            barra_batch = st.progress(0.0) if n_docs > 1 else None
            for i, f in enumerate(uploaded_files, start=1):
                if n_docs > 1:
                    st.markdown(f"##### 📄 {i}/{n_docs} — {f.name}")
                if assigner_condiviso is not None:
                    assigner_condiviso.current_document = f.name
                # Un documento che non si può elaborare non ferma gli altri
                # e non mostra tracce dello stack: viene riportato come
                # errore, senza file da scaricare.
                try:
                    output_bytes, log, mapping, avvisi = redact_pdf(
                        f.getvalue(),
                        selected_entities,
                        custom_terms,
                        analyzer,
                        min_score=min_score,
                        ocr_mode=ocr_mode,
                        ocr_dpi=ocr_dpi,
                        ocr_lang="ita" if ITALIAN_AVAILABLE else "eng",
                        redaction_mode=redaction_mode,
                        exclude_magistrates=exclude_magistrates,
                        assigner=assigner_condiviso,
                        redact_handwriting=redact_handwriting,
                    )
                    errore = None
                except DocumentoNonElaborabile as e:
                    output_bytes, log, mapping, avvisi = None, [], [], {}
                    errore = str(e)
                except Exception as e:
                    output_bytes, log, mapping, avvisi = None, [], [], {}
                    logger.error("Elaborazione fallita: %s", type(e).__name__)
                    errore = f"errore imprevisto ({type(e).__name__}); il file non viene prodotto"
                # con codici condivisi il mapping cresce a ogni documento:
                # teniamo traccia di quali codici sono NUOVI in questo file
                risultati.append({
                    "output_bytes": output_bytes,
                    "log": log,
                    "mapping": mapping,
                    "avvisi": avvisi,
                    "errore": errore,
                    "redaction_mode": redaction_mode,
                    "source_name": f.name,
                })
                if barra_batch:
                    barra_batch.progress(i / n_docs)
            if barra_batch:
                barra_batch.empty()

            mapping_condiviso = None
            if assigner_condiviso is not None:
                mapping_condiviso = assigner_condiviso.mapping

            # FIX rerun: ogni click su un download_button riesegue lo script
            # da capo, e st.button torna False — i risultati vivono in
            # session_state e vengono renderizzati SEMPRE (blocco sotto).
            st.session_state["risultati"] = {
                "docs": risultati,
                "shared_mapping": mapping_condiviso,
                "firma": firma_upload,
            }

        # --- RISULTATI (persistenti tra i rerun dei download) ---
        stato = st.session_state.get("risultati")
        if stato is not None and stato.get("firma") != firma_upload:
            stato = None  # file o impostazioni sono cambiati
            st.session_state.pop("risultati", None)
            st.info("File o impostazioni sono cambiati: premi di nuovo il "
                    "pulsante per rielaborare con le scelte attuali.")

        if stato is not None:
            tutti = stato["docs"]
            mapping_condiviso = stato["shared_mapping"]
            res_mode = tutti[0]["redaction_mode"]

            # documenti non prodotti: errore chiaro, nessun download
            for res in tutti:
                if res.get("errore"):
                    st.error(f"❌ **{res['source_name']}** non elaborato: {res['errore']}.")
            risultati = [r for r in tutti if r.get("output_bytes")]
            for res in risultati:
                res["indice"] = tutti.index(res) + 1

            tot_redazioni = sum(len(r["log"]) for r in risultati)
            docs_con_esito = [r for r in risultati if r["log"]]

            # avvisi dei documenti senza redazioni (gli altri li mostrano
            # nel proprio riquadro, qui sotto)
            for res in risultati:
                if not res["log"]:
                    for livello, testo in messaggi_avvisi(res.get("avvisi")):
                        getattr(st, livello)(f"**{res['source_name']}** — {testo}")

            if not risultati:
                pass
            elif tot_redazioni:
                n_codici = (len(mapping_condiviso) if mapping_condiviso is not None
                            else sum(len(r["mapping"]) for r in risultati))
                if res_mode == "codes":
                    st.success(
                        f"✅ Pseudonimizzazione completata su **{len(docs_con_esito)}"
                        f"/{len(risultati)} documenti**: {tot_redazioni} elementi "
                        f"sostituiti con **{n_codici} codici univoci**"
                        + (" (condivisi tra i documenti)" if mapping_condiviso is not None else "")
                    )
                else:
                    st.success(
                        f"✅ Anonimizzazione completata su **{len(docs_con_esito)}"
                        f"/{len(risultati)} documenti**: {tot_redazioni} elementi oscurati"
                    )

                # --- DOWNLOAD ---
                prefix = "pseudonimizzato" if res_mode == "codes" else "anonimizzato"
                if len(risultati) > 1:
                    scaricabili = [r for r in docs_con_esito
                                    if not any(r["avvisi"].get(chiave) for chiave in AVVISI_BATCH)]
                    da_verificare = len(risultati) - len(scaricabili)
                    if da_verificare:
                        st.warning(f"{da_verificare} PDF da verificare nei risultati qui sotto. "
                                   "I PDF da verificare sono esclusi dallo ZIP.")
                    col_z1, col_z2 = st.columns([1, 1])
                    with col_z1:
                        if scaricabili:
                            st.download_button(
                                label=f"📦 Scarica PDF senza avvisi ({len(scaricabili)}, ZIP)",
                                data=build_results_zip(scaricabili),
                                file_name="documenti_anonimizzati.zip",
                                mime="application/zip",
                                type="primary",
                                use_container_width=True,
                            )
                    with col_z2:
                        if mapping_condiviso:
                            st.download_button(
                                label="🔑 Tabella di accoppiamento del fascicolo (CSV)",
                                data=mapping_to_csv_bytes(mapping_condiviso, with_document=True),
                                file_name="accoppiamento_fascicolo.csv",
                                mime="text/csv",
                                use_container_width=True,
                            )
                    st.caption("Oppure scarica i singoli documenti qui sotto.")

                for res in risultati:
                    res_log = res["log"]
                    res_mapping = res["mapping"]
                    idx_doc = res["indice"]
                    if not res_log:
                        st.warning(
                            f"⚠️ **{res['source_name']}**: nessuna entità sensibile "
                            "rilevata. Controlla il riepilogo sopra."
                        )
                        continue

                    intestazione = (f"📄 {res['source_name']} — {len(res_log)} redazioni"
                                    if len(risultati) > 1 else None)
                    contenitore = (st.expander(intestazione, expanded=len(risultati) <= 2)
                                   if intestazione else st.container())
                    with contenitore:
                        # avvisi che restano a schermo insieme al download
                        for livello, testo in messaggi_avvisi(res.get("avvisi")):
                            getattr(st, livello)(testo)
                        nome_pdf = nome_file_uscita(res, idx_doc)
                        if not nome_pdf.endswith(f"_{os.path.splitext(res['source_name'])[0]}.pdf"):
                            st.caption(
                                "Il nome del file originale conteneva un dato oscurato: "
                                f"il PDF viene scaricato come `{nome_pdf}`."
                            )
                        col_a, col_b = st.columns([1, 2])
                        with col_a:
                            st.download_button(
                                label="📥 Scarica PDF",
                                data=res["output_bytes"],
                                file_name=nome_pdf,
                                mime="application/pdf",
                                type="primary" if len(risultati) == 1 else "secondary",
                                use_container_width=True,
                                key=f"dl_pdf_{idx_doc}",
                            )
                            if res_mapping and mapping_condiviso is None:
                                st.download_button(
                                    label="🔑 Scarica tabella di accoppiamento (CSV)",
                                    data=mapping_to_csv_bytes(res_mapping),
                                    file_name=nome_file_uscita(
                                        res, idx_doc, ".csv", "accoppiamento"),
                                    mime="text/csv",
                                    use_container_width=True,
                                    key=f"dl_csv_{idx_doc}",
                                )
                        with col_b:
                            types_count = Counter(item["Tipo"] for item in res_log)
                            method_count = Counter(item["Metodo"] for item in res_log)
                            summary = " · ".join(
                                [f"{count} {tipo}" for tipo, count in types_count.most_common()]
                            )
                            st.caption(f"**Tipi:** {summary}")
                            st.caption(f"**Metodi:** {dict(method_count)}")

                        with st.expander(f"📊 Report ({len(res_log)} redazioni)"):
                            st.dataframe(res_log, use_container_width=True, hide_index=True)

                # --- TABELLA DI ACCOPPIAMENTO ---
                mapping_da_mostrare = (
                    mapping_condiviso if mapping_condiviso is not None
                    else (risultati[0]["mapping"] if len(risultati) == 1 else None)
                )
                if n_codici and res_mode == "codes":
                    st.warning(
                        "🔑 **La tabella di accoppiamento è la chiave di re-identificazione.** "
                        "Conservala separatamente dai documenti e **non inviarla mai** insieme "
                        "ai PDF pseudonimizzati. Ai sensi del GDPR, un documento con i codici "
                        "resta un dato personale finché la tabella esiste: per depositi o "
                        "pubblicazioni usa la modalità Oscuramento."
                    )
                    if mapping_da_mostrare:
                        titolo = (f"🔑 Tabella di accoppiamento del fascicolo "
                                  f"({len(mapping_da_mostrare)} codici)"
                                  if mapping_condiviso is not None
                                  else f"🔑 Tabella di accoppiamento ({len(mapping_da_mostrare)} codici)")
                        with st.expander(titolo):
                            st.dataframe(mapping_da_mostrare, use_container_width=True,
                                         hide_index=True)
            else:
                st.warning("⚠️ Nessuna entità sensibile rilevata. Controlla il riepilogo Presidio sopra.")

# --- FOOTER ---
st.divider()
with st.expander("ℹ️ Informazioni e avvertenze"):
    st.markdown(f"""
    **Versione:** {__version__}
    **Privacy:** tutti i file sono elaborati in locale. Nessun dato esce dal computer.

    **Redazione testo:** rimozione fisica del testo + rettangolo nero (irreversibile).

    **Pseudonimizzazione (v1.3+):** in alternativa all'oscuramento, ogni stringa
    rilevata può essere sostituita da un codice univoco (es. `[PER-01]`): stessa
    stringa → stesso codice in tutto il documento, così il testo resta leggibile.
    Il testo originale viene comunque rimosso fisicamente. La tabella di
    accoppiamento codice↔testo va scaricata e custodita **separatamente**: è la
    chiave di re-identificazione. Il documento pseudonimizzato resta un dato
    personale ai sensi del GDPR finché la tabella esiste.

    **Redazione scansioni (OCR):** il PDF viene rasterizzato e ricostruito come immagine con rettangoli neri (la pagina diventa solo immagine, non selezionabile).

    **Sanitizzazione automatica (v1.1+):** il PDF di output viene ripulito da metadata (autore, titolo), annotazioni, link, allegati e JavaScript.

    **Moduli compilabili, livelli, pagine ritagliate (v2.2+):** i valori dei campi di un modulo diventano testo della pagina e vengono analizzati come il resto (il file prodotto non è più compilabile); i livelli nascosti vengono resi visibili e analizzati; il testo fuori dal ritaglio di una pagina viene analizzato e la pagina resta ritagliata.

    **Pagine non analizzate (v2.2+):** se l'analisi o l'OCR di una pagina va in errore, la pagina esce **nera** e viene segnalata: non resta mai in chiaro.

    **Precisione (v1.2+):**
    - La redazione avviene alle **coordinate esatte** dell'occorrenza rilevata:
      mai più sottostringhe oscurate dentro altre parole.
    - Le parole di intestazione dei provvedimenti (Numero, Data, Firmato, ...)
      non vengono più scambiate per nomi.
    - I nomi accanto a un codice fiscale ("Cognome Nome (C.F. ...)") e dopo i
      titoli (avv., dott., sig., ...) vengono riconosciuti anche quando il
      modello linguistico li manca, e propagati a tutto il documento.
    - I termini specifici corrispondono a **parole intere** (ignorando
      maiuscole e punteggiatura), non a frammenti.

    **Limiti:**
    - L'OCR può perdere parole con scansioni di bassa qualità.
    - Nomi inusuali possono sfuggire — usa sempre i "termini specifici" per certezza.
    - I cognomi che coincidono con parole comuni ("Piazza", "Giudice", "Corso") o di due lettere ("Re") vengono oscurati accanto al nome, non quando compaiono da soli: l'app li elenca e puoi aggiungerli ai termini specifici.
    - I termini specifici che non trovano nulla nel documento vengono segnalati.
    - Date disabilitate di default perché spesso rilevanti nei documenti legali.
    - In modalità Automatica le pagine-immagine vengono lette con l'OCR anche se hanno un po' di testo vero a margine (timbro, protocollo). Le immagini più piccole dentro pagine di testo (firme, timbri, foto di documenti) **non** vengono lette: l'app le segnala pagina per pagina; per leggerle usa **"Forza OCR su tutto"**.
    - Lo ZIP "Scarica tutti i PDF" non contiene le tabelle di accoppiamento: si scaricano a parte.
    - Le filigrane diagonali (es. "copia comunicata ai soli fini...") possono
      perdere le lettere che attraversano fisicamente un'area oscurata.

    **Più documenti insieme (v2.0+):** puoi caricare fino a 5 PDF per volta.
    In pseudonimizzazione, l'opzione "Codici condivisi" (attiva di default con
    più file) assegna alla stessa persona lo **stesso codice in tutti gli atti
    del fascicolo**, con un'unica tabella di accoppiamento che indica in quali
    documenti compare ogni codice. I risultati si scaricano singolarmente o
    tutti insieme in un archivio ZIP.

    **Workflow:**
    1. Carica PDF
    2. Lascia i flag predefiniti per documenti italiani
    3. Aggiungi nei "termini specifici" nomi/società da oscurare con certezza
    4. Scegli modalità OCR (Auto va bene per testo puro; Forza OCR per documenti con immagini)
    5. Anonimizza
    6. **Verifica sempre il PDF risultante** prima dell'invio
    """)

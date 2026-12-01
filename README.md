<div align="center">

# 🔒 Anonimizzatore PDF

**Anonimizzazione automatica e GDPR-compliant di documenti PDF per studi legali italiani**

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey)]()
[![Italian](https://img.shields.io/badge/lingua-italiano-green)]()
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)]()

[Cosa fa](#-cosa-fa) · [Installazione](#-installazione) · [Uso](#%EF%B8%8F-uso) · [Versioni](#-versioni-disponibili) · [Contribuire](#-contribuire) · [Licenza](#-licenza)

</div>

---

## 🎯 Cosa fa

**Anonimizzatore PDF** rileva e oscura automaticamente i dati sensibili in documenti PDF italiani:

- 👤 **Dati personali** — nomi, email, numeri di telefono, indirizzi
- 🆔 **Documenti italiani** — codice fiscale, P.IVA, carta d'identità, patente, passaporto
- 💳 **Dati finanziari** — IBAN, carte di credito
- 📝 **Termini specifici** — qualsiasi nome, ragione sociale o stringa personalizzata
- ✍️ **Firme autografe** — opzionale: copre firme, sigle, timbri e annotazioni a mano nelle pagine scansionate

### Tre vantaggi chiave

1. **🏠 100% locale** — i documenti non escono mai dal computer. Niente cloud, niente API esterne, GDPR-compliant by design.
2. **📄 Funziona anche con PDF scansionati** — OCR integrato (Tesseract) per immagini.
3. **✂️ Redazione vera** — il testo viene fisicamente rimosso dal PDF, non solo coperto da un rettangolo nero. Non recuperabile con copia-incolla.

---

## 📸 Screenshot

![Interfaccia di Anonimizzatore PDF](docs/images/screenshot-app.png)

---

## 🚀 Installazione

L'app supporta **Windows 10/11** e **macOS 12+** (Intel + Apple Silicon).

### 🪟 Windows

Scarica l'installer pre-compilato dalla pagina [Releases](../../releases):

1. Esegui `AnonimizzatorePDF-Setup.exe`
2. Segui il wizard (10-15 minuti per il primo setup)
3. Doppio click sull'icona Desktop

Oppure compila tu l'installer — vedi [`windows/COMPILA-INSTALLER.md`](windows/COMPILA-INSTALLER.md).

#### ⚠️ Avviso SmartScreen / Microsoft Defender

L'installer **non è firmato digitalmente** (la firma richiede un certificato commerciale), quindi Windows può mostrare l'avviso "PC protetto da Windows" o, in alcuni casi, **rimuovere il file come falso positivo**. È un limite noto dei binari open source non firmati, non un'infezione: il codice è interamente ispezionabile in questo repository e l'exe è compilato in automatico da GitHub Actions a ogni release.

1. **Verifica l'integrità** del file scaricato: ogni release pubblica lo SHA256 accanto all'exe. In un prompt dei comandi:
   ```
   certutil -hashfile AnonimizzatorePDF-Setup-vX.Y.Z.exe SHA256
   ```
   e confronta il risultato con quello indicato nella pagina release.
2. **Avviso SmartScreen**: clicca *Ulteriori informazioni* → *Esegui comunque*.
3. **File rimosso da Defender**: apri *Sicurezza di Windows → Protezione da virus e minacce → Cronologia protezione*, seleziona l'elemento e scegli *Ripristina* (o *Consenti nel dispositivo*).

Se Defender segnala l'exe, puoi aiutare tutti segnalando il falso positivo a Microsoft — vedi [`docs/FALSI-POSITIVI-ANTIVIRUS.md`](docs/FALSI-POSITIVI-ANTIVIRUS.md).

### 🍎 macOS

```bash
git clone https://github.com/jacktotem/anonimizzatore-pdf.git
cd anonimizzatore-pdf
# ultima versione rilasciata (il ramo principale può contenere modifiche non ancora rilasciate)
git checkout "$(git tag -l 'v[0-9]*' --sort=-v:refname | head -n 1)"
cd mac
./installa.sh
```

Per aggiornare in seguito: doppio clic su "Aggiorna Anonimizzatore PDF" sul Desktop (oppure `./aggiorna.sh` nella cartella `mac`).

Lo script installa automaticamente Homebrew, Python, Tesseract e tutte le dipendenze. Vedi [`mac/README-MAC.md`](mac/README-MAC.md) per i dettagli.

### 🐧 Linux

```bash
sudo apt install python3.12 python3.12-venv tesseract-ocr tesseract-ocr-ita
python3.12 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -m spacy download it_core_news_lg
streamlit run src/app.py --server.address 127.0.0.1 --browser.gatherUsageStats false
```

---

## 🔄 Aggiornamento

L'app include un pulsante **"Verifica aggiornamenti"** nella barra laterale: confronta la versione installata con l'ultima release su GitHub e dice come aggiornare sul computer in uso (contatta `api.github.com` solo su click esplicito, nessun dato viene inviato; l'app non scarica né esegue nulla da sola).

- **Windows**: il pulsante mostra il link diretto all'installer della nuova versione. Chiudi l'app, apri il file scaricato e conferma: l'installer riconosce i componenti già presenti e l'aggiornamento richiede **circa un minuto** (non riscarica Python, Tesseract né il modello linguistico).
- **macOS**: doppio clic su **"Aggiorna Anonimizzatore PDF"** sul Desktop. Si apre il Terminale, che mostra l'avanzamento e scrive «Fatto» alla fine; poi chiudi e riapri l'app. L'icona viene creata dall'installazione e dagli aggiornamenti nelle versioni successive alla 2.3.1; per il primo aggiornamento da una versione precedente, o se l'icona manca:
  ```bash
  cd anonimizzatore-pdf/mac
  ./aggiorna.sh
  ```
- **Server condiviso** (modalità `windows/server/`): l'IT esegue il nuovo Setup.exe e riavvia l'attività pianificata (vedi [`windows/server/README-SERVER.md`](windows/server/README-SERVER.md)).

---

## 🖱️ Uso

1. **Carica uno o più PDF** (fino a 5) dal pulsante centrale
2. **Spunta le categorie** di dati da anonimizzare (sidebar a sinistra)
3. **Aggiungi termini specifici** (es. nomi clienti, ragioni sociali) — uno per riga
4. **Modalità OCR**:
   - `Automatica`: rileva le pagine scansionate
   - `Scansioni e documenti misti`: gestisce pagine ruotate o inclinate, legge le immagini anche nelle pagine testuali e segnala le zone dubbie
   - `Forza OCR su tutto`: applica OCR a ogni pagina e produce pagine rasterizzate
   - `Mai`: solo testo estraibile
5. **Firme a mano** (opzionale): spunta *Oscura firme e scritte a mano* per
   coprire anche firme in calce, sigle e timbri. Il riconoscimento è grafico,
   non testuale — può coprire loghi o grafici, quindi verifica il risultato.
   Funziona sulle pagine passate per OCR: su un PDF testuale con firme
   scansionate usa `Forza tutto`.
6. Con più documenti in pseudonimizzazione, scegli se usare **codici condivisi** (stessa persona → stesso codice in tutti gli atti del fascicolo, con un'unica tabella di accoppiamento)
7. Clicca **🔒 Anonimizza**
8. **Scarica** i PDF risultanti singolarmente. Lo ZIP raccoglie quelli con redazioni rilevate e senza avvisi di analisi.

> ⚠️ **Verifica sempre** il PDF risultante prima dell'invio. L'AI può sbagliare.

### Elaborazione massiva da cartella

Per un intero fascicolo, attiva l'ambiente Python dell'app ed esegui dalla
radice del repository:

```bash
python src/app.py batch "/percorso/originali" "/percorso/risultati" --ricorsivo
```

Su macOS, dalla cartella `mac`, puoi usare `./venv/bin/python app.py batch ...`.
Su Windows, dalla cartella di installazione, usa `venv\Scripts\python.exe app.py batch ...`.
La destinazione deve essere una cartella nuova, fuori dagli originali.

Se il lavoro si interrompe (Ctrl+C, computer spento, errore), ripeti lo stesso
comando con le stesse opzioni aggiungendo `--riprendi`: i documenti già nel
riepilogo non vengono rifatti e i nuovi risultati si aggiungono agli altri.

Per i lotti lunghi tieni il computer acceso e collegato alla corrente: se va in
sospensione il lavoro si ferma, e la pagina in lettura in quel momento può
risultare non letta. Su macOS basta anteporre
`caffeinate -i` al comando; su Windows disattiva la sospensione automatica per
la durata del lavoro.

- Il comando usa le categorie attive di default nell'app e produce PDF con
  rettangoli neri. Elabora un documento alla volta, senza limite sul numero
  di file, con lo stesso limite di 100 MB per ciascun PDF.
- `--ricorsivo` include le sottocartelle. Con Tesseract disponibile, la modalità
  da cartella usa il profilo Scansioni (`--ocr scans`). Puoi usare `--termini
  termini.txt` (UTF-8, un termine per riga), `--ocr always` per rasterizzare e
  leggere tutte le pagine e `--firme` per oscurare firme e scritte a mano.
  `--help` mostra le opzioni.
- I PDF ricevono nomi numerici. `pdf/` raccoglie quelli elaborati senza avvisi
  di analisi. `da_verificare/` raccoglie le copie con avvisi, incluse le
  scansioni non lette e i PDF senza redazioni rilevate.
- `riepilogo_riservato.csv` riporta per ogni originale l'esito, il nome della
  copia e le pagine o zone da verificare. Il riepilogo contiene i nomi degli
  originali, quindi va custodito separatamente dai PDF da condividere.
- Una zona viene segnalata anche quando nella scansione c'è testo che l'OCR
  non ha restituito, per esempio la parte di pagina in ombra vicino alla
  rilegatura. In quel caso l'app riprova da sola su un'immagine ripulita
  (fondo uniforme, puntini rimossi) e segnala solo ciò che resta non letto.
- `impostazioni_lotto.json` serve alla ripresa: contiene le opzioni usate e
  l'impronta della cartella di origine e dei termini, non i loro contenuti.
- Codice di uscita `0` se tutti i file sono stati elaborati senza avvisi,
  `1` se ci sono file da verificare o con errore, `2` per errori di avvio.

Rivedi le copie prima di condividerle, anche quando l'elaborazione non ha
segnalato avvisi.

---

## 🏗️ Architettura

```
┌─────────────────────────────────────────────────────────┐
│                  Frontend (Streamlit)                   │
│                  Browser locale :8501                   │
└─────────────────────────┬───────────────────────────────┘
                          │
            ┌─────────────┴─────────────┐
            │                           │
┌───────────▼────────────┐    ┌─────────▼──────────────┐
│   Estrazione testo     │    │   OCR (se serve)        │
│   PyMuPDF (fitz)       │    │   Tesseract + pytess.   │
└───────────┬────────────┘    └─────────┬──────────────┘
            │                           │
            └─────────────┬─────────────┘
                          │
              ┌───────────▼───────────┐
              │   Microsoft Presidio  │
              │   + spaCy it_core_lg  │
              │   + regex italiane    │
              └───────────┬───────────┘
                          │
              ┌───────────▼───────────┐
              │  Redazione PyMuPDF    │
              │  (rimozione fisica)   │
              └───────────┬───────────┘
                          │
                          ▼
                    📄 PDF anonimo
```

### Stack tecnologico

| Componente | Libreria | Licenza |
|------------|----------|---------|
| UI Web | Streamlit | Apache 2.0 |
| Manipolazione PDF | PyMuPDF (fitz) | AGPL v3 |
| NLP | spaCy + `it_core_news_lg` | MIT |
| Riconoscimento entità | Microsoft Presidio | MIT |
| OCR | Tesseract + pytesseract | Apache 2.0 / MIT |
| Immagini | Pillow | HPND |

### Entità rilevate

**Globali** (Presidio standard):
`PERSON`, `EMAIL_ADDRESS`, `PHONE_NUMBER`, `LOCATION`, `IBAN_CODE`, `CREDIT_CARD`, `IP_ADDRESS`, `URL`, `DATE_TIME`

**Italiane** (Presidio + regex custom):
`IT_FISCAL_CODE`, `IT_VAT_CODE`, `IT_IDENTITY_CARD`, `IT_DRIVER_LICENSE`, `IT_PASSPORT`, `IT_LICENSE_PLATE` (targhe: formato auto AA 000 AA, più moto/estere/mezzi agricoli riconosciute dal contesto "targa/targato/tg."), `IT_BIRTH_DATE` (date di nascita dopo "nato/nata il…", attiva di default), `IT_POLICY_NUMBER` (numeri di polizza, disattivata di default)

Le date (`DATE_TIME`, disattivata di default) e le località introdotte da "località", "frazione", "regione" hanno riconoscitori dedicati all'italiano.

Il codice fiscale viene riconosciuto anche quando è scritto a gruppi, come
negli atti notarili dattiloscritti (`VRD NNA 81A41 H501X`) o spezzato da un
a capo; se il carattere di controllo torna, la confidenza è massima.

---

## 💼 Versioni disponibili

| Tipo | Per chi | Prezzo |
|------|---------|--------|
| **Community** (questo repo) | Sviluppatori, studi che vogliono installarla da soli | Gratis (AGPL v3) |
| **Professional** | Studi che vogliono installazione assistita + supporto | €490 una tantum |
| **Enterprise** | Studi multi-utente con server centrale | €99/mese o €990/anno |

### Cosa include la versione Professional

- ✅ Installazione assistita via TeamViewer/AnyDesk (fino a 3 PC)
- ✅ Configurazione personalizzata sulle vostre esigenze
- ✅ Training di 1 ora per gli avvocati
- ✅ Supporto email 12 mesi
- ✅ Aggiornamenti inclusi per 12 mesi
- ✅ Onboarding documentale dello studio

### Cosa include la versione Enterprise

- ✅ Tutto quello della Professional, più:
- ✅ Hosting su server interno dello studio
- ✅ Gestione utenti multipli con login
- ✅ Audit log completo (chi ha anonimizzato cosa e quando)
- ✅ Supporto prioritario telefonico
- ✅ Aggiornamenti continui
- ✅ SLA garantito

### 📩 Contatti commerciali

**Email**: info@jacoporomani.it
**Sito**: https://jacoporomani.it
**LinkedIn**: https://www.linkedin.com/in/jacopogiovanniromani/

Richiedi una **demo gratuita** per il tuo studio.

---

## 🤝 Contribuire

Contributi benvenuti! Vedi [CONTRIBUTING.md](CONTRIBUTING.md).

Aree dove c'è bisogno:
- 🐛 **Bug fixing** (vedi [Issues](../../issues))
- 🌐 **Internazionalizzazione** (per ora solo italiano)
- 📚 **Documentazione** (tutorial, esempi, casi d'uso)
- 🎨 **UI/UX** (l'interfaccia Streamlit si può migliorare)
- 🧪 **Test** (suite di test su PDF reali anonimizzati)

---

## ⚖️ Note legali

### Disclaimer

Questo software fornisce uno strumento di assistenza all'anonimizzazione **best-effort**. **L'utente finale (avvocato, studio legale, professionista) è sempre responsabile della verifica finale del documento prima della trasmissione o pubblicazione.**

L'AI può:
- ❌ Mancare entità da anonimizzare (falsi negativi)
- ❌ Anonimizzare entità non necessarie (falsi positivi)
- ❌ Fallire su scansioni di bassa qualità

**Verifica sempre il risultato.**

### GDPR

Il software è progettato per essere GDPR-compliant by design:
- ✅ Elaborazione **completamente locale** (nessun trasferimento dati a terzi)
- ✅ **Niente telemetria** (Streamlit usage stats disabilitato)
- ✅ **Niente persistenza** dei documenti elaborati
- ✅ **Codice sorgente aperto** e verificabile

Vedi [docs/PRIVACY-GDPR.md](docs/PRIVACY-GDPR.md) per il dettaglio.

---

## 📜 Licenza

Questo progetto è distribuito sotto licenza **GNU Affero General Public License v3.0**.

Vedi [LICENSE](LICENSE) per il testo completo.

**In breve:**
- ✅ Puoi usarlo, modificarlo e distribuirlo
- ✅ Puoi usarlo commercialmente (con obblighi)
- ⚠️ Le modifiche devono essere pubblicate sotto la stessa licenza
- ⚠️ Se lo offri come servizio in rete, devi rendere disponibile il codice sorgente agli utenti

Se la AGPL non funziona per il tuo caso d'uso (es. integrazione in software proprietario), [contattami](mailto:info@jacoporomani.it) per una **licenza commerciale alternativa**.

---

## 🙏 Ringraziamenti

Costruito sulle spalle di giganti:

- [Microsoft Presidio](https://github.com/microsoft/presidio) — framework di riconoscimento entità sensibili
- [spaCy](https://spacy.io/) — NLP industriale per Python
- [Streamlit](https://streamlit.io/) — UI web in Python in pochi minuti
- [PyMuPDF](https://github.com/pymupdf/PyMuPDF) — manipolazione PDF rapida e potente
- [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) — OCR storico e affidabile

---

<div align="center">

**Sviluppato in Italia 🇮🇹 con ❤️ per la categoria legale**

[⬆ Torna su](#-anonimizzatore-pdf)

</div>

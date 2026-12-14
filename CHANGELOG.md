# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security
- **Parole lette male coperte se hanno la forma di un dato.** Sulle
  scansioni l'OCR restituisce con confidenza bassissima le parole battute a
  macchina sopra le righe puntinate dei moduli: venivano solo contate, e il
  nome e la data di nascita di un garante restavano in chiaro. Ora le
  parole lette male che contengono cifre o hanno la forma di un nome
  (iniziale maiuscola) vengono coperte con un rettangolo nero, anche nei
  riquadri immagine dei PDF digitali e in pseudonimizzazione; nel
  riepilogo compaiono come "Lettura OCR incerta". Timbri, loghi e bordi
  di tabella che l'OCR restituisce come parole (molto più alti delle righe
  o con caratteri larghissimi) restano esclusi. Le zone restano segnalate
  da verificare. Vale in tutte le modalità OCR, non solo nel profilo
  Scansioni. Costo misurato su pagine di prova: circa due parole comuni
  annerite in più ogni cento.
- **Indirizzo coperto per intero.** Si copriva il civico e il CAP ma non il
  nome della via ("via ***** n. **" lasciava leggere la strada). Ora si
  copre anche il nome; resta leggibile solo "via", "piazza" e simili.
- **Coordinate bancarie in tabella.** Nelle caselle CIN/ABI/CAB/conto l'OCR
  spezza il numero di conto e l'IBAN non veniva più riconosciuto: ora sì,
  quando CIN, ABI e CAB sono al loro posto. Si riconosce anche il numero di
  conto dopo la sua etichetta ("conto n.", "c/c", "conto corrente"), che
  negli estratti conto compare senza IBAN: rientra nella casella IBAN.
- **Scansioni difficili ripulite prima dell'OCR.** Sui moduli il testo
  battuto sopra le righe puntinate veniva saltato; sulle stampe ad aghi e
  sulle pagine stampate in piccolo l'OCR restituiva parole sbagliate o solo
  rumore, senza alcun avviso, perché non restava "testo non letto". Ora, se
  la lettura lascia testo fuori o è debole (poche parole lette con
  sicurezza), il profilo Scansioni rilegge la pagina dopo aver tolto le
  righe dei moduli, e poi a metà risoluzione con i puntini degli aghi
  fusi in tratti pieni; tiene la lettura migliore, misurata sempre
  sull'immagine originale. Riconosciuto anche l'IBAN a gruppi di quattro
  letto con qualche carattere sbagliato. Le pagine difficili richiedono
  più tempo.
- **Data di nascita nei moduli.** "MOSER ADRIANO N. 12/3/58" (anche con i
  puntini della riga letti come punti) ora è riconosciuta; "sentenza n.",
  "fattura n.", "prot. n." e simili restano numeri di atti.

### Changed
- **Aggiornare è più semplice.** Su Mac l'installazione e gli aggiornamenti
  mettono sul Desktop l'icona "Aggiorna Anonimizzatore PDF": un doppio clic
  apre il Terminale e porta il programma all'ultima versione, senza scrivere
  comandi. Su Windows "Verifica aggiornamenti" mostra il link diretto
  all'installer della nuova versione (solo se è un allegato di questo
  repository) invece della pagina della release. In entrambi i casi l'app
  spiega i passi per il sistema in uso; continua a non scaricare né
  eseguire nulla da sola.

## [2.3.1] - 2026-12-01

### Security
- **Scansioni con ombra o luce non uniforme.** Su una pagina con un lato
  in ombra (rilegatura, foto fatta col telefono) l'OCR leggeva solo la
  parte chiara: i dati della parte scura restavano in chiaro e nessun
  avviso lo segnalava, in tutte le modalità OCR. Ora l'app controlla
  sull'immagine se resta testo fuori dalle parole lette; se sì, rilegge
  la pagina dopo averla ripulita (fondo uniforme, puntini rimossi,
  inclinazione ristimata) e segnala tra le zone da verificare ciò che
  ancora non è stato letto. Firme, tabelle, timbri e loghi non contano
  come testo non letto.
- **Data di nascita nelle scansioni.** L'OCR legge spesso "l'11/08/1975"
  come "1'11/08/1975": la data dopo l'articolo eliso non veniva
  riconosciuta. Ora viene oscurata anche in queste forme, e anche quando
  lo sporco della scansione lascia segni attorno a "nato a".
- **IBAN letto male.** Se l'OCR scambia una lettera dell'IBAN con una
  cifra ("IT42L…" letto "IT421…") le cifre di controllo non tornano e
  l'IBAN restava in chiaro senza avvisi. Un IBAN italiano viene ora
  riconosciuto dalla forma (scritto di seguito, a gruppi di quattro o
  per componenti) anche quando il controllo non torna.

### Added
- **Ripresa di un lotto interrotto.** `batch ... --riprendi` continua nella
  stessa cartella di destinazione: salta gli originali già nel riepilogo,
  non riusa i numeri dei file e rifiuta opzioni diverse da quelle del
  lotto interrotto. Con Ctrl+C il comando si ferma in ordine e indica come
  riprendere.

## [2.3.0] - 2026-11-27

### Added
- **Scansioni e documenti misti.** L'OCR compensa rotazione e inclinazione, riprova sulle letture incerte e analizza anche i timbri e le immagini piccole nelle pagine con testo selezionabile. Le zone con lettura ancora dubbia sono indicate per pagina e posizione.
- **Anonimizzazione da cartella.** Il comando `batch` elabora un PDF alla volta, anche nelle sottocartelle, con nomi di uscita neutri e un riepilogo riservato. Le copie con avvisi finiscono in `da_verificare`. Il profilo Scansioni è predefinito per la cartella quando Tesseract è disponibile.

### Fixed
- Lo ZIP include soltanto i PDF con redazioni rilevate e senza avvisi di analisi. L'app avverte anche quando l'OCR non ricava parole utilizzabili.
- Caricare un altro PDF con lo stesso nome e la stessa dimensione invalida correttamente il risultato precedente.

## [2.2.0] - 2026-11-18

Correzioni dell'audit del 17 novembre 2026: il PDF prodotto contiene
solo ciò che l'analisi ha visto.

**Prima di aggiornare un server Windows** fermare l'attività
"AnonimizzatorePDF Server": l'elenco delle librerie cambia e il setup
ricostruisce l'ambiente dell'app (dalla 2.2.0 il setup prova a fermarla
e riavviarla da solo).

### Security
- **A1 — Campi modulo.** I valori digitati in un PDF compilabile
  restavano nel file, estraibili, mentre il riepilogo li dichiarava
  ripuliti: lo svuotamento non aveva effetto. Ora i campi diventano
  testo della pagina prima dell'analisi e vengono oscurati come il
  resto; nomi dei campi, suggerimenti, dati XFA e firme digitali non
  vengono copiati. Il file prodotto non è più compilabile.
- **A2 — Scansioni con testo digitale a margine.** Una pagina-immagine
  con una riga di testo vero (timbro di deposito, protocollo) veniva
  trattata come testuale e usciva interamente in chiaro. In modalità
  Automatica una grande immagine con quasi nessuna parola sopra ora
  passa dall'OCR, qualunque sia la quantità di testo sulla pagina.
- **A3 — Errore su una pagina.** Se l'analisi o l'OCR di una pagina
  andava in errore, la pagina finiva nel PDF senza oscuramenti e
  l'esito restava "completato". Ora esce nera, compare nel report e in
  un avviso che resta a schermo.
- **A4 — Livelli nascosti.** Il contenuto di un livello spento non
  veniva analizzato ma nel PDF prodotto diventava visibile. Ora i
  livelli vengono resi visibili prima dell'analisi.
- **A5 — Pagine ritagliate.** Il testo fuori dal ritaglio restava nel
  file. Ora si analizza l'intera pagina fisica; la pagina prodotta
  resta ritagliata come l'originale. Se una pagina ritagliata non si
  riesce a estendere, l'app lo segnala con un errore invece di tacere.
- **A6 — Link.** Restavano nelle pagine senza redazioni (per esempio
  un `mailto:` con nome e cognome). Non vengono più copiati.
- **A8 — ZIP senza la chiave.** "Scarica tutto" metteva nello stesso
  archivio i PDF pseudonimizzati e le tabelle di accoppiamento. Ora
  contiene solo i PDF.
- **A11 — Pulizia finale.** Se la rimozione di metadati, commenti o
  allegati fallisce, il documento non viene prodotto.

- **B1 — Cognomi uguali a parole comuni.** "Mario Piazza", "Giuseppe
  Giudice", "Anna Corso", "Rosa Italiano", "Giovanni Re", "Hu Wei": il
  filtro contro i falsi positivi tagliava il cognome e lo lasciava in
  chiaro. Ora, in un nome di due parole, la parola comune (con
  l'iniziale maiuscola) o di due lettere resta nel nome. Questi cognomi
  non vengono propagati da soli al resto dell'atto — coprirebbero ogni
  "Piazza" e ogni "Giudice" — ma vengono elencati in un avviso.
- **B2 — Nomi vicino a una citazione.** Bastava un "Trib.", un "Cass."
  o un "in causa" entro 90 caratteri perché il nome di una parte non
  venisse oscurato ("Trib. Trento, R.G. 123/2024 - ricorrente …", "la
  chiamata in causa di …"). I marcatori nazionali ora valgono solo per
  luoghi e date subito dopo il marcatore; per le persone restano i soli
  precedenti europei. Dopo "autovettura" si escludono solo marche e
  modelli noti, non più il nome del conducente.
- **B3 — Date di nascita.** Riconosciute anche "nato a Roma
  l'11/08/1975", i toponimi con particelle o abbreviazioni ("Bassano
  del Grappa", "S. Giovanni in Persiceto", "Bolzano/Bozen"), "nato/a",
  "n. a" e l'etichetta "Data di nascita:".
- **B4 — Termini specifici.** Un apostrofo tipografico, una forma elisa
  ("dell'Amico"), un doppio cognome o un trattino isolato bastavano a
  non trovare il termine, senza alcun avviso. Ora queste varianti
  vengono trovate e i termini senza riscontro sono segnalati.
- **B5 — Numero civico e CAP.** Con "Località e indirizzi" vengono
  oscurati anche il civico dopo il nome della via e il CAP che lo segue.
- **B6 — Telefoni italiani.** Il riconoscitore predefinito non copriva
  l'Italia: alcuni cellulari senza +39 restavano in chiaro.

### Fixed
- **C1 — Parole delle righe vicine cancellate.** Con interlinea
  stretta, o con caratteri dal riquadro alto, la redazione cancellava
  anche parole non sensibili sopra e sotto, lasciando spazi bianchi.
  Il testo ora viene rimosso con una fascia centrale stretta e il
  riquadro nero si disegna a parte, a piena altezza. Il testo ruotato
  o in diagonale (timbri, filigrane, pagine scritte di lato) viene
  rimosso con l'intero riquadro. Dopo la rimozione un controllo
  cerca i caratteri rimasti sotto i riquadri e li ripassa; se del
  testo resta comunque, la pagina esce nera e viene segnalata.
- **C3 —** La rimozione di JavaScript azzerava qualunque oggetto il
  cui testo contenesse "/JS", per esempio un carattere chiamato
  `JSABCD+Helvetica`. Ora guarda le chiavi dell'oggetto.
- **PDF protetti o illeggibili:** messaggio chiaro al posto della
  traccia d'errore; gli altri documenti del lotto vengono elaborati.
- **Risultati non aggiornati:** cambiando categorie, termini o
  modalità dopo un'elaborazione restavano a schermo i download del
  giro precedente. Ora vengono invalidati.
- Due file con lo stesso nome nello stesso lotto non danno più errore.

### Changed
- **Avvisi che restano a schermo.** Pagine non analizzate, scansioni
  non lette e immagini non passate dall'OCR sono elencate per numero
  di pagina accanto al download, e non spariscono al primo clic.
  L'avviso sulle immagini scatta dal 2% della pagina (prima dal 5%).
- **A9 — Nome del file.** Se il nome del file originale contiene un
  dato oscurato nel documento ("Ricorso Rossi c. Bianchi.pdf"), il PDF
  viene scaricato con un nome neutro.
- **Soglia di confidenza** limitata a 0,60: oltre si spegnevano intere
  categorie (targhe, codici fiscali letti male, da 0,90 tutti i nomi).
- **Propagazione dei nomi** estesa ai cognomi con apostrofo o trattino
  e alle forme elise ("dell'Alonzi"); le pagine con molte parole OCR
  lette male vengono segnalate.
- La tabella di accoppiamento in CSV neutralizza le celle che un
  foglio di calcolo eseguirebbe come formula.
- `redact_pdf` restituisce anche gli avvisi (`pdf, log, mapping,
  avvisi`) e solleva `DocumentoNonElaborabile` per i PDF che non si
  possono trattare in modo sicuro.
- PyMuPDF 2.x non è supportato (dopo una redazione sposta il testo
  che segue sulla riga): `requirements.txt` lo esclude e, se l'app si
  trova comunque a girare con una versione fuori dall'intervallo
  provato, lo dice con un avviso in cima alla pagina.
- PyMuPDF minimo 1.24.5. **Windows:** l'elenco delle librerie cambia,
  quindi l'aggiornamento ricostruisce l'ambiente; in modalità server
  fermare prima l'attività "AnonimizzatorePDF Server".

### Fixed (installazione e rilascio)
- **F1 — Mac: librerie fuori dai limiti.** `installa.sh` aveva un
  proprio elenco di librerie, senza i limiti di `requirements.txt`: un
  Mac appena installato riceveva PyMuPDF 2.x e Pillow 13, versioni che
  il progetto esclude. Ora legge `requirements.txt`, come Windows e
  `aggiorna.sh`. Il modello linguistico si scarica dal rilascio
  ufficiale con impronta SHA256 verificata, come su Windows.
- **F2 — Mac: "installazione completata" anche in caso di errore.** Lo
  stato dei comandi era quello di `tee`: un `pip` o un download falliti
  non fermavano nulla. Ora lo script si ferma al primo errore con un
  messaggio chiaro, e verifica che le librerie lavorino insieme e che
  Tesseract abbia l'italiano.
- **Mac: `aggiorna.sh`** porta all'ultima versione *rilasciata* (prima
  scaricava il ramo `main`, quindi anche modifiche non ancora
  rilasciate), riprende un aggiornamento delle librerie interrotto a
  metà e rigenera l'icona sul Desktop.
- **Mac: icona sul Desktop** funziona anche se la cartella ha un
  apostrofo nel nome, trova Tesseract anche se Homebrew non è nel PATH
  e riporta la versione vera. Si può ricreare con `crea-icona.sh`.
- **Richiesta dell'email al primo avvio:** Streamlit si fermava in
  console a chiedere un indirizzo, che avrebbe inviato ai propri
  server. Disattivata negli avvii di Windows e Mac.
- **Build dell'installer:** compila sempre dal tag indicato e non
  sostituisce più l'exe di una release già pubblicata. La mail di
  notifica aspetta che l'installer sia allegato e non parte per le
  pre-release.
- `windows/README-UTENTE.txt` riportava "scrivi a: [inserire email]".

### Changed (rete, file temporanei, documentazione)
- **Nessuna chiamata di rete durante l'analisi.** Il riconoscitore di
  email scaricava, al primo uso, l'elenco dei suffissi di dominio da
  `publicsuffix.org`. Ora usa la copia inclusa nella libreria, senza
  rete e senza cache. L'unica connessione resta la verifica degli
  aggiornamenti, su richiesta.
- **File temporanei dell'OCR** in una cartella dedicata all'app; quelli
  rimasti da un'esecuzione interrotta vengono cancellati al riavvio.
- **OCR senza italiano:** se Tesseract non ha la lingua italiana, l'app
  lo segnala accanto al risultato invece di procedere in silenzio.
- **Server Windows:** il setup ferma l'attività prima di ricostruire
  l'ambiente e la riavvia alla fine; il collegamento punta a
  `127.0.0.1`. Il README del server spiega i rischi dell'account SYSTEM,
  delle cartelle scrivibili e della doppia icona, e corregge l'ordine
  dei passaggi di aggiornamento.
- **Documentazione allineata:** privacy (unica connessione, file
  temporanei), FAQ ("il testo può essere recuperato?", più documenti),
  versioni supportate, architettura, guida per chi contribuisce (test,
  solo dati di fantasia), guida Mac (aggiornamento) e guida al rilascio,
  riscritta sulla procedura reale.

### Added
- **Test automatici in CI** (`.github/workflows/test.yml`): a ogni PR
  la suite completa con la versione minima e con l'ultima di PyMuPDF,
  il confronto delle tre copie di `app.py` e i controlli di rilascio
  (ora anche versione coerente tra `app.py`, installer e changelog).
- **Prova di installazione su Mac** in CI: esegue `installa.sh`,
  verifica le librerie, avvia l'app e fa girare la suite nel suo
  ambiente. La prova Windows ora esegue la suite nell'ambiente
  installato e parte anche quando cambiano l'app o le librerie.
- Test dell'intero percorso (`tests/test_percorso_completo.py`): dal
  PDF d'ingresso al PDF prodotto, cercando i dati nel testo, nei byte
  e nell'immagine. Test dell'interfaccia (`tests/test_interfaccia.py`).

### Changed
- Altri due esempi nei commenti, nei test e in questo changelog (una
  targa e un numero di telefono) sostituiti con dati di fantasia.

## [2.1.7] - 2026-11-17

Prime correzioni dell'audit del 17 novembre 2026.

### Security
- **NET-01 — L'app era raggiungibile dalla rete locale.** Avviata
  dall'icona (Windows e Mac), Streamlit ascoltava su tutte le
  interfacce: chiunque sulla stessa rete poteva aprire l'app sulla
  porta 8501, senza password. Ora `AnonimizzatorePDF.bat`, `avvia.sh` e
  il launcher creato da `installa.sh` passano
  `--server.address 127.0.0.1`: l'app risponde solo dal computer su cui
  gira. La modalità server lo faceva già.
  **Copie Mac già installate:** l'icona sul Desktop ha il comando
  scritto dentro e non si aggiorna da sola. Con una copia `git clone`
  basta lanciare `./aggiorna.sh` due volte: la prima scarica la nuova
  versione, la seconda corregge l'icona. Con una copia zip, o per fare
  subito, basta questo comando nel Terminale:
  `sed -i '' 's/--server.headless false/--server.headless false --server.address 127.0.0.1/' ~/Desktop/"Anonimizzatore PDF.app"/Contents/MacOS/launch`

### Changed
- **Solo dati di fantasia.** Nomi, codici fiscali, indirizzi e numeri
  di rapporto usati come esempi nei commenti del codice, nei test, nel
  README e in questo changelog sono stati sostituiti con dati
  inventati. La logica dell'app non cambia.
- **Notifica di rilascio:** gli indirizzi di mittente e destinatario
  si leggono dai secret del repository (con le variabili come ripiego)
  e non compaiono più nei log di GitHub Actions.
- `.gitignore` copre i prodotti di `mac/installa.sh` (log, icona,
  cartella `.app`).

## [2.1.6] - 2026-11-11

### Fixed
- **DEP-03 — L'app si fermava sulla tabella dei risultati.** Streamlit
  installa da sé pyarrow, che non era bloccata: pyarrow 26 (novembre
  2026) richiede NumPy 2, mentre il progetto tiene NumPy 1.x per spaCy
  3.7. Su un'installazione nuova l'app si interrompeva su
  `st.dataframe` con "pyarrow requires NumPy 2.0 or newer". pyarrow ora
  è bloccata a `<26` in `requirements.txt` e negli installer Mac e
  Windows; le versioni dalla 21 alla 25 sono verificate con NumPy 1.26.
  Il blocco va tolto insieme a quello di NumPy, passando a spaCy 3.8.

### Changed
- La verifica finale degli installer Mac e Windows carica anche pyarrow,
  così un'incompatibilità come questa emerge in installazione e non
  all'apertura dell'app.

## [2.1.5] - 2026-10-25

Segnalazione di un avvocato su una sentenza in materia di sinistro: cinque
dati rimasti in chiaro e la proposta di oscurare le date di nascita.

### Fixed
- **R-25 — La casella "Date" non oscurava nulla.** Per l'italiano
  nessuno produceva entità "data": il riconoscitore di date di Presidio
  esiste solo per l'inglese e il modello italiano di spaCy non ha la
  categoria. Le poche date trovate venivano poi scartate dal filtro
  pensato per i nomi, che tiene solo le parole con almeno tre lettere.
  Il nuovo `ItDateRecognizer` riconosce le date numeriche (gg/mm/aaaa,
  gg.mm.aa) e con il mese in lettere ("20 maggio 2026"); le date dentro
  le citazioni giurisprudenziali restano leggibili. Sulla sentenza della
  segnalazione, con la casella attiva, ora vengono oscurate 86 date.
- **R-28 — Targhe introdotte da "tg.".** L'abbreviazione usata nelle
  sentenze non era tra le parole-spia: la targa di un mezzo agricolo,
  che non ha il formato delle auto, restava visibile. Dopo "tg." ora si
  riconosce qualsiasi formato di targa.
- **R-29 — Testimoni.** Dopo "teste", "testimone", "testi" si riconosce
  il nome completo: il NER prendeva solo il nome e lasciava in chiaro
  il cognome scritto in maiuscolo. Il nome si propaga poi al resto
  dell'atto.
- **R-30 — Località.** Dopo "località", "loc.", "frazione", "regione",
  "contrada" si riconosce il toponimo, anche tra virgolette: i nomi
  rurali e dialettali non sono nel vocabolario del NER.

### Added
- **R-26 — Date di nascita** (casella "Date di nascita", **attiva** di
  default). Oscura solo la data che segue "nato/nata/nati", anche con il
  luogo ("nato a Trento il 10/01/1980"); le date dei fatti e delle
  udienze restano leggibili. Accolta la proposta dell'avvocato.
- **R-27 — Numeri di polizza** (casella "Numeri di polizza",
  **disattivata** di default). Oscura il codice dopo "polizza n." o
  "n. polizza"; servono almeno quattro cifre, così "massimale di
  polizza" o "polizza RC" non producono nulla.
- La casella "Date" diventa "Tutte le date", per distinguerla dalla
  nuova "Date di nascita".

### Changed (notifica)
- La mail di notifica dice **quanto impiega l'aggiornamento**: confronta
  l'elenco delle librerie con la versione precedente e, se cambia
  (l'installer ricostruisce l'ambiente Python), avvisa che servono circa
  15 minuti e la connessione a internet; altrimenti circa un minuto.

### Fixed (installazione)
- **DEP-02 — Nuova rottura dalle dipendenze esterne.** Il test su
  Windows reale di questa versione ha fermato la release: preshed
  3.0.14, una libreria in C di spaCy uscita negli ultimi giorni, rompe
  il caricamento del modello italiano ("OverflowError: Python int too
  large to convert to C ssize_t"). Riprodotto anche su Mac e isolato
  cambiando una libreria alla volta. Come per DEP-01 riguardava ogni
  installazione nuova, **comprese la 2.1.4 e la 2.1.3 pubblicate**. Ora
  preshed è bloccato alla 3.0.13 e cymem, murmurhash, srsly e blis hanno
  un tetto alle versioni verificate.

### Verifica
Sulla sentenza della segnalazione, con le impostazioni di default più i
numeri di polizza, tutti e cinque i dati sono ora oscurati e le date
del sinistro e delle udienze restano leggibili. Su altri tre documenti
reali nessuna redazione nuova oltre a quelle attese. 30 test nuovi,
250 verdi. I test usano solo dati di fantasia.

## [2.1.4] - 2026-10-23

Tre problemi segnalati da un avvocato su lettere bancarie di messa in
mora, comunicazioni di cessione del credito e avvisi di ricevimento:
"si vedono ancora i nomi delle parti, che sono evincibili anche dalle
firme".

### Fixed
- **R-22 — Destinatari in maiuscolo nei blocchi indirizzo.** In questi
  documenti le parti compaiono solo nell'indirizzo, in maiuscolo
  ("SIG.RA ROSSI ANNA / CONTRADA ... / 38060 BORGOVERDE"), e il NER
  statistico non riconosce i nomi in maiuscolo. Senza un'occorrenza
  scritta normalmente altrove, neppure la propagazione poteva aiutare.
  Il nuovo `ItRecipientNameRecognizer` riconosce la struttura
  dell'indirizzo invece del nome: una sequenza di parole maiuscole è un
  destinatario se è seguita a breve da una parola d'indirizzo (VIA,
  CONTRADA, PIAZZA, CORSO...) o preceduta da un appellativo o
  un'etichetta (SIG.RA, SPETT.LE, PREG.MO, DESTINATARIO, "intestato
  a"). Enti, città dopo il CAP, nomi di vie e destinatari "c/o" sono
  esclusi. Riconosciuto una volta, il nome si propaga al resto del
  documento.
  La particella dei cognomi composti ("DE LUCA") non viene più tolta dal
  nome: lasciava in chiaro un indizio sul cognome.
- **R-23 — Firme incollate come immagine nei PDF digitali.** L'opzione
  firme agiva solo sulle pagine scansionate: in una lettera generata
  dal gestionale con la firma scansionata in calce, la firma restava
  visibile, a meno di forzare l'OCR su tutto e perdere il testo. Ora,
  con l'opzione attiva, le immagini delle pagine digitali vengono
  analizzate con lo stesso rilevatore e le aree a mano oscurate, senza
  toccare il testo della pagina.
- **R-24 — Scritte a mano sulle righe prestampate.** Sulle cartoline di
  ritorno, e nei campi "Firme: ____" dei contratti, la scrittura a mano
  poggia su una riga stampata: tratto e riga formavano un pezzo unico,
  scartato come cornice dalla regola introdotta nella 2.1.3. Ora le
  righe dritte lunghe vengono tolte prima dell'analisi. Sul contratto di
  mutuo di prova questo copre la firma "Firme: ...", che la 2.1.3
  lasciava in chiaro, ed elimina un falso positivo su un paragrafo di
  testo.
- Il lessico delle cessioni di crediti ("Banca Cedente", cessionaria)
  non viene più scambiato per nomi di persona.
- **DEP-01 — Installazione da zero rotta da dipendenze esterne.** Il
  test su Windows reale, partito con questa versione, ha rivelato che
  dall'uscita di numpy 2.4 e pandas 3.1 (ottobre 2026) pip installava
  una combinazione incompatibile con thinc 8.2, il motore di spaCy 3.7:
  l'installazione si fermava alla verifica finale con "numpy.dtype size
  changed". Riguardava qualunque installazione nuova, **compresa la
  2.1.3 già pubblicata**; le installazioni esistenti non erano toccate.
  numpy, pandas e thinc sono ora bloccati alle versioni verificate, in
  `requirements.txt`, nell'installer Windows e in quello per Mac.
  Su Windows la lista dei pacchetti cambia, quindi chi aggiorna
  ricostruisce l'ambiente Python una volta (circa 15 minuti, serve la
  connessione).

### Changed
- Il test di installazione su Windows reale gira anche **ogni lunedì**,
  senza modifiche al codice, per cogliere in anticipo i cambiamenti
  delle dipendenze su PyPI.

### Verifica
Sui tre documenti segnalati, con la 2.1.4 i destinatari in maiuscolo
sono oscurati in tutte le lettere e ricevute, e lo stesso vale per la
firma digitale del doc 7 e per l'indirizzo scritto a mano sulla
cartolina del doc 6. Sul contratto di mutuo di prova le 22 pagine di
solo testo restano identiche. 22 test nuovi, 220 verdi.

## [2.1.3] - 2026-10-08

Due difetti dell'oscuramento delle firme (R-20), emersi preparando la
guida 2.1 e verificati sul contratto di mutuo che aveva originato la
funzione.

### Fixed
- **R-21 — Pagine intere oscurate per una cornice.** Un riquadro con
  bordo attorno al testo, frequente negli atti bancari, veniva preso per
  inchiostro a mano: con l'opzione firme attiva la 2.1.2 oscurava
  l'intera pagina 32 del contratto di prova. Ora le componenti fatte
  per metà o più di linee dritte (cornici, griglie di tabelle) vengono
  escluse. Lo svolazzo dritto sotto una firma non basta a farla
  scambiare per una linea: le righe della stessa linea si contano una
  volta sola.
- **R-21 — Firme scambiate per testo stampato.** Sopra una firma
  Tesseract a volte "legge" parole inesistenti ("ANTON" con
  confidenza 52%, in un riquadro alto come quattro righe di testo).
  Prese per buone, facevano passare la firma per stampa e la firma
  restava visibile. Ora le parole OCR con proporzioni impossibili per un
  testo stampato (altezza o larghezza per carattere oltre 3,5 volte
  quelle tipiche della pagina) non contano come prova di stampa.

### Verifica
Sul contratto di mutuo (33 pagine): le firme delle pagine 23-33
restano coperte, le 15 pagine di solo testo restano pulite e la pagina
15 perde un falso positivo. Cinque nuovi test di regressione.

## [2.1.2] - 2026-10-07

Terzo giro sull'installazione Windows del server Advais. Con la 2.1.1
il setup si fermava ancora con "Python 3.12 risulta installato ma non
è utilizzabile". Questa volta la correzione è stata verificata **su
Windows reale**, riproducendo il guasto del server, prima di essere
consegnata.

### Verificato su Windows reale
Nuovo test automatico (`.github/workflows/test-installazione-windows.yml`):
compila l'installer, lo esegue in modalità silenziosa come farebbe un
amministratore e controlla che il setup arrivi in fondo con Python 3.12
funzionante **per tutti gli utenti**. Quattro scenari:

| Scenario | Situazione | Esito |
|---|---|---|
| pulito | nessun Python | installazione completa |
| funzionante | Python 3.12 sano | riusato, non toccato |
| fantasma | registrazione presente, cartella di Python cancellata — **il caso del server** | riparato in 16 s |
| rotto | cartella presente, `python.exe` danneggiato | riparato in 29 s |

Negli ultimi due il test verifica prima di aver riprodotto il guasto
del server (l'installer di Python rilanciato esce con 0 in un secondo
senza ripristinare nulla). Il test parte da solo a ogni modifica della
cartella `windows/`.

### Fixed
- **PY-09 — La riparazione automatica non risolveva il caso del
  server.** Il test ha mostrato che, quando la cartella di Python è
  stata cancellata, Windows Installer considera i pacchetti ancora
  "presenti": la reinstallazione diventa una modifica che non scrive
  nulla, e la disinstallazione fallisce con 1603 in un secondo. La
  riparazione della 2.1.1 — e quella inizialmente prevista per questa
  versione — non avrebbero mai funzionato sul server. Ora il setup
  esegue prima `/repair`, che riscrive i file mancanti, e solo se non
  basta disinstalla e reinstalla.
- **PY-07 — La riparazione dipendeva dalla diagnosi.** La 2.1.1
  ripuliva Python solo se riconosceva una registrazione "fantasma"; sul
  server quel riconoscimento non è scattato. Ora la riparazione parte
  sempre quando dopo l'installazione manca un interprete funzionante.
  Un Python sano non viene mai toccato: la ricerca lo trova prima.
- **PY-10 — Riparazione per il solo utente corrente.** Senza
  `InstallAllUsers=1` la riparazione reinstallava Python nel profilo di
  chi stava installando: il setup riusciva, ma sul server gli altri
  utenti non avrebbero potuto avviare l'applicazione. Ora riparazione e
  disinstallazione usano le stesse proprietà dell'installazione, e il
  log avvisa se l'interprete in uso è comunque nel profilo di un utente.
- **PY-08 — Log dell'installer di Python mai scritto.** Il percorso
  `C:\Program Files\...\python-install.log` arrivava all'installer
  spezzato in due dallo spazio, perché `Start-Process` non quota gli
  argomenti: il log finiva in un file `C:\Program` e quello indicato
  nei messaggi d'errore, dalla 2.0.2 in poi, non è mai esistito. Ora
  ogni operazione scrive il proprio log (`python-installa.log`,
  `python-ripara.log`, `python-disinstalla.log`).
- **ENV-01 — Setup interrotto se lanciato da PowerShell 7.** La
  PowerShell 5.1 dello script ereditava il `PSModulePath` della 7 e non
  trovava più `Get-FileHash`. Ora riparte da quello di macchina.
- **Ricerca e diagnosi dell'interprete.** Ogni 3.12 dichiarata è
  classificata *ok / assente / non avviabile*, con codice di uscita e
  messaggio di Windows nel log; registro letto nelle viste a 64 e 32
  bit; elenco del launcher letto anche da stderr; il log riporta la
  durata dell'installer di Python (un "successo" in 3 secondi rivela
  che non ha scritto nulla).
- **VER-01 — Versione sbagliata nei log.** Era scritta a mano nello
  script, ferma alla 2.0.2. Ora la passa l'installer.
- Il messaggio d'errore finale indica il rimedio manuale corretto:
  eseguire l'installer di Python 3.12.8 e scegliere *Repair*.

### Added
- **SIL-01 — Installazione silenziosa** per gli amministratori:
  `AnonimizzatorePDF-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`
  installa senza alcuna finestra in attesa di un clic.

### Changed
- `windows/tests/test-python-discovery.ps1`: 18 casi, incluso il flusso
  di riparazione (installa → ripara → disinstalla e reinstalla).

## [2.1.1] - 2026-10-06

Secondo giro di correzioni all'installazione su Windows Server,
sempre dal responsabile IT di Advais: il setup si fermava con "Python
3.12 risulta installato ma non è utilizzabile".

### Fixed
- **PY-05 — Registrazione di Python 3.12 "fantasma".** Sul server
  Windows dichiarava Python 3.12 installato in
  `C:\Program Files\Python312` — sia nel registro sia nel launcher
  `py -0p` — ma lì non c'era alcun `python.exe` (errore `0x80070002`,
  file non trovato). In quello stato l'installer ufficiale considera la
  versione già presente, non scrive nulla ed esce con codice **0 in tre
  secondi**: il setup credeva di aver installato Python e falliva
  immediatamente dopo, perché l'interprete non esisteva.
  Ora i percorsi dichiarati vengono verificati **senza eseguirli** e,
  quando puntano al vuoto, la registrazione viene riconosciuta come tale.
- **PY-06 — Riparazione automatica, una volta sola.** Rilevata la
  registrazione fantasma, il setup disinstalla la voce rotta e
  reinstalla Python da zero, poi riprova. L'operazione avviene
  esclusivamente in quello stato dimostrabilmente guasto, mai su
  un'installazione funzionante.
- **PY-04 — Alias di esecuzione app scambiati per interpreti.** I
  segnaposto da zero byte in
  `%LOCALAPPDATA%\Microsoft\WindowsApps\python.exe` venivano eseguiti
  durante la ricerca dell'interprete e rispondevano con
  *"Failed to launch ... This may be a corrupt install or a system
  configuration issue"*: decine di righe di errore che rendevano i log
  illeggibili e sembravano la causa del guasto invece che un effetto.
  Ora quei percorsi vengono riconosciuti e saltati.
- **Messaggio d'errore finale rifatto.** Prima diceva solo «se il
  sistema ha chiesto un riavvio, riavvia il server»: un consiglio
  inutile per questa causa. Ora il messaggio distingue i due casi e
  indica il rimedio esatto —
  *cartella assente* → registrazione rimasta da una disinstallazione
  manuale, da rimuovere da Impostazioni › App installate;
  *cartella presente ma senza `python.exe`* → con ogni probabilità
  l'antivirus lo ha messo in quarantena, da ripristinare o escludere.

### Added
- `windows/tests/test-python-discovery.ps1`: test della ricerca
  dell'interprete con registro e launcher simulati. Gira su qualsiasi
  piattaforma e riproduce il guasto del server.

## [2.1.0] - 2026-10-06

Tre problemi segnalati su un contratto di mutuo notarile scansionato
di 33 pagine: codici fiscali rimasti in chiaro, nomi in maiuscolo non
oscurati, firme autografe leggibili.

### Fixed
- **R-18 — Codice fiscale scritto a gruppi non veniva riconosciuto.**
  Gli atti notarili dattiloscritti scrivono "VRD NNA 81A41 H501X"
  invece di "VRDNNA81A41H501X"; su PDF scansionati l'OCR restituisce
  quei gruppi come parole separate, e il recognizer predefinito di
  Presidio — che pretende 16 caratteri attaccati — non trovava nulla.
  Il nuovo `ItSpacedFiscalCodeRecognizer` ricompone i token adiacenti
  (spazi o a capo) e ne verifica la struttura; quando torna anche il
  carattere di controllo lo score sale a 0.95.
  Nota: il recognizer di Presidio assegna 0.3 anche alla forma
  attaccata, **sotto la soglia predefinita del 40%** — quindi i codici
  fiscali potevano sfuggire anche scritti correttamente.
- **R-19 — La propagazione dei nomi era spenta sui PDF interamente
  scansionati.** Le pagine OCR venivano analizzate e redatte in un
  colpo solo, nella seconda passata: non contribuivano quindi al set
  di nomi propagato a tutto il documento (R-04). In una scansione —
  dove *nessuna* pagina è testuale — quel set restava vuoto. Risultato:
  un nome letto correttamente a pagina 2 non veniva oscurato a pagina
  27, dove compariva in MAIUSCOLO e il NER statistico lo mancava
  (spaCy etichetta "MONTEVERDI ANNA MARIA" come ORGANIZATION, non
  PERSON). Ora `analyze_scanned_page()` e `apply_scanned_redactions()`
  sono separate e le pagine OCR partecipano alla prima passata come
  quelle testuali. L'OCR resta eseguito **una volta sola**.
  Di conseguenza anche R-10 (magistrati), R-13/R-14 (città e società)
  e R-17 (ragione sociale intera) ora funzionano sulle scansioni.
- **Intestazioni dei piani di ammortamento scambiate per luoghi.**
  "Rata", "Importo", "Quota", "Scadenza", "Totale" e simili sono ora
  in stoplist.

### Added
- **R-20 — Oscuramento delle firme autografe** (opzione nella sidebar,
  disattivata di default). Una firma è un'immagine: nessun OCR legge il
  corsivo, quindi nessuna entità veniva mai rilevata — eppure le firme
  in calce rivelano esattamente i nomi che il resto del documento
  oscura. Il rilevamento è grafico e senza modelli: cerca le componenti
  connesse di inchiostro grandi, rade e non coperte da parole lette
  dall'OCR, poi le raggruppa per vicinanza. Copre anche timbri,
  sigle e annotazioni a margine.
  È un'euristica, perciò l'opzione è opt-in e l'interfaccia avverte di
  verificare il risultato: può coprire anche loghi o grafici, e su
  stampe molto sbiadite che l'OCR non legge può oscurare qualche
  parola stampata (sbaglia verso l'eccesso di oscuramento, non verso
  il difetto). Funziona sulle pagine passate per OCR: per usarla su un
  PDF testuale con firme scansionate, scegliere "Forza OCR su tutto".

### Changed
- La prima passata ora mostra l'avanzamento dell'OCR, che è la fase
  lenta; la seconda si limita al disegno delle redazioni.

## [2.0.2] - 2026-09-29

Correzione dell'installazione su Windows Server, segnalata dal
responsabile IT: errore "sulla parte Python", persistente anche dopo
aver installato Python manualmente.

### Fixed
- **PY-01 — Python già presente non veniva riconosciuto.** Il setup
  cercava l'interprete solo tramite il launcher `py -3.12`: se Python
  era stato installato a mano, dal Microsoft Store o senza launcher,
  risultava assente. Il setup tentava allora di reinstallarlo e finiva
  in conflitto con quello esistente. Ora l'interprete viene cercato nel
  launcher, nel registro di sistema (per macchina e per utente), nei
  percorsi d'installazione standard e nel PATH; il percorso trovato
  viene poi usato per creare l'ambiente virtuale.
- **PY-02 — Codici di uscita dell'installer interpretati male.** Il
  codice `3010` (installazione riuscita, richiede riavvio) e `1638`
  (versione già presente) facevano fallire il setup pur non essendo
  errori. Ora sono gestiti correttamente; per gli errori veri il
  messaggio riporta il codice con la sua spiegazione e il percorso del
  log dell'installer Python, ora salvato in `logs\python-install.log`.
- **PY-03 — Versione sbagliata non segnalata.** Se sul sistema c'è
  Python ma non la 3.12 (per esempio 3.13 o 3.14), il log ora elenca le
  versioni presenti e spiega che serve specificamente la 3.12.
- **Variabili d'ambiente vuote non fanno più abortire il setup.** Con
  `ProgramFiles(x86)` o `LOCALAPPDATA` non valorizzate — possibile su
  Windows a 32 bit e in contesti di servizio — la composizione dei
  percorsi generava un'eccezione fatale.

### Added
- **Notifica email a ogni release** (`.github/workflows/notifica-release.yml`):
  alla pubblicazione di una release parte una mail via Resend.
  Attivabile anche manualmente su un tag esistente.
  La mail è una comunicazione operativa per il responsabile IT:
  istruzioni per aggiornare il server Windows (download, esecuzione
  sopra l'installazione esistente, riavvio dell'attività pianificata,
  verifica della versione) e impronta SHA256 del file.
  Configurazione tramite `RESEND_API_KEY` (secret), `NOTIFY_EMAIL` e
  `NOTIFY_FROM` (variabili di repository): l'indirizzo **non** è scritto
  nei file, perché il repository è pubblico. Se la configurazione manca,
  il job avvisa e termina senza far fallire la release.

## [2.0.1] - 2026-08-03

### Fixed
- **R-17 — Ragioni sociali su più parole non rilevate** (segnalato:
  "MONDI ITALIA SRL" restava in chiaro). Dalla forma giuridica il
  sistema risaliva alla sola parola precedente: con "MONDI ITALIA SRL"
  quella parola era "ITALIA", presente nella stoplist legale
  (Repubblica Italiana...), quindi veniva scartata e l'intera società
  non veniva mai rilevata. Ora dalla forma giuridica si risale l'intera
  catena di parole del nome, saltando i marcatori intermedi
  ("Findomestic Banca S.p.A." → protetto "Findomestic"). La forma
  giuridica resta leggibile.
- **Trim dedicato alle organizzazioni** (`trim_org_span`): sulle
  ragioni sociali non si applica più la stoplist pensata per le
  persone, che avrebbe amputato nomi legittimi ("Italia", "Nazionale",
  "Assicurazioni").
- **"Sezione Impresa"** dei tribunali non è più scambiata per una
  società: "impresa" era un marcatore societario troppo debole ed è
  stato rimosso; la ricostruzione del nome si ferma sulle parole della
  struttura giudiziaria (sezione, tribunale, corte, procura...).

### Note
Valutata e **scartata** l'ipotesi di richiedere a Presidio l'entità
`ORGANIZATION` in generale: sui provvedimenti reali produceva decine di
falsi positivi gravi (la Corte di giustizia dell'Unione Europea, le
Direttive CE, i numeri di registro "N.R.G.", i codici normativi
verrebbero oscurati). Il riconoscimento resta ancorato alla forma
giuridica, che è un segnale ad alta precisione.

## [2.0.0] - 2026-07-27

### Added
- **R-16 — Elaborazione di più documenti insieme:** si possono caricare
  fino a **5 PDF** per volta. Ogni documento viene elaborato con le
  stesse impostazioni, con avanzamento per file e risultati separati
  (report, download singolo) più un download **ZIP** con tutto.
- **Codici condivisi tra i documenti del fascicolo** (in modalità
  pseudonimizzazione, attivo di default con più file): la stessa
  persona riceve lo **stesso codice in tutti gli atti** e viene
  generata un'**unica tabella di accoppiamento**, con la colonna
  "Documenti" che indica dove compare ciascun codice. Disattivabile per
  trattare i documenti come indipendenti (tabelle separate).

### Changed
- `redact_pdf()` accetta un `assigner` esterno (`CodeAssigner`
  condiviso); senza, il comportamento è identico a prima.
- L'uploader accetta più file; il limite di 5 è esplicitato in UI e i
  file oltre il quinto vengono ignorati con avviso.

## [1.9.1] - 2026-07-22

Quinta iterazione di qualità, dal CSV di una comparsa di costituzione
(4/4 rilievi dell'utente risolti, R-15).

### Fixed
- **Lessico medico e assicurativo:** le diagnosi in maiuscolo
  ("FRATTURA A SCOPPIO DI D12") e i termini di polizza (Lucro
  cessante, Polizze, indennizzo, massimale, franchigia) non vengono
  più scambiati per luoghi o persone.
- **Ruoli tecnici:** "CTU", "CTP" non sono persone — il consulente
  (es. "Dott. Silvio Sartori") resta ovviamente redatto.
- **Intestazioni d'atto incollate ai nomi:** "Giulio Castellani
  COMPARSA [DI COSTITUZIONE]" → "Giulio Castellani"; "Avv.ti Andrea
  Morosini" → "Andrea Morosini" (che ora si unifica con le altre
  occorrenze in un solo codice).
- **Punteggiatura nelle propagazioni:** "Sartori," → "Sartori" nella
  tabella di accoppiamento.

## [1.9.0] - 2026-07-22

Quarta iterazione di qualità, dal CSV di una comparsa di risposta:
tutti i 6 rilievi dell'utente risolti (R-14).

### Added
- **Società riconosciute e propagate come ORGANIZATION:** "ITAS",
  "CARROZZERIA MODERNA" ecc. non sono più etichettate come persone. Il
  riconoscimento usa i marcatori societari (Mutua, S.p.A., S.n.c.,
  Assicurazioni, Istituto, ...) dentro l'entità, subito dopo, o in una
  scansione del testo semplice ("ITAS Mutua" a pag. 1 identifica come
  società anche la "ITAS" nuda a pag. 3). Codici `[ORG-nn]` in
  pseudonimizzazione; i nomi delle società non inquinano più la
  propagazione dei nomi di persona.

### Fixed
- **Onorifici e formule di parte:** "l'Ill.mo", "Spett.le", "Contro",
  "Premessa", "Assicurato", "danneggiato", "targata" non vengono più
  scambiati per nomi o luoghi.
- **Massime scambiate per telefoni:** un numero nudo di ≤7 cifre
  ("Cass. SS.UU. n. 16990") non è un telefono italiano.
- **Indirizzi interi:** "Piazza delle Donne Lavoratrici" resta
  un'unica entità con il prefisso in testa (non più "Donne
  Lavoratrici"); in coda ai nomi i prefissi di via restano trimmati.
- **Marca/modello del veicolo:** "automezzo Jeep Compass" non produce
  una persona "Jeep" (la targa resta protetta a parte).
- **Targhe con congiunzione vagante:** "targate e ZZ185WW" cattura
  "ZZ185WW", non "EZZ185WW".

## [1.8.1] - 2026-07-21

Terza release di qualità del rilevamento, guidata dal CSV di un
ricorso reale (tutti i 9 rilievi dell'utente risolti).

### Fixed
- **R-13 — Intestazioni di contatto e fiscali:** "Tel", "Fax", "PEC",
  "P.IVA", "Trib", "Foro", "Autorità Giudiziaria", "Patrocinante" non
  vengono più scambiati per luoghi o persone.
- **R-13 — Numeri di ruolo scambiati per telefoni:** un numero che
  termina con /anno ("3 26972/2008", "12908/2004") è una citazione,
  non un telefono. I telefoni veri, anche vecchio stile con slash
  ("02/5550123"), restano rilevati.
- **R-13 — Prefissi di indirizzo:** "Via/Piazza/Corso..." non entrano
  più nelle entità ("Sandro Carlo Ferretti Via" → "Sandro Carlo
  Ferretti"); l'odonimo resta protetto, il prefisso resta leggibile.
- **R-13 — Città etichettate come persone:** "Milano", "San Martino"
  e i capoluoghi vengono ri-tipizzati a LOCATION (codice [LOC-nn]
  invece di [PER-nn]) e non inquinano più la propagazione dei nomi.
- **R-13 — Citazioni nazionali:** "Cass., n. 12908/2004; Trib. Bari,
  25.05.2005" è giurisprudenza — le sedi giudiziarie citate (Bari,
  Pordenone) non vengono più redatte, come già i precedenti CGUE.
- **Punteggiatura ai bordi:** "Milano," → "Milano" nella tabella di
  accoppiamento.

## [1.8.0] - 2026-07-21

### Changed
- **R-12 — Targhe riconosciute dal contesto, non solo dal formato:** le
  targhe di moto, ciclomotori, rimorchi e veicoli esteri seguono
  formati troppo eterogenei per una regex per-formato. Ora **qualsiasi
  codice alfanumerico introdotto da "targa / targato / targata /
  targati / targate / targhe"** (o da un veicolo + "immatricolato")
  viene riconosciuto come targa, indipendentemente dal formato:
  `AB 12345` (moto), `M-AB 1234` (Germania), `AB-123-CD` (Francia),
  `X9A9B` (ciclomotore). Il formato auto italiano `AA 000 AA` continua
  a essere riconosciuto **anche senza** parola-spia.

  Il contesto è **obbligatorio** per i formati ambigui: una targa moto
  ("AB 12345") è tipograficamente identica a un numero di registro
  scritto senza punti ("RG 17354"), e senza la parola-spia non
  esisterebbe modo di distinguerli. Il candidato deve inoltre
  contenere almeno una lettera e almeno una cifra ed essere lungo 4-10
  caratteri: "targata Fiat Panda" e "iscritto al PRA" non producono
  redazioni.

## [1.7.0] - 2026-07-20

### Added
- **R-11 — Targhe di veicoli italiane** (`IT_LICENSE_PLATE`, checkbox
  "Targhe di veicoli" attiva di default): riconosce il formato auto
  attuale AA 000 AA — con e senza spazi o trattini — sfruttando
  l'alfabeto reale delle targhe (che esclude I, O, Q, U) per la
  precisione. Il contesto ("targa", "autovettura", "veicolo", ...)
  aumenta la confidenza. In pseudonimizzazione le targhe ricevono
  codici `[TARGA-nn]`. I numeri di registro ("R.G. 17354/21") e le
  sigle non compatibili con l'alfabeto targhe non vengono toccati.
  Il vecchio formato provinciale pre-1994 ("MI 123456") non è coperto
  deliberatamente: collide con numeri di registro e protocolli.

## [1.6.0] - 2026-07-20

### Added
- **R-10 — Opzione "Non anonimizzare i magistrati"** (checkbox in
  sidebar, disattivata di default): nella prassi di anonimizzazione
  dei provvedimenti (art. 52 d.lgs. 196/2003) si oscurano le parti,
  non i giudici. Con l'opzione attiva, i nomi riconosciuti nei
  contesti tipici del collegio — epigrafe "dott. X -
  Presidente/Consigliere", "Consigliere relatore dott. X", firme
  digitali "Firmato Da: X", sottoscrizioni "Il Presidente" — restano
  visibili in tutto il documento. Regola prudenziale: un nome è
  considerato magistrato solo se TUTTI i suoi token provengono da quei
  contesti; in dubbio si redige. Il riepilogo mostra quanti nomi sono
  stati esclusi. Vale anche per le pagine OCR.

## [1.5.1] - 2026-07-20

### Fixed
- **R-09 — Stessa persona, stesso codice:** nei provvedimenti la stessa
  persona compare sia come "Cognome Nome" (epigrafe) sia come "Nome
  Cognome" (corpo). La chiave di pseudonimizzazione è ora insensibile
  all'ordine dei token: "Galvani Francesco" e "Francesco Galvani"
  ricevono lo stesso codice, con le occorrenze sommate. Vale solo per
  le persone; sull'ordinanza di riferimento la tabella passa da 35 a
  29 codici. Il solo cognome condiviso da più persone ("Galvani")
  mantiene correttamente un codice proprio: l'attribuzione sarebbe
  ambigua.

## [1.5.0] - 2026-07-20

Seconda release di qualità del rilevamento, guidata dalla tabella di
accoppiamento di un'ordinanza di Cassazione reale: da 65 codici con
~25 falsi positivi a 37 codici senza errori noti.

### Fixed
- **R-07 — Abbreviazioni e formule di rito:** "Cass", "Sez", "civ",
  "P.q.m", "Stato", "Vero", "Illustrissimi Signori", "Corte di
  Lussemburgo" ecc. non vengono più scambiati per nomi o luoghi
  (stoplist ampliata). I **numeri romani** ("III", "XVI") sono
  riconosciuti con una regex stretta e mai redatti. Un
  **PHONE_NUMBER con la forma di una data** ("3.9.2009") viene
  scartato: è una data, non un telefono.
- **R-07 — Trim dei bordi delle entità NER:** il boilerplate catturato
  per errore ai margini viene rimosso prima della redazione: "BELTRAMI
  Emesso Da" → "BELTRAMI", "Marco Zanardi - Consigliere rel" → "Marco
  Zanardi". Migliora anche la pseudonimizzazione: la stessa persona
  con e senza ruolo riceve ora lo stesso codice.

### Added
- **R-08 — Citazioni giurisprudenziali preservate:** i nomi dei
  precedenti pubblicati (Köbler, Lucchini, Asturcom, "FY c. Profi
  Credit Polska"...) non sono dati personali da proteggere e
  anonimizzarli distruggerebbe le citazioni. Vengono riconosciuti dal
  contesto — numero di causa CGUE anche spezzato dall'a-capo
  ("C- 869/19", "C-40/"), marcatori "CGUE"/"CEDU"/"in causa"/"cause
  riunite", formato "X c. Y" — e lasciati intatti. Rete di sicurezza:
  se il nome di una parte compare per caso vicino a una citazione,
  quell'occorrenza resta coperta dalla propagazione dei nomi (R-04).

## [1.4.4] - 2026-07-20

### Fixed
- **PRM-01 — Messaggio chiaro sui permessi:** se il setup viene
  eseguito senza privilegi di amministratore (visto sul campo: pip
  lanciato a mano da un prompt non elevato → "[WinError 5] Accesso
  negato" in Program Files), lo script ora lo rileva subito e spiega
  in italiano come rimediare, invece di fallire a metà con un errore
  criptico.
- **PRM-02 — Pulizia dei residui del modello:** le installazioni
  fallite a metà possono lasciare in `site-packages` directory parziali
  di `it_core_news_lg` (anche read-only) che fanno fallire pure i
  tentativi successivi. Prima di ogni tentativo di installazione del
  modello i residui vengono rimossi; `pip install` ora usa
  `--force-reinstall --no-deps` sul wheel verificato.

## [1.4.3] - 2026-07-20

### Fixed
- **NAT-01 — Setup abortito da stderr su Windows PowerShell 5.1:** con
  `$ErrorActionPreference = "Stop"`, ogni riga scritta su stderr da un
  comando nativo rediretto con `2>&1` diventa un errore terminante.
  Due conseguenze osservate sul campo: il controllo "modello già
  installato?" (un `import` che deve poter fallire) abortiva il setup
  mostrando solo "Traceback (most recent call last):"; e gli errori pip
  scavalcavano i retry mostrando il testo grezzo. Ora tutti i comandi
  nativi passano da `Invoke-Native` (EAP locale "Continue", output nel
  log, esito giudicato solo dall'exit code): i controlli possono
  fallire senza far esplodere l'installazione e i retry del modello
  funzionano davvero.

## [1.4.2] - 2026-07-20

### Fixed
- **MDL-01 — "Wheel 'it-core-news-lg' ... is invalid" a fine setup
  Windows:** il modello linguistico (~580 MB) era l'unico download
  dell'installer senza verifica d'integrità (passava dalla scatola nera
  `spacy download`): se il file arrivava corrotto — rete instabile,
  proxy, antivirus che tocca il temp — l'errore emergeva solo alla fine
  dei 15 minuti di setup. Ora il wheel ufficiale viene scaricato
  direttamente con **SHA256 pinnato** (come Python e Tesseract), fino a
  3 tentativi automatici in caso di corruzione, e installato con pip
  dal file locale verificato.
- **Accenti rotti nei messaggi dell'installer** ("NON Ã¨ andata a buon
  fine"): gli script PowerShell erano salvati UTF-8 senza BOM e Windows
  PowerShell li leggeva come ANSI. Aggiunto il BOM a
  `setup-dependencies.ps1` e agli script server.

## [1.4.1] - 2026-07-18

Mitigazioni per i falsi positivi di SmartScreen/Defender sull'installer
non firmato (`DEF-01`/`DEF-02`).

### Changed
- **Installer trasparente:** rimosso il flag `runhidden` — la finestra
  PowerShell del setup resta visibile. L'utente vede cosa viene
  scaricato e installato, e l'installer perde uno dei tratti
  comportamentali "da dropper" che contribuivano ai falsi positivi.
- **CI:** ogni release pubblica ora anche il file `.sha256` accanto
  all'exe e aggiunge l'hash alle note della release, per la verifica
  d'integrità (`certutil -hashfile ... SHA256`). Hash aggiunto
  retroattivamente anche alla v1.4.0.

### Added
- `docs/FALSI-POSITIVI-ANTIVIRUS.md`: perché succede, come verificare
  l'hash e ripristinare dalla quarantena, come segnalare il falso
  positivo a Microsoft (con testo pronto), e la roadmap code signing.
- README: sezione "Avviso SmartScreen / Microsoft Defender" nella
  guida d'installazione Windows.

## [1.4.0] - 2026-07-17

### Added
- **🔄 Verifica aggiornamenti in-app** (`R-06`): pulsante nella barra
  laterale che confronta la versione installata con l'ultima release su
  GitHub e mostra le novità + il link diretto al download. Contatta
  `api.github.com` **solo su click esplicito** e non invia alcun dato —
  nessun codice viene scaricato o eseguito (nessun self-update: scelta
  deliberata per non aprire una superficie supply-chain su un'app per
  studi legali). Usa solo la stdlib (`urllib`), con timeout e gestione
  offline.
- **Script `mac/aggiorna.sh`**: aggiorna la copia macOS con `git pull`
  e reinstalla le librerie **solo se `requirements.txt` è cambiato**.
  Gestisce il caso di copia non-git rimandando alla pagina release.

### Changed
- **Installer Windows idempotente** (`UPD-01`): `setup-dependencies.ps1`
  ora salta i componenti già presenti — Python 3.12, Tesseract, il venv
  con le librerie (fingerprint della lista pacchetti in
  `.deps-fingerprint`) e il modello linguistico italiano (~580 MB). Un
  aggiornamento di versione dell'app passa da ~15 minuti a **circa un
  minuto**. Il venv viene ricreato solo se le dipendenze sono cambiate o
  i moduli non sono importabili; il fingerprint è scritto solo a
  installazione riuscita.

## [1.3.2] - 2026-07-17

### Fixed
- **Download CSV di accoppiamento non più raggiungibile dopo "Scarica
  PDF":** in Streamlit ogni click su un download button riesegue lo
  script e `st.button` torna `False`, quindi i risultati (e con loro il
  bottone del CSV) sparivano dopo il primo download. I risultati ora
  vengono salvati in `st.session_state` e restano visibili tra i
  download; vengono invalidati automaticamente quando si carica un file
  diverso.

## [1.3.1] - 2026-07-15

### Fixed
- **M-03-R2 — Rimozione effettiva di `/OpenAction`, `/AA` e `/Names`
  JavaScript dal catalog:** `xref_set_key(..., "null")` di PyMuPDF
  (implementazione rebased, ≥ 1.24) non cancella la chiave ma lascia la
  coppia `/Chiave null` nel dizionario, che sopravvive anche al
  salvataggio. Un valore `null` è funzionalmente equivalente a chiave
  assente (ISO 32000-1 §7.3.7), quindi il JavaScript non veniva comunque
  eseguito, ma il catalog del documento "anonimizzato" continuava ad
  annunciare la presenza pregressa di OpenAction/JS. Ora, dopo la
  normalizzazione a `null`, le coppie annullate vengono rimosse
  fisicamente riscrivendo il catalog. Ripristina il verde di
  `test_catalog_no_javascript_or_openaction` (verificato su PyMuPDF
  1.24.14, 1.26.4 e 1.28.0).

## [1.3.0] - 2026-07-15

### Added
- **R-05 — Pseudonimizzazione con codici univoci** (selezionabile in
  sidebar, in alternativa all'oscuramento): ogni stringa rilevata viene
  sostituita da un codice stabile (`[PER-01]`, `[CF-01]`, `[TERM-01]`...)
  — stessa stringa → stesso codice in tutto il documento, così il testo
  resta leggibile e coerente. Il testo originale viene comunque rimosso
  fisicamente dal PDF. A parte viene generata la **tabella di
  accoppiamento** codice↔testo (CSV per Excel), con avvertenza: è la
  chiave di re-identificazione e va custodita separatamente; il
  documento pseudonimizzato resta un dato personale ai sensi del GDPR
  finché la tabella esiste. Funziona anche sulle pagine OCR (riquadro
  bianco con codice). Un token propagato ("Moroni") riusa il codice
  della persona ("Moroni Antonio") quando l'attribuzione è univoca.
- **Priorità di redazione senza sovrapposizioni**: ogni parola riceve
  una sola redazione — termini personalizzati (codice TERM coerente),
  poi entità deterministiche (CF, IBAN...), poi NER, poi propagazione.
  Vale in entrambe le modalità e in OCR.
- **Modalità server condiviso** (`windows/server/`): script PowerShell
  per registrare l'app come istanza unica su server Windows
  multiutente (desktop remoto / RDS). L'app parte all'avvio del
  server (attività pianificata, account SYSTEM, riavvio automatico),
  è vincolata a 127.0.0.1 (nessuna esposizione di rete) e viene
  condivisa da tutte le sessioni utente tramite collegamento sul
  desktop pubblico. Include `configura-server.ps1`,
  `rimuovi-server.ps1` e guida `README-SERVER.md` per l'IT.
- CI: workflow `build-installer.yml` — a ogni release pubblicata
  l'installer Windows viene compilato con Inno Setup su un runner
  GitHub e allegato automaticamente alla release. La versione in
  `installer.iss` è derivata dal tag (guard `#ifndef` per la
  compilazione manuale).

## [1.2.0] - 2026-07-15

Release di qualità del rilevamento, in risposta a regressioni osservate
su provvedimenti reali (sentenze d'appello e ordinanze di Cassazione).

### Fixed
- **R-02 — Redazione posizionale:** la redazione delle entità non usa
  più `page.search_for(testo)`, che è case-insensitive e cerca
  sottostringhe: un falso positivo "SE'" oscurava "se" dentro
  "**se**ntenza", "spe**se**", "prete**se**" in tutta la pagina. Ora il
  testo viene analizzato tramite una mappa parola→coordinate e viene
  oscurata **solo l'occorrenza effettivamente rilevata**, ai suoi
  rettangoli. Lo stesso vale per i termini personalizzati, che ora
  corrispondono a parole intere (case-insensitive, ignorando la
  punteggiatura ai bordi) e mai a frammenti.
- **R-01 — Filtro falsi positivi NER:** le parole di boilerplate legale
  scambiate dal modello per nomi ("Firmato Da", "Emesso Da", "Numero",
  "Data", "CAUSA", "Ordinanza Interlocutoria", ...) vengono scartate
  prima della redazione. Il filtro si applica solo alle entità NER
  (PERSON, LOCATION, DATE_TIME, ...) — mai a quelle deterministiche
  (codice fiscale, IBAN, P.IVA, ...). Scartate anche le entità troppo
  corte (< 3 caratteri sostanziali).

### Added
- **R-03 — Recognizer nomi in contesto legale:** nuove regole
  deterministiche per i nomi che il NER statistico manca (es. cognomi
  rari come "Tavernelli"): un nome seguito da "(C.F. ...)" o preceduto
  da un titolo (avv., dott., sig., prof., ing., ...) è una persona.
- **R-04 — Propagazione dei nomi:** i token dei nomi di persona
  rilevati in qualunque pagina vengono oscurati in **tutto** il
  documento (solo parole intere con iniziale maiuscola), coprendo le
  occorrenze che il modello manca. Funziona anche sulle pagine OCR.
- Riepilogo arricchito: conteggio dei falsi positivi scartati e dei
  nomi propagati.

### Known limitations
- Le filigrane diagonali (es. "copia comunicata ai soli fini dell'art
  133 cpc") possono perdere i glifi che attraversano fisicamente un
  rettangolo di redazione: `apply_redactions` rimuove ogni carattere il
  cui bounding box interseca l'area. Mitigato restringendo leggermente
  i rettangoli (`shrink_redact_rect`); il danno residuo è
  over-redaction cosmetica, mai perdita di dati da anonimizzare.

## [1.1.2] - 2026-05-12

Security release in risposta all'audit esterno post-v1.1.1. Chiude tutte
le 10 issue aperte (`#1` – `#10`).

### Security
- **Sanitize JS:** rimosso il guard inesistente `doc.get_js()` che
  intrappolava silenziosamente un `AttributeError`. Il loop di pulizia
  degli xref JavaScript non era **mai** eseguito da v1.0.0: PDF con
  `/OpenAction` JavaScript sopravvivevano alla "sanitizzazione". (`#2`)
- **Sanitize catalog:** dopo lo svuotamento degli xref JS, vengono ora
  strippati anche i riferimenti `/OpenAction`, `/AA` e
  `/Names/JavaScript` dal catalog. Il PDF anonimizzato non annuncia più
  di aver mai contenuto JavaScript. (`#3`)
- **Sanitize attachments:** `embfile_del()` ora viene chiamato per indice
  intero invece che per filename. La vecchia logica cancellava solo la
  prima occorrenza di nomi duplicati — comune nei PDF prodotti da Acrobat
  o Word export, dove un allegato `.docx` con PII poteva sopravvivere
  silenziosamente. (`#4`)
- **Installer Windows:** corretto il SHA256 di Python 3.12.8. Il valore
  pinnato precedente non corrispondeva al file reale di python.org,
  quindi l'installer falliva sempre la verifica di integrità su macchine
  senza Python pre-installato. (`#1`)
- **Installer Windows:** hash placeholder o vuoto ora fa fallire il
  setup in produzione, tranne se viene passato esplicitamente
  `-DevMode`. La vecchia logica accettava silenziosamente download non
  verificati, vanificando la claim di hash pinning. (`#1`)

### Added
- `tests/` con suite pytest minima e PDF fixtures riproducibili.
  Regression guard per `#2`, `#3`, `#4`, più verifica della claim di
  azzeramento metadata. (`#8`)
- `.streamlit/config.toml` con `maxUploadSize = 100` MB e
  `gatherUsageStats = false`. Più un guard difensivo in app per messaggio
  d'errore esplicito al posto del precedente OOM silenzioso. (`#7`)
- `scripts/release-checks.sh` + `.github/workflows/release-checks.yml`:
  CI che fallisce il build su placeholder email residui, hash SHA256
  placeholder, o entry CHANGELOG mancante per il tag corrente. (`#5`,
  `#1`, `#10`)
- `requirements-dev.txt` con pytest, separato dal `requirements.txt` di
  runtime. (`#8`)
- Nota in `docs/SECURITY-ADVISORY-v1.1.0.md` che documenta esplicitamente
  l'asimmetria di trust macOS↔Windows nell'installer (TLS chain Homebrew
  vs hash pinning). (`#6`)

### Changed
- `windows/setup-dependencies.ps1` legge la versione mostrata all'utente
  da una sola variabile `$AppVersion`. Banner di log e dialog di
  successo non sono più disallineati con `installer.iss` e `src/app.py`. (`#9`)
- Placeholder `[inserire email]` / `[inserire email security]` sostituiti
  con `info@jacoporomani.it` in 8 file (SECURITY.md,
  README.md, CODE_OF_CONDUCT.md, CONTRIBUTING.md, mac/README-MAC.md,
  docs/FAQ.md, docs/PRIVACY-GDPR.md, docs/ARCHITECTURE.md). Il CI guard
  rifiuta il merge finché non sono sostituiti con un'email reale. (`#5`)
- `docs/ARCHITECTURE.md` sezione "Test e qualità" ora descrive la suite
  reale (`tests/`) invece di una directory che non esisteva, con i test
  storicamente proposti elencati come roadmap. (`#8`)
- `docs/RELEASE-GUIDE.md` aggiornato per il nuovo pattern placeholder e
  il guard CI. (`#5`)

### Deprecated
- Vecchio `CHANGELOG.md` (che era una procedura di rilascio v1.0.0→v1.1.0)
  spostato a `docs/RELEASE-PROCEDURE-v1.1.0.md`. Conservato per
  riferimento storico, non viene più aggiornato. (`#10`)

### Known issues
- Il guard CI fallisce il build finché:
  - L'email reale del maintainer non sostituisce
    `info@jacoporomani.it` (`#5`)
  - Gli SHA256 reali di Tesseract e Tessdata non sostituiscono
    `AGGIORNARE_AL_PRIMO_RILASCIO` in `windows/setup-dependencies.ps1`
    (`#1`)
- Versione unica letta da un file `VERSION` in repo root (così
  `installer.iss`, `setup-dependencies.ps1` e `src/app.py` condividono una
  sola fonte) è ancora todo — per v1.2.0.

## [1.1.1] - 2026-05-11

### Fixed
- Il metadata `producer` del PDF output è ora una stringa vuota invece di
  "Anonimizzatore PDF", che identificava il software anche dopo
  l'anonimizzazione.
- La detection di immagini inline usa `abs(page.mediabox.*)` invece di
  `page.rect.*` per gestire correttamente pagine ruotate.

### Changed
- `st.set_page_config(menu_items={})` per rimuovere i link Streamlit di
  default "Report a bug" e "About".

## [1.1.0] - 2026-04 (data esatta da `git log`)

Security hardening release. **Nota retroattiva (v1.1.2):** l'audit esterno
ha rivelato che diverse claim di questa release non erano realmente
applicate dal codice — vedi i fix `#1`, `#2`, `#3`, `#4` in v1.1.2.

### Added
- Installer Windows con (intento di) verifica SHA256 per ogni binario
  scaricato — vedi `docs/SECURITY-ADVISORY-v1.1.0.md`.
- `sanitize_pdf_objects()`: rimozione di annotazioni, AcroForm, allegati
  embedded e oggetti JavaScript a livello di documento.
- `sanitize_pdf_metadata()`: azzeramento metadata standard + rimozione
  XMP stream.
- Logger strutturato, `$ErrorActionPreference = "Stop"` nell'installer
  per fail-fast.

### Security
- TLS 1.2+ forzato in tutti i download dell'installer.
- URL ufficiali per tutti i binari di terze parti (no mirror non
  verificati).

## [1.0.0] - 2026

Initial public release.

### Added
- Streamlit UI con detection automatica di:
  - PII generiche via Microsoft Presidio + spaCy `it_core_news_lg`
  - Entità italiane custom: `IT_FISCAL_CODE`, `IT_VAT_CODE`,
    `IT_IDENTITY_CARD`, `IT_DRIVER_LICENSE`, `IT_PASSPORT`
  - Termini personalizzati definiti dall'utente
- OCR Tesseract per PDF scansionati (rilevamento automatico delle pagine
  che ne hanno bisogno).
- Redazione fisica via PyMuPDF (testo rimosso, non solo coperto).
- Supporto Windows 10/11 e macOS 12+ (Intel + Apple Silicon).
- Licenza AGPL v3 con offerta licenza commerciale alternativa.

[Unreleased]: https://github.com/jacktotem/anonimizzatore-pdf/compare/v1.1.2...HEAD
[1.1.2]: https://github.com/jacktotem/anonimizzatore-pdf/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/jacktotem/anonimizzatore-pdf/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/jacktotem/anonimizzatore-pdf/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/jacktotem/anonimizzatore-pdf/releases/tag/v1.0.0

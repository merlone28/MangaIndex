# MangaIndex

Applicazione Windows per rivedere e incorporare copertine e metadati in file CBZ,
ZIP di immagini ed EPUB.

## Avvio

Apri `dist\MangaIndex.exe`. L'eseguibile è autonomo.

1. Apri o trascina file e cartelle. Puoi selezionare più file con Ctrl, Maiusc o Ctrl+A.
2. Usa **Cerca selezionati** o **Cerca tutti**. Apple Books compare come prima fonte quando restituisce risultati.
3. Rivedi le proposte e conferma i file da aggiornare. L'app mostra l'avanzamento e aggiorna gli originali senza creare file .bak.

**Copertine Apple Books** apre la revisione rapida delle sole copertine per tutti i
file o per quelli selezionati. Puoi scegliere un'edizione diversa o togliere la
spunta prima di confermare. I file restano sul computer. Le richieste ai cataloghi
usano titolo, volume o ISBN, secondo la fonte.

## Compilazione

Richiede Python 3.14 x64 con Tcl/Tk su Windows. Da PowerShell, nella cartella del progetto:

```powershell
python -m pip install -r requirements.txt
.\build.ps1
```

`src` contiene i sorgenti. `tests\check_app.py` verifica il flusso di revisione e
salvataggio con copertine e risultati di prova. `tests\check_appearance.py` salva
le schermate di verifica in `build\screens`.

```powershell
python tests\check_app.py
python tests\check_appearance.py
```

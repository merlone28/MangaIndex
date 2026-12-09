# MangaIndex

Applicazione Windows per rivedere e incorporare copertine e metadati in file CBZ,
ZIP di immagini ed EPUB.

## Avvio

Apri `dist\MangaIndex.exe`. L'eseguibile è autonomo.

1. Apri o trascina file e cartelle. Filtra la libreria per titolo, nome file o stato. Usa Ctrl+F per aprire il filtro e Ctrl+A nella libreria per selezionare i file visibili.
2. Usa **Cerca selezionati** o **Cerca tutti**. Con un filtro attivo, **Cerca visibili** cerca solo nei file mostrati. Apple Books compare come prima fonte quando restituisce risultati. Seleziona un risultato per confrontare le copertine affiancate e apri **Metadati** per vedere i cambiamenti. **Altre azioni** raccoglie i collegamenti agli store e l'importazione manuale.
3. Usa **Rivedi selezionati** per approvare o saltare un file e passare al successivo. Conferma il gruppo solo dopo la revisione. L'app mostra l'avanzamento e aggiorna gli originali senza creare file .bak.

**Copertine rapide** apre la revisione delle sole copertine di Apple Books per tutti i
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

import io
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from tkinter import ttk

source_dir = Path(__file__).resolve().parents[1] / "src"
if source_dir.is_dir():
    sys.path.insert(0, str(source_dir))

import catalogs
from app import App, TkinterDnD
from library import comic_info, epub_package, pages, read_book, write_book


def art(color):
    buffer = io.BytesIO()
    Image.new("RGB", (95, 140), color).save(buffer, "PNG")
    return buffer.getvalue()


def fixture(base, name="Berserk Vol 01.cbz"):
    path = base / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("ch1/10.png", art("purple"))
        archive.writestr("ch1/2.png", art("blue"))
        archive.writestr("ch1/1.png", art("red"))
        archive.writestr("ComicInfo.xml", '<ComicInfo><Title>Berserk</Title><Notes>Nota locale</Notes>'
                         '<Pages><Page Image="0" Type="FrontCover"/><Page Image="2" Bookmark="Fine"/>'
                         '</Pages></ComicInfo>')
    return path


def epub_fixture(base, version):
    path = base / f"lettura-{version}.epub"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                         '<rootfiles><rootfile full-path="Book/package.opf"/></rootfiles></container>')
        archive.writestr("Book/package.opf", f'<package xmlns="http://www.idpf.org/2007/opf" '
                         f'xmlns:dc="http://purl.org/dc/elements/1.1/" version="{version}" unique-identifier="uid">'
                         '<metadata><dc:identifier id="uid">test</dc:identifier><dc:title>Berserk</dc:title>'
                         '</metadata><manifest><item id="page" href="page.xhtml" media-type="application/xhtml+xml"/>'
                         '</manifest><spine><itemref idref="page"/></spine></package>')
        archive.writestr("Book/page.xhtml", "<html><body>Pagina di prova</body></html>")
    return path


def wait_until(root, predicate):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        root.update()
        if predicate():
            return
        time.sleep(.025)
    raise AssertionError("operazione UI scaduta")


def buttons(parent):
    for child in parent.winfo_children():
        if isinstance(child, ttk.Button):
            yield child
        yield from buttons(child)


def checks(folder):
    cbz = fixture(folder)
    book = read_book(cbz)
    assert catalogs.hint(cbz, book.metadata) == ("Berserk", "1", "")
    assert zipfile.is_zipfile(cbz)
    status = []
    saved = write_book(book, {"Writer": "Kentaro Miura", "Volume": "1"}, art("pink"), status.append)
    assert saved.path == cbz and status[-1] == 1
    latest = read_book(cbz)
    assert latest.metadata["Writer"] == "Kentaro Miura"
    for color in ("pink", "yellow"):
        if color == "yellow":
            write_book(latest, {}, art(color))
        with zipfile.ZipFile(cbz) as zipped:
            assert zipped.testzip() is None
            assert len(pages(zipped)) == 4 and pages(zipped)[0] == "!MangaIndex-Cover.jpg"
            _, info = comic_info(zipped)
            assert info.findtext("Notes") == "Nota locale"
            assert info.findtext("PageCount") == "4"
            assert info.find("Pages/Page[@Type='FrontCover']").get("Image") == "0"
            assert info.find("Pages/Page[@Bookmark='Fine']").get("Image") == "3"
            assert zipped.read("ch1/1.png") == art("red")
    current = cbz.read_bytes()
    try:
        write_book(book, {"Title": "Stale"}, None)
    except ValueError:
        pass
    else:
        raise AssertionError("File aggiornato con revisione vecchia")
    assert cbz.read_bytes() == current
    with patch("library.os.replace", side_effect=PermissionError("file occupato")):
        try:
            write_book(read_book(cbz), {"Title": "Non salvato"}, None)
        except PermissionError:
            pass
        else:
            raise AssertionError("Il file occupato è stato sovrascritto")
    assert cbz.read_bytes() == current and not list(folder.glob(".mangaindex-*"))
    for version in ("2.0", "3.0"):
        path = epub_fixture(folder, version)
        source = read_book(path)
        write_book(source, {"Title": "Berserk, vol. 1", "Series": "Berserk", "Volume": "1",
                            "GTIN": "9781630089993"}, art("green"))
        tagged = read_book(path)
        assert tagged.metadata["Title"] == "Berserk, vol. 1" and tagged.metadata["Series"] == "Berserk"
        assert tagged.metadata["Volume"] == "1" and tagged.metadata["GTIN"] == "9781630089993"
        assert tagged.cover
        write_book(tagged, {}, art("yellow"))
        with zipfile.ZipFile(path) as zipped:
            assert zipped.testzip() is None
            assert zipped.infolist()[0].filename == "mimetype"
            assert zipped.infolist()[0].compress_type == zipfile.ZIP_STORED
            assert zipped.read("Book/page.xhtml") == b"<html><body>Pagina di prova</body></html>"
            assert len([name for name in zipped.namelist() if "mangaindex-cover" in name]) == 1
            assert epub_package(zipped)[0] == "Book/package.opf"
    for source, url in (("Amazon", "https://www.amazon.it/dp/B000012345"),
                        ("Kobo", "https://www.kobo.com/it/it/ebook/berserk-volume-1")):
        payload = b'''<script type="application/ld+json">{"@graph":[{"@type":"Book","name":"Berserk Vol. 1",
            "image":{"url":"https://example.com/cover.jpg"},"author":{"name":"Kentaro Miura"},"isbn":"9781630089993",
            "inLanguage":"it","publisher":{"name":"Editore"},"datePublished":"2022-01-01"}]}</script>'''
        with patch.object(catalogs, "get", side_effect=[f'<a href="{url}">Berserk</a>'.encode(), payload]):
            match, = catalogs.store_search(source, "Berserk", "1", "")
            assert match.fields["GTIN"] == "9781630089993" and match.source == source
            assert match.fields["Publisher"] == "Editore"
            assert match.image == "https://example.com/cover.jpg"
    assert not list(folder.glob("*.bak"))
    print("CBZ, EPUB 2/3, scrittura senza .bak, sostituzione atomica e parser store verificati.", flush=True)

    ui_path = fixture(folder)
    root = TkinterDnD.Tk()
    root.report_callback_exception = lambda *error: (_ for _ in ()).throw(error[1])
    try:
        app = App(root)
        root.update()
        app.add_paths([ui_path])
        wait_until(root, lambda: app.selected() is not None and app.selected().book is not None)
        item = catalogs.Match("Kobo", {"Title": "Berserk Vol. 1", "Publisher": "Editore di prova",
                                       "Web": "https://www.kobo.com/it/it/ebook/berserk-volume-1"},
                              "https://example.com/cover.jpg")
        with patch.object(catalogs, "search", side_effect=lambda *args: args[-1]("Kobo", [item], "")), \
                patch.object(catalogs, "download_cover", return_value=art("pink")):
            app.search_button.invoke()
            wait_until(root, lambda: len(app.displayed) == 1 and not app.searching)
            app.result_tree.selection_set("0")
            wait_until(root, lambda: app.match_canvas.art is not None)
            app.save_button.invoke()
            wait_until(root, lambda: any(button.cget("text") == "Conferma e salva nel file" for button in buttons(root)))
            confirm = next(button for button in buttons(root) if button.cget("text") == "Conferma e salva nel file")
            confirm.invoke()
            wait_until(root, lambda: app.selected().status == "Salvato")
            assert read_book(ui_path).metadata["Publisher"] == "Editore di prova"
        print("Interfaccia: apertura, ricerca, anteprima, conferma e salvataggio verificati.", flush=True)

        added = [fixture(folder, f"Manga Vol 0{number}.cbz") for number in (2, 3, 4, 5)]
        app.add_paths(added)
        wait_until(root, lambda: len(app.rows) == 5)
        selected = ("1", "2", "3")
        app.files.selection_set(selected)
        app.files.focus(selected[0])
        wait_until(root, lambda: app.active_id == selected[0])
        release = threading.Event()
        calls = []

        def search_stub(title, volume, isbn, notify):
            calls.append(volume)
            if not release.wait(5):
                raise TimeoutError("ricerca di prova non sbloccata")
            hit = catalogs.Match("Amazon", {"Title": f"{title} Vol. {volume}",
                                          "Publisher": f"Editore {volume}"},
                                 f"https://example.com/cover-{volume}.jpg")
            notify("Amazon", [hit], "")

        with patch.object(catalogs, "search", side_effect=search_stub), \
                patch.object(catalogs, "download_cover", return_value=art("pink")):
            app.selected_button.invoke()
            wait_until(root, lambda: len(calls) == 2)
            assert set(calls) == {"2", "3"} and len(app.batch) == 1
            release.set()
            wait_until(root, lambda: not app.searching and not app.batch)
            assert set(calls) == {"2", "3", "4"}
            assert app.rows["4"].book is None
            app.review_selected_button.invoke()
            window = next(child for child in root.winfo_children() if isinstance(child, type(root)) is False
                          and getattr(child, "title", lambda: "")() == "Revisione dei file selezionati")
            review_tree = next(widget for widget in widgets(window) if isinstance(widget, ttk.Treeview))
            approve = next(button for button in buttons(window) if button.cget("text") == "Approva e continua")
            wait_until(root, lambda: "disabled" not in approve.state())
            approve.invoke()
            assert review_tree.set("1", "approval") == "Approvato"
            assert review_tree.selection() == ("2",)
            wait_until(root, lambda: ("disabled" not in approve.state()
                                      and review_tree.set("2", "approval") == "Da rivedere"))
            approve.invoke()
            wait_until(root, lambda: review_tree.set("2", "approval") == "Approvato")
            assert review_tree.selection() == ("3",)
            skip = next(button for button in buttons(window) if button.cget("text") == "Salta file")
            skip.invoke()
            assert review_tree.set("3", "approval") == "Saltato"
            save_batch = next(button for button in buttons(window) if button.cget("text") == "Salva 2 file approvati")
            with patch("app.messagebox.askyesno", return_value=False):
                save_batch.invoke()
                assert window.winfo_exists() and app.writes == 0
            continue_writing = threading.Event()

            def slow_second(book, values, cover, progress):
                if book.path == added[1] and not continue_writing.wait(5):
                    raise TimeoutError("salvataggio di prova non sbloccato")
                return write_book(book, values, cover, progress)

            with patch("app.messagebox.askyesno", return_value=True), patch("app.write_book", side_effect=slow_second):
                save_batch.invoke()
                wait_until(root, lambda: app.rows["1"].status == "Salvato" and app.rows["2"].status == "Salvataggio…")
                assert app.writes and app.write_bar.winfo_ismapped()
                continue_writing.set()
                wait_until(root, lambda: app.rows["1"].status == app.rows["2"].status == "Salvato")
            assert read_book(added[0]).metadata["Publisher"] == "Editore 2"
            assert read_book(added[1]).metadata["Publisher"] == "Editore 3"
            assert "Publisher" not in read_book(added[2]).metadata
            assert "Publisher" not in read_book(added[3]).metadata
            calls.clear()
            app.select_all_files(None)
            assert len(app.files.selection()) == 5
            app.batch_button.invoke()
            wait_until(root, lambda: not app.searching and not app.batch)
            assert sorted(calls) == ["1", "2", "3", "4", "5"]
            app.library_query.set("Vol 04")
            wait_until(root, lambda: app.files.get_children() == ("3",))
            assert app.batch_button.cget("text") == "Cerca visibili"
            app.select_all_files(None)
            assert app.files.selection() == ("3",)
            assert app.library_count.cget("text") == "1 di 5 file · Selezionati: 1"
            calls.clear()
            app.batch_button.invoke()
            wait_until(root, lambda: not app.searching and not app.batch)
            assert calls == ["4"]
            app.library_state.set("Salvati")
            wait_until(root, lambda: not app.files.get_children())
            assert app.filter_empty.winfo_ismapped()
            app.clear_filter()
            wait_until(root, lambda: len(app.files.get_children()) == 5)
            assert not app.filter_empty.winfo_ismapped()
            app.files.selection_set("3")
            app.files.focus("3")
            wait_until(root, lambda: app.active_id == "3")
            app.sources_button.invoke()
            sources = next(child for child in root.winfo_children()
                           if getattr(child, "title", lambda: "")() == "Dettagli della ricerca")
            sources.destroy()
        print("Selezione parziale, due ricerche simultanee e salvataggio dei soli file approvati verificati.", flush=True)

        def apple_result(title, volume, isbn):
            number = volume if volume != "4" else "99"
            return [catalogs.Match("Apple Books", {"Title": f"{title} Vol. {number}", "Publisher": "Da non scrivere"},
                                   f"https://example.com/apple-{number}.jpg")]

        amazon = catalogs.Match("Amazon", {"Title": "Berserk Vol. 2", "GTIN": "9781630089993"})
        apple = apple_result("Berserk", "2", "")[0]
        assert catalogs.preferred_matches([amazon, apple], "Berserk", "2", "9781630089993")[0] == apple
        previous = [path.read_bytes() for path in added[:3]]
        with patch.object(catalogs, "apple_books", side_effect=apple_result), \
                patch.object(catalogs, "download_cover", return_value=art("yellow")):
            assert app.apple_button.cget("text") == "Copertine rapide ▾"
            app.apple_quick(("1", "2", "3"))
            quick = next(child for child in root.winfo_children()
                         if getattr(child, "title", lambda: "")() == "Copertine rapide")
            save_covers = next(button for button in buttons(quick) if button.cget("text") == "Salva copertine selezionate")
            wait_until(root, lambda: "disabled" not in save_covers.state())
            checks_in_dialog = [item for item in widgets(quick) if isinstance(item, ttk.Checkbutton)]
            assert [item.instate(["selected"]) for item in checks_in_dialog] == [True, True, False]
            deselect = next(button for button in buttons(quick) if button.cget("text") == "Deseleziona tutte")
            recommend = next(button for button in buttons(quick) if button.cget("text") == "Seleziona consigliate")
            deselect.invoke()
            assert not any(item.instate(["selected"]) for item in checks_in_dialog)
            recommend.invoke()
            assert [item.instate(["selected"]) for item in checks_in_dialog] == [True, True, False]
            assert all(path.read_bytes() == before for path, before in zip(added, previous))
            with patch("app.messagebox.askyesno", return_value=True):
                save_covers.invoke()
                wait_until(root, lambda: not app.writes)
            for index in (0, 1):
                changed = read_book(added[index])
                with Image.open(io.BytesIO(changed.cover)) as cover:
                    red, green, blue = cover.convert("RGB").getpixel((0, 0))
                assert red > 230 and green > 230 and blue < 30
                assert changed.metadata["Publisher"] == f"Editore {index + 2}"
            assert added[2].read_bytes() == previous[2]
        assert not list(folder.glob("*.bak"))
        print("Apple Books prioritario. Revisione rapida, selezione sicura, cover-only e assenza di .bak verificati.", flush=True)
    finally:
        root.destroy()


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
    checks(Path(tmp))

import ctypes
import io
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageGrab

source_dir = Path(__file__).resolve().parents[1] / "src"
if source_dir.is_dir():
    sys.path.insert(0, str(source_dir))

from app import App, Row, TkinterDnD
from catalogs import Match
from library import Book


def sample_cover(tint, ink):
    cover = Image.new("RGB", (300, 450), tint)
    draw = ImageDraw.Draw(cover)
    draw.rectangle((15, 15, 284, 434), outline=ink, width=2)
    draw.ellipse((63, 135, 237, 309), outline=ink, width=18)
    draw.line((72, 299, 227, 142), fill=ink, width=6)
    family = "C:/Windows/Fonts/georgiab.ttf"
    draw.text((34, 41), "KAGE", fill=ink, font=ImageFont.truetype(family, 51))
    draw.text((37, 105), "NO MORI", fill=ink, font=ImageFont.truetype(family, 23))
    draw.text((40, 350), "02", fill=ink, font=ImageFont.truetype(family, 51))
    stream = io.BytesIO()
    cover.save(stream, "PNG")
    return stream.getvalue()


def snapshot(root, name):
    root.update()
    hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
    frame = ImageGrab.grab(window=hwnd)
    output = source_dir.parent / "build" / "screens" if source_dir.is_dir() else Path(__file__).parent
    output.mkdir(parents=True, exist_ok=True)
    frame.save(output / f"check-{name}.png")


root = TkinterDnD.Tk()
app = App(root)
root.geometry("1180x740+0+0")
root.update()
if app.theme != "dark":
    app.toggle_theme()
assert app.welcome.winfo_ismapped()
snapshot(root, "welcome")
match = Match("Apple Books", {"Title": "Kage no Mori, Vol. 2", "Writer": "Aki Mori",
                              "Publisher": "Edizioni Inchiostro", "Year": "2025",
                              "Summary": "Un viaggio nella foresta delle ombre.",
                              "Web": "https://example.com"}, "https://example.com/cover.jpg")
app.cache[match.image] = sample_cover("#B8A2DA", "#2B1D42")
for index, (suffix, status) in enumerate((("01.cbz", "Da rivedere"), ("02.cbz", "Da rivedere"), ("03.epub", "Da cercare"),
                                         ("04.cbz", "Salvato"), ("05.cbz", "Da cercare"))):
    ident = str(index)
    name = Path("Kage no Mori - Vol. " + suffix)
    book = Book(name, (), {"Title": name.stem, "Series": "Kage no Mori"}, sample_cover("#2D4D4C", "#D5E9D1"))
    row = Row(name, status=status, book=book, query=("Kage no Mori", "2", ""), matches=[match], current=match)
    row.matches.extend([
        Match("Amazon", {"Title": "Kage no Mori Vol. 2", "LanguageISO": "it"}),
        Match("MangaDex", {"Title": "Kage no Mori"}, cover_kind="Copertina vol. 2"),
    ])
    row.reports = {"Apple Books": (1, ""), "MangaDex": (1, ""), "Amazon": (1, "")}
    app.rows[ident] = row
    app.files.insert("", "end", iid=ident, values=(name.name, status))
app.files.selection_set("1", "2")
app.files.focus("1")
app.on_file(None)
app.status.configure(text="5 file nella libreria")
assert app.body.winfo_manager() == "pack" and not app.welcome.winfo_ismapped()
snapshot(root, "dark")
app.toggle_theme()
assert app.theme == "light"
snapshot(root, "light")
root.geometry("950x630+0+0")
snapshot(root, "compact")
assert app.current_canvas.winfo_height() > 125 and not app.metadata_values.winfo_ismapped()
app.metadata_button.invoke()
root.update()
assert app.metadata_values.winfo_ismapped()
root.destroy()

import io
import os
import posixpath
import re
import shutil
import tempfile
import time
import warnings
import xml.etree.ElementTree as ET
import zipfile
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from PIL import Image, ImageOps

SUPPORTED = {".cbz", ".zip", ".epub"}
OTHER = {".cbr", ".cb7", ".pdf", ".mobi", ".azw3", ".rar"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif", ".tif", ".tiff"}
MAX_IMAGE = 24 * 1024 * 1024
MAX_XML = 2 * 1024 * 1024
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
ET.register_namespace("", OPF[1:-1])
ET.register_namespace("dc", DC[1:-1])
FIELDS = {
    "Title": "Titolo", "Series": "Serie", "Volume": "Volume", "Number": "Numero / capitolo",
    "Writer": "Autori", "Penciller": "Disegni", "Publisher": "Editore", "Year": "Anno",
    "LanguageISO": "Lingua", "Genre": "Generi", "GTIN": "ISBN / GTIN",
    "Web": "Fonte", "Summary": "Trama",
}
COMIC_ORDER = (
    "Title Series Number Count Volume AlternateSeries AlternateNumber AlternateCount Summary Notes "
    "Year Month Day Writer Penciller Inker Colorist Letterer CoverArtist Editor Translator Publisher "
    "Imprint Genre Tags Web PageCount LanguageISO Format BlackAndWhite Manga Characters Teams "
    "Locations ScanInformation StoryArc StoryArcNumber SeriesGroup AgeRating Pages CommunityRating "
    "MainCharacterOrTeam Review GTIN"
).split()


@dataclass
class Book:
    path: Path
    revision: tuple
    metadata: dict = field(default_factory=dict)
    cover: bytes | None = None


def revision(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def natural_key(name):
    return [(1, int(part)) if part.isdecimal() else (0, part.casefold())
            for part in re.split(r"([0-9]+)", name)]


def pages(archive):
    return sorted(
        (entry.filename for entry in archive.infolist()
         if not entry.is_dir()
         and not any(part.startswith((".", "__MACOSX")) for part in entry.filename.split("/"))
         and Path(entry.filename).suffix.lower() in IMAGES),
        key=natural_key,
    )


def limited_read(archive, name, limit):
    if archive.getinfo(name).file_size > limit:
        raise ValueError(f"{name} supera il limite di lettura.")
    return archive.read(name)


def xml(archive, name):
    return ET.fromstring(limited_read(archive, name, MAX_XML))


def comic_info(archive):
    names = [name for name in archive.namelist() if name.casefold() == "comicinfo.xml"]
    if len(names) > 1:
        raise ValueError("L’archivio contiene più file ComicInfo.xml.")
    return (names[0], xml(archive, names[0])) if names else ("ComicInfo.xml", ET.Element("ComicInfo"))


def page_index(page):
    try:
        return int(page.get("Image", "-1"))
    except ValueError:
        return -1


def front_page(info, images):
    for page in info.findall("Pages/Page"):
        index = page_index(page)
        if page.get("Type") == "FrontCover" and 0 <= index < len(images):
            return images[index]
    return images[0] if images else None


def epub_package(archive):
    root = xml(archive, "META-INF/container.xml")
    item = root.find(".//{*}rootfile")
    if item is None or not item.get("full-path"):
        raise ValueError("EPUB privo di file OPF.")
    name = item.get("full-path")
    package = xml(archive, name)
    metadata = package.find(OPF + "metadata")
    manifest = package.find(OPF + "manifest")
    if metadata is None or manifest is None:
        raise ValueError("Manifest o metadati EPUB mancanti.")
    return name, package, metadata, manifest


def epub_cover(metadata, manifest):
    for item in manifest:
        if "cover-image" in item.get("properties", "").split():
            return item
    old = metadata.find(f"{OPF}meta[@name='cover']")
    if old is None:
        return None
    return next((item for item in manifest if item.get("id") == old.get("content")), None)


def epub_path(name, href):
    return posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(href)))


def read_book(path):
    stamp = revision(path)
    values = {}
    with zipfile.ZipFile(path) as archive:
        if path.suffix.lower() == ".epub":
            name, _, metadata, manifest = epub_package(archive)
            for key, tag in EPUB_FIELDS.items():
                texts = [node.text for node in metadata.findall(DC + tag) if node.text]
                if texts:
                    values[key] = ", ".join(texts) if key in {"Writer", "Genre"} else texts[0]
            for identifier in metadata.findall(DC + "identifier"):
                isbn = parse_isbn(identifier.text or "")
                if isbn:
                    values["GTIN"] = isbn
                    break
            for item in metadata.findall(OPF + "meta"):
                prop = item.get("property") or item.get("name")
                key = EPUB_SERIES.get(prop)
                if key and (item.text or item.get("content")):
                    values[key] = item.text or item.get("content")
            cover = epub_cover(metadata, manifest)
            filename = epub_path(name, cover.get("href")) if cover is not None and cover.get("href") else None
        else:
            _, info = comic_info(archive)
            if info.tag != "ComicInfo":
                raise ValueError("Il file ComicInfo.xml è privo dell’elemento ComicInfo.")
            images = pages(archive)
            if not images:
                raise ValueError("Nessuna pagina immagine nell’archivio.")
            values = {key: info.findtext(key) for key in FIELDS if info.findtext(key)}
            filename = front_page(info, images)
        cover_bytes = None
        if filename and filename in archive.namelist() and archive.getinfo(filename).file_size <= MAX_IMAGE:
            cover_bytes = archive.read(filename)
    if revision(path) != stamp:
        raise ValueError("Il file è cambiato durante la lettura. Riaprilo.")
    return Book(path, stamp, values, cover_bytes)


def parse_isbn(text):
    for value in re.findall(r"(?<![0-9])(?:97[89][ -]?(?:[0-9][ -]?){9}[0-9]|[0-9]{9}[0-9Xx])(?![0-9])", text):
        isbn = re.sub(r"[ -]", "", value).upper()
        if len(isbn) == 13:
            matches = sum(int(char) * (1 if index % 2 == 0 else 3) for index, char in enumerate(isbn)) % 10 == 0
        else:
            matches = sum((10 if char == "X" else int(char)) * (10 - index)
                          for index, char in enumerate(isbn)) % 11 == 0
        if matches:
            return isbn
    return ""


def image_bytes(data, fmt="JPEG"):
    if len(data) > MAX_IMAGE:
        raise ValueError("La copertina supera 24 MB.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as original:
            source = ImageOps.exif_transpose(original)
            source.thumbnail((2200, 3200), Image.Resampling.LANCZOS)
            if fmt == "JPEG":
                rgba = source.convert("RGBA")
                source = Image.new("RGB", rgba.size, "white")
                source.paste(rgba, mask=rgba.getchannel("A"))
            output = io.BytesIO()
            source.save(output, format=fmt, quality=91)
            return output.getvalue()


def as_xml(element):
    return ET.tostring(element, encoding="utf-8", xml_declaration=True)


def comic_changes(archive, fields, cover):
    original, info = comic_info(archive)
    for key, value in fields.items():
        node = info.find(key)
        if node is None:
            node = ET.SubElement(info, key)
        node.text = value
    updates = {}
    additions = {}
    if cover:
        images = pages(archive)
        known_cover = next((name for name in images if re.fullmatch(r"!+MangaIndex-Cover\.jpg", name)), None)
        page_data = info.find("Pages")
        if page_data is None:
            page_data = ET.SubElement(info, "Pages")
        if known_cover:
            name = known_cover
            new_images = images
            updates[name] = image_bytes(cover)
        else:
            name = "!MangaIndex-Cover.jpg"
            occupied = {item.casefold() for item in archive.namelist()}
            while name.casefold() in occupied:
                name = "!" + name
            new_images = sorted([name, *images], key=natural_key)
            inserted = new_images.index(name)
            additions[name] = image_bytes(cover)
            for page in page_data.findall("Page"):
                index = page_index(page)
                if inserted <= index < len(images):
                    page.set("Image", str(index + 1))
        target = new_images.index(name)
        marked = None
        for page in page_data.findall("Page"):
            if page_index(page) == target:
                marked = page
            elif page.get("Type") == "FrontCover":
                page.attrib.pop("Type")
        if marked is None:
            marked = ET.Element("Page", Image=str(target))
            page_data.insert(0, marked)
        marked.set("Type", "FrontCover")
        for key in ("ImageSize", "ImageWidth", "ImageHeight"):
            marked.attrib.pop(key, None)
        count = info.find("PageCount")
        if count is None:
            count = ET.SubElement(info, "PageCount")
        count.text = str(len(new_images))
    order = {key: index for index, key in enumerate(COMIC_ORDER)}
    info[:] = sorted(info, key=lambda node: order.get(node.tag, len(order)))
    (updates if original in archive.namelist() else additions)[original] = as_xml(info)
    return updates, additions


EPUB_FIELDS = {
    "Title": "title", "Writer": "creator", "Publisher": "publisher", "Year": "date",
    "LanguageISO": "language", "Genre": "subject", "Web": "source", "Summary": "description",
}
EPUB_SERIES = {"belongs-to-collection": "Series", "group-position": "Volume",
               "calibre:series": "Series", "calibre:series_index": "Volume"}
EPUB_COVER_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG", "image/gif": "GIF",
                      "image/webp": "WEBP"}


def writable_fields(path):
    if path.suffix.lower() == ".epub":
        return {*EPUB_FIELDS, *EPUB_SERIES.values(), "GTIN"}
    return set(FIELDS)


def epub_changes(archive, fields, cover):
    if "META-INF/encryption.xml" in archive.namelist():
        raise ValueError("Questo EPUB contiene risorse cifrate o protette.")
    name, package, metadata, manifest = epub_package(archive)
    modern = package.get("version", "").startswith("3")
    for key, tag in EPUB_FIELDS.items():
        if key in fields:
            node = metadata.find(DC + tag)
            if node is None:
                node = ET.SubElement(metadata, DC + tag)
            node.text = fields[key]
    if fields.get("GTIN"):
        node = next((entry for entry in metadata.findall(DC + "identifier")
                     if entry.get("id") != package.get("unique-identifier") and parse_isbn(entry.text or "")), None)
        if node is None:
            node = ET.SubElement(metadata, DC + "identifier")
        node.text = "urn:isbn:" + fields["GTIN"]

    def meta(key, value, **attributes):
        attr = "property" if modern else "name"
        node = next((entry for entry in metadata.findall(OPF + "meta")
                     if entry.get(attr) == key and entry.get("refines") == attributes.get("refines")), None)
        if node is None:
            node = ET.SubElement(metadata, OPF + "meta", {attr: key, **attributes})
        if modern:
            node.text = value
        else:
            node.set("content", value)
        return node

    if modern and (fields.get("Series") or fields.get("Volume")):
        collection = metadata.find(f"{OPF}meta[@property='belongs-to-collection']")
        if fields.get("Series"):
            collection = meta("belongs-to-collection", fields["Series"])
        if collection is not None:
            if not collection.get("id"):
                ids = {node.get("id") for node in package.iter()}
                identifier = "mangaindex-series"
                while identifier in ids:
                    identifier += "-1"
                collection.set("id", identifier)
            refines = "#" + collection.get("id")
            meta("collection-type", "series", refines=refines)
            if fields.get("Volume"):
                meta("group-position", fields["Volume"], refines=refines)
    elif not modern:
        for key, value in (("calibre:series", fields.get("Series")), ("calibre:series_index", fields.get("Volume"))):
            if value:
                meta(key, value)
    if modern:
        from datetime import UTC, datetime
        meta("dcterms:modified", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    updates, additions = {}, {}
    if cover:
        item = epub_cover(metadata, manifest)
        existing = epub_path(name, item.get("href", "")) if item is not None else ""
        fmt = EPUB_COVER_FORMATS.get(item.get("media-type")) if item is not None else None
        if fmt and existing in archive.namelist():
            updates[existing] = image_bytes(cover, fmt)
        else:
            filename = "mangaindex-cover.jpg"
            ids = {node.get("id") for node in package.iter()}
            identifier = "mangaindex-cover"
            while epub_path(name, filename) in archive.namelist():
                filename = "new-" + filename
            while identifier in ids:
                identifier += "-1"
            if item is not None and item.get("properties"):
                properties = [prop for prop in item.get("properties").split() if prop != "cover-image"]
                if properties:
                    item.set("properties", " ".join(properties))
                else:
                    item.attrib.pop("properties")
            item = ET.SubElement(manifest, OPF + "item", id=identifier, href=filename, **{"media-type": "image/jpeg"})
            additions[epub_path(name, filename)] = image_bytes(cover)
        if modern:
            properties = item.get("properties", "").split()
            if "cover-image" not in properties:
                item.set("properties", " ".join([*properties, "cover-image"]))
        legacy = metadata.find(f"{OPF}meta[@name='cover']")
        if legacy is not None:
            legacy.set("content", item.get("id"))
        elif not modern:
            meta("cover", item.get("id"))
    updates[name] = as_xml(package)
    return updates, additions


def write_book(book, values, cover, progress=None):
    path = book.path
    allowed = writable_fields(path)
    fields = {key: value.strip() for key, value in values.items() if key in allowed and value.strip()}
    is_epub = path.suffix.lower() == ".epub"
    if not fields and not cover:
        raise ValueError("Seleziona almeno un metadato o una copertina.")
    if revision(path) != book.revision:
        raise ValueError("Il file è cambiato da quando è stato aperto. Riaprilo.")
    if path.is_symlink() or path.suffix.lower() not in SUPPORTED:
        raise ValueError("Formato o percorso non scrivibile.")
    for key in ("Year", "Volume") if not is_epub else ("Year",):
        if key in fields and not re.fullmatch(r"[0-9]+", fields[key]):
            raise ValueError(f"{FIELDS[key]} deve essere un numero intero.")
    if "GTIN" in fields and not parse_isbn(fields["GTIN"]):
        raise ValueError("Verifica l’ISBN inserito.")
    if "GTIN" in fields:
        fields["GTIN"] = parse_isbn(fields["GTIN"])
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mangaindex-", suffix=path.suffix, delete=False) as handle:
            temp = Path(handle.name)
        with zipfile.ZipFile(path) as original, zipfile.ZipFile(temp, "w", allowZip64=True) as updated:
            if len(set(original.namelist())) != len(original.namelist()):
                raise ValueError("L’archivio contiene nomi di file duplicati.")
            handler = epub_changes if is_epub else comic_changes
            updates, additions = handler(original, fields, cover)
            updated.comment = original.comment
            if not is_epub:
                for name, data in additions.items():
                    if name != "ComicInfo.xml":
                        updated.writestr(name, data, compress_type=zipfile.ZIP_STORED)
            entries = original.infolist()
            if is_epub:
                updated.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
                entries = [entry for entry in entries if entry.filename != "mimetype"]
            total = sum(entry.file_size for entry in entries if entry.filename not in updates)
            processed = 0
            last_report = time.monotonic()
            for entry in entries:
                if entry.filename in updates:
                    updated.writestr(copy(entry), updates[entry.filename])
                else:
                    output_entry = copy(entry)
                    if (entry.file_size and entry.compress_type == zipfile.ZIP_DEFLATED
                            and entry.compress_size >= entry.file_size * .995
                            and Path(entry.filename).suffix.lower() in IMAGES):
                        output_entry.compress_type = zipfile.ZIP_STORED
                    with original.open(entry) as source, updated.open(
                            output_entry, "w", force_zip64=entry.file_size >= 2**31) as target:
                        chunk = source.read(1024 * 1024)
                        while chunk:
                            target.write(chunk)
                            processed += len(chunk)
                            if progress is not None and time.monotonic() - last_report >= .15:
                                progress(processed / max(total, 1))
                                last_report = time.monotonic()
                            chunk = source.read(1024 * 1024)
            for name, data in additions.items():
                if is_epub or name == "ComicInfo.xml":
                    updated.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
        if progress is not None:
            progress(1)
        checked = read_book(temp)
        with temp.open("rb+") as handle:
            os.fsync(handle.fileno())
        if revision(path) != book.revision:
            raise ValueError("Il file originale è cambiato durante il salvataggio.")
        shutil.copymode(path, temp)
        os.replace(temp, path)
        temp = None
        return Book(path, revision(path), checked.metadata, checked.cover)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)

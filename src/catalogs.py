import html
import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from difflib import SequenceMatcher
from html.parser import HTMLParser
from urllib.parse import quote, urlencode, urljoin, urlsplit

import requests

from library import MAX_IMAGE, parse_isbn

HEADERS = {"User-Agent": "MangaIndex/1.0", "Accept-Language": "it-IT,it;q=0.9,en;q=0.7"}
VOLUME = re.compile(r"(?<!\w)(?:vol(?:ume)?|tomo|tank[oō]bon|band|tome|v)\.?\s*0*(\d{1,4})(?!\d)", re.I)
CHAPTER = re.compile(r"(?<!\w)(?:cap(?:itolo)?|ch(?:apter)?)\.?\s*0*(\d+(?:\.\d+)?)", re.I)
SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Match:
    source: str
    fields: dict
    image: str = ""
    cover_kind: str = "Edizione"


def tidy(value):
    return SPACE.sub(" ", html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))).strip()


def normalized(value):
    text = unicodedata.normalize("NFKD", value.casefold())
    return re.sub(r"[\W_]+", " ", "".join(char for char in text if not unicodedata.combining(char))).strip()


def hint(path, fields):
    name = re.sub(r"\[[^\]]+\]", " ", path.stem).replace("_", " ")
    title = fields.get("Series") or fields.get("Title") or name
    volume = fields.get("Volume") or number_in(name, VOLUME) or number_in(title, VOLUME)
    if volume == "0":
        volume = number_in(name, VOLUME) or ("0" if re.search(r"vol\.?\s*0\b", name, re.I) else "")
    isbn = parse_isbn(fields.get("GTIN", "")) or parse_isbn(name)
    cleaned = VOLUME.split(title, maxsplit=1)[0]
    cleaned = CHAPTER.split(cleaned, maxsplit=1)[0]
    if isbn:
        cleaned = cleaned.replace(isbn, "")
    if not fields.get("Series") and not fields.get("Title") and not volume:
        tail = re.fullmatch(r"(.+?)\s+0*(\d{1,3})", cleaned)
        if tail:
            cleaned, volume = tail.groups()
    if not cleaned.strip(" .-_") or re.fullmatch(r"\d+", cleaned.strip()):
        cleaned = path.parent.name
    return SPACE.sub(" ", cleaned).strip(" .-_"), volume, isbn


def number_in(text, pattern=VOLUME):
    match = pattern.search(text)
    return (match.group(1).lstrip("0") or "0") if match else ""


def edition_volume(match):
    title = match.fields.get("Title", "")
    volume = number_in(title)
    if not volume and match.source == "Apple Books":
        tail = re.search(r"\s+(\d{1,3})$", title)
        volume = (tail.group(1).lstrip("0") or "0") if tail else ""
    return volume


def get(url, *, params=None, limit=4 * 1024 * 1024, post=None):
    if urlsplit(url).scheme != "https":
        raise ValueError("È richiesto un indirizzo HTTPS.")
    with requests.request("POST" if post is not None else "GET", url, params=params, json=post,
                          headers=HEADERS, timeout=(5, 9), stream=True) as response:
        response.raise_for_status()
        document = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            document.extend(chunk)
            if len(document) > limit:
                raise ValueError("Risposta troppo grande.")
        return bytes(document)


def download_cover(url):
    return get(url, limit=MAX_IMAGE)


def localized(values, *preferences):
    if not isinstance(values, dict):
        return ""
    return next((values[lang] for lang in preferences if values.get(lang)), next(iter(values.values()), ""))


def mangadex(title, volume, isbn):
    base = "https://api.mangadex.org"
    payload = json.loads(get(base + "/manga", params=[
        ("title", title), ("limit", 5), ("order[relevance]", "desc"),
        *[("includes[]", key) for key in ("cover_art", "author", "artist")],
        *[("contentRating[]", key) for key in ("safe", "suggestive", "erotica")],
    ]))
    results = []
    for item in payload.get("data", []):
        attrs = item["attributes"]
        primary = localized(attrs.get("title"), "it", "en", "ja-ro")
        aliases = [value for alt in attrs.get("altTitles", []) for value in alt.values()]
        name = max([primary, *aliases], key=lambda value: similarity(value, title))
        rel = item.get("relationships", [])
        authors = {role: ", ".join(dict.fromkeys(r.get("attributes", {}).get("name") or ""
                                               for r in rel if r["type"] == role)).strip(", ")
                   for role in ("author", "artist")}
        fields = {
            "Title": name, "Series": name,
            "Summary": tidy(localized(attrs.get("description"), "it", "en")),
            "Writer": authors["author"], "Penciller": authors["artist"],
            "Genre": ", ".join(filter(None, (localized(tag["attributes"].get("name"), "it", "en")
                                            for tag in attrs.get("tags", [])
                                            if tag["attributes"].get("group") == "genre"))),
            "Web": "https://mangadex.org/title/" + item["id"],
        }
        cover = next((r.get("attributes") or {} for r in rel if r["type"] == "cover_art"), {})
        if volume and not same_volume(volume, cover.get("volume")) and similarity(name, title) >= .78:
            try:
                cover_data = json.loads(get(base + "/cover", params={"manga[]": item["id"], "limit": 100}))
                available = [entry["attributes"] for entry in cover_data.get("data", [])
                             if same_volume(volume, entry["attributes"].get("volume"))]
                cover = min(available, key=lambda value: {"it": 0, "ja": 1, "en": 2}.get(value.get("locale"), 3),
                            default=cover)
            except (requests.RequestException, ValueError):
                pass
        image = f"https://uploads.mangadex.org/covers/{item['id']}/{quote(cover['fileName'])}" if cover.get("fileName") else ""
        kind = f"Copertina vol. {cover['volume']}" if cover.get("volume") else "Copertina di serie"
        results.append(Match("MangaDex", fields, image, kind))
    return results


def apple_books(title, volume, isbn):
    query = title + (f" {volume}" if volume else "")
    payload = json.loads(get("https://itunes.apple.com/search",
                             params={"term": query, "country": "it", "entity": "ebook", "limit": 16}))
    result = []
    for data in payload.get("results", []):
        name, page = data.get("trackName", ""), data.get("trackViewUrl", "")
        genres = data.get("genres") or []
        if not name or not page.startswith("https://") or not any("manga" in genre.lower() for genre in genres):
            continue
        artwork = data.get("artworkUrl100", "")
        cover = re.sub(r"/100x100bb\.", "/600x600bb.", artwork)
        fields = {
            "Title": name, "Writer": tidy(data.get("artistName")), "Year": (data.get("releaseDate") or "")[:4],
            "Summary": tidy(data.get("description")), "Genre": ", ".join(genres), "Web": page,
            "GTIN": parse_isbn(urlsplit(artwork).path.rsplit("/", 2)[-2]) if "/" in urlsplit(artwork).path else "",
        }
        result.append(Match("Apple Books", fields, cover))
    return result


class ProductHTML(HTMLParser):
    def __init__(self, data):
        super().__init__()
        self.meta = {}
        self.links = []
        self.doc = []
        self.cards = {}
        self._card = None
        self._author = False
        self._json = None
        self.feed(data.decode("utf-8", errors="replace"))

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta":
            key = values.get("property") or values.get("name") or values.get("itemprop")
            value = values.get("content")
            if key and value:
                self.meta.setdefault(key, value)
        elif tag == "script" and values.get("type") == "application/ld+json":
            self._json = []
        elif tag == "a" and values.get("href"):
            self.links.append(values["href"])
            if self._card is not None and re.search(r"/e/[A-Z0-9]{10}(?:[/?]|$)", values["href"]):
                self._author = True
        elif tag == "img" and values.get("id") in {"landingImage", "imgBlkFront", "ebooksImgBlkFront"}:
            value = values.get("data-old-hires") or values.get("src")
            if value:
                self.meta.setdefault("amazon:image", value)
        elif tag == "div" and values.get("data-component-type") == "s-search-result":
            asin = values.get("data-asin") or ""
            self._card = self.cards.setdefault(asin, {}) if re.fullmatch(r"[A-Z0-9]{10}", asin) else None
        elif tag == "img" and self._card is not None and "s-image" in (values.get("class") or "").split():
            images = [entry.strip().split()[0] for entry in (values.get("srcset") or "").split(",") if entry.strip()]
            self._card["image"] = images[-1] if images else values.get("src", "")
            self._card["title"] = values.get("alt", "")
        elif tag == "h2" and self._card is not None and values.get("aria-label"):
            self._card["title"] = values["aria-label"]

    def handle_data(self, data):
        if self._json is not None:
            self._json.append(data)
        if self._author and self._card is not None and data.strip():
            self._card.setdefault("author", tidy(data))

    def handle_endtag(self, tag):
        if tag == "script" and self._json is not None:
            try:
                self.doc.append(json.loads("".join(self._json)))
            except ValueError:
                pass
            self._json = None
        if tag == "a":
            self._author = False


def schema_objects(data):
    if isinstance(data, dict):
        yield data
        for key in ("@graph", "mainEntity"):
            yield from schema_objects(data.get(key))
    elif isinstance(data, list):
        for item in data:
            yield from schema_objects(item)


def names(value):
    if isinstance(value, list):
        return ", ".join(filter(None, (names(item) for item in value)))
    if isinstance(value, dict):
        return tidy(value.get("name"))
    return tidy(value)


def image_url(value):
    if isinstance(value, list):
        return next((url for image in value if (url := image_url(image))), "")
    if isinstance(value, dict):
        return value.get("contentUrl") or value.get("url") or ""
    return value if isinstance(value, str) else ""


def store_id(link, source):
    url = urlsplit(link)
    if url.scheme != "https" or url.username or url.password or url.port is not None:
        return ""
    if source == "Kobo" and url.hostname in {"www.kobo.com", "kobo.com"}:
        match = re.fullmatch(r"/[a-z]{2}/[a-z]{2}/ebook/([\w%.-]+)/?", url.path, re.I)
    elif source == "Amazon" and url.hostname in {"www.amazon.it", "amazon.it"}:
        match = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:/|$)", url.path, re.I)
    else:
        return ""
    return match.group(1) if match else ""


def store_item(source, url):
    identifier = store_id(url, source)
    if not identifier:
        raise ValueError("Incolla il link alla scheda di un libro su Kobo o Amazon.it.")
    url = (f"https://www.kobo.com/it/it/ebook/{identifier}" if source == "Kobo"
           else f"https://www.amazon.it/dp/{identifier.upper()}")
    raw = get(url, limit=8 * 1024 * 1024)
    data = ProductHTML(raw)
    product = next((item for item in schema_objects(data.doc)
                    if any(kind in ("Book", "Product") for kind in
                           ([item["@type"]] if isinstance(item.get("@type"), str) else item.get("@type") or []))), {})
    title = tidy(product.get("name") or data.meta.get("og:title") or data.meta.get("twitter:title"))
    title = re.split(r"\s+(?:eBook di|\| Rakuten Kobo|[:|]\s*Amazon\.it)", title, maxsplit=1, flags=re.I)[0].strip()
    image = image_url(product.get("image")) or data.meta.get("amazon:image") or data.meta.get("og:image") or data.meta.get("twitter:image") or ""
    image = urljoin(url, image) if image else ""
    if not title or not image or title.casefold().strip(". ") in {"amazon.it", "amazon", "rakuten kobo"}:
        raise ValueError(f"{source} non ha restituito una scheda con titolo e immagine.")
    isbn = parse_isbn(str(product.get("isbn") or product.get("gtin13") or data.meta.get("book:isbn") or ""))
    if not isbn and source == "Amazon":
        isbn = parse_isbn(identifier)
    if not isbn:
        isbn_label = re.search(r'(?:ISBN(?:-13)?)[^0-9]{0,100}(97[89][0-9 -]{10,18})', raw.decode("utf-8", "ignore"), re.I)
        if isbn_label:
            isbn = parse_isbn(isbn_label.group(1))
    date = str(product.get("datePublished") or data.meta.get("book:release_date") or "")
    language = product.get("inLanguage") or data.meta.get("book:language") or ""
    fields = {
        "Title": title, "Writer": names(product.get("author") or data.meta.get("book:author")),
        "Publisher": names(product.get("publisher")), "GTIN": isbn,
        "LanguageISO": language if isinstance(language, str) and re.fullmatch(r"[a-z]{2,3}(?:-[a-zA-Z]{2,4})?", language) else "",
        "Year": date[:4] if re.match(r"[0-9]{4}", date) else "",
        "Summary": tidy(product.get("description") or data.meta.get("og:description")),
        "Web": url,
    }
    return Match(source, fields, image)


def store_url(source, query):
    if source == "Kobo":
        return "https://www.kobo.com/it/it/search?" + urlencode({"query": query})
    return "https://www.amazon.it/s?" + urlencode({"k": query, "i": "stripbooks"})


def store_search(source, title, volume, isbn):
    query = isbn or title + (f" vol. {volume}" if volume else "")
    url = store_url(source, query)
    data = ProductHTML(get(url, limit=8 * 1024 * 1024))
    links = [urljoin(url, link) for link in data.links]
    if source == "Amazon":
        cards = []
        for asin, data_card in data.cards.items():
            if data_card.get("title") and data_card.get("image", "").startswith("https://"):
                page = f"https://www.amazon.it/dp/{asin}"
                fields = {"Title": tidy(data_card["title"]), "Writer": data_card.get("author", ""),
                          "GTIN": parse_isbn(asin), "Web": page}
                cards.append(Match(source, fields, data_card["image"]))
        if cards:
            return cards[:12]
    seen = set()
    items = []
    for link in links:
        identifier = store_id(link, source)
        if identifier and identifier not in seen:
            seen.add(identifier)
            items.append(link)
        if len(items) == 4:
            break
    if not items:
        raise ValueError("Nessuna scheda leggibile nei risultati. Puoi aprire lo store o incollare un link.")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(store_item, source, item) for item in items]
        results = []
        for future in futures:
            try:
                results.append(future.result())
            except (requests.RequestException, ValueError):
                continue
    if not results:
        raise ValueError("Schede non leggibili. Puoi aprire lo store o incollare un link.")
    return results


def similarity(left, right):
    left = normalized(VOLUME.split(left, maxsplit=1)[0])
    right = normalized(right)
    return SequenceMatcher(None, left, right).ratio()


def same_volume(left, right):
    return bool(left and right and str(left).lstrip("0") == str(right).lstrip("0"))


def rank(match, title, volume, isbn):
    actual = edition_volume(match)
    score = similarity(match.fields.get("Series") or match.fields.get("Title", ""), title) * 55
    if isbn and parse_isbn(match.fields.get("GTIN", "")) == isbn:
        score += 100
    if volume and actual:
        score += 25 if same_volume(volume, actual) else -35
    if volume and match.source == "MangaDex" and match.cover_kind.startswith("Copertina vol. "):
        cover_volume = match.cover_kind.removeprefix("Copertina vol. ")
        score += 20 if same_volume(volume, cover_volume) else -25
    if match.fields.get("LanguageISO", "").lower() == "it":
        score += 8
    if match.image:
        score += 4
    return score


def apple_compatible(match, title, volume, isbn):
    found_isbn = parse_isbn(match.fields.get("GTIN", ""))
    if isbn and found_isbn:
        return isbn == found_isbn
    candidate = match.fields.get("Title", "")
    found_volume = edition_volume(match)
    if found_volume and not number_in(candidate):
        candidate = re.sub(r"\s+\d{1,3}$", "", candidate)
    if volume or found_volume:
        if not same_volume(volume, found_volume):
            return False
    return similarity(candidate, title) >= .9


def preferred_matches(results, title, volume, isbn):
    return sorted(results, key=lambda match: (
        match.source == "Apple Books",
        match.source == "Apple Books" and apple_compatible(match, title, volume, isbn),
        rank(match, title, volume, isbn)), reverse=True)


def search(title, volume, isbn, notify):
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {
            pool.submit(store_search, "Kobo", title, volume, isbn): "Kobo",
            pool.submit(store_search, "Amazon", title, volume, isbn): "Amazon",
            pool.submit(apple_books, title, volume, isbn): "Apple Books",
            pool.submit(mangadex, title, volume, isbn): "MangaDex",
        }
        for job in as_completed(jobs):
            source = jobs[job]
            try:
                matches = job.result()
                notify(source, matches, "")
            except requests.HTTPError as error:
                code = error.response.status_code
                notify(source, [], f"Risposta HTTP {code}.")
            except requests.RequestException:
                notify(source, [], "Connessione non disponibile o scaduta.")
            except (KeyError, TypeError, ValueError) as error:
                notify(source, [], str(error) if isinstance(error, ValueError) else "Risposta inattesa.")

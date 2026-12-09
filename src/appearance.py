import sys
from dataclasses import dataclass

from PIL import Image, ImageDraw


@dataclass(frozen=True)
class Palette:
    background: str
    panel: str
    raised: str
    inset: str
    text: str
    muted: str
    line: str
    accent: str
    on_accent: str
    hover: str
    selection: str
    good: str
    warning: str


PALETTES = {
    "dark": Palette("#171619", "#201F23", "#2B2930", "#1A191D", "#F5F2F7", "#BEB9C7",
                    "#413D48", "#C7B4F7", "#241836", "#D7C6FF", "#3A3150", "#9DD6BA", "#F3C583"),
    "light": Palette("#F3F0F5", "#FFFDFF", "#EEE9F2", "#F8F5FA", "#241D2D", "#655B70",
                     "#D9D0E0", "#6548A2", "#FFFFFF", "#573D91", "#EAE0FA", "#326C52", "#83551D"),
}


def system_theme():
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if light else "dark"
        except OSError:
            pass
    return "dark"


def rounded_surface(fill, stroke, *, size=21, radius=7):
    side = size * 3
    image = Image.new("RGBA", (side, side))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, side - 2, side - 2), radius=radius * 3, fill=fill, outline=stroke, width=3)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def brand_mark(size):
    image = Image.new("RGBA", (192, 192))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((3, 3, 188, 188), radius=46, fill="#49396A")
    draw.rounded_rectangle((13, 13, 178, 178), radius=36, outline="#8C76B4", width=2)
    draw.rounded_rectangle((39, 49, 64, 144), radius=6, fill="#C5AEF4")
    draw.rounded_rectangle((73, 35, 101, 144), radius=6, fill="#EEE5FC")
    spine = Image.new("RGBA", (30, 107))
    spine_draw = ImageDraw.Draw(spine)
    spine_draw.rounded_rectangle((1, 1, 28, 105), radius=6, fill="#B796E8")
    spine_draw.rounded_rectangle((8, 18, 21, 22), radius=2, fill="#49396A")
    tilted = spine.rotate(16, Image.Resampling.BICUBIC, expand=True)
    image.alpha_composite(tilted, (104, 31))
    draw.rounded_rectangle((46, 63, 57, 67), radius=2, fill="#49396A")
    draw.rounded_rectangle((81, 52, 94, 56), radius=2, fill="#49396A")
    return image.resize((size, size), Image.Resampling.LANCZOS)

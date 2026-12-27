"""One theme for decks, documents and workbooks, so every file LumaCode makes looks like one family.

`blue` is the default, `warm` is for when the owner asks for it. cool, mono and ink still load for old specs.
Text roles (ink, soft, muted, accent, positive, negative, info, gold) hold 4.5:1 on bg and card;
accent2 is bright and decorative only. Fonts can be replaced on one machine, without touching this file:
settings.json {"office_fonts": {"blue": {"head": "...", "body": "...", "num": "..."}}}."""
from __future__ import annotations

DEFAULT = "blue"
PRIMARY = ("blue", "warm")

_BLUE = dict(
    bg="#FFFFFF", panel="#F3F7FA", card="#F3F7FA", ink="#14232E", soft="#3F525F", muted="#5E707D", line="#D6DFE6",
    accent="#00659A", accent2="#42B0D5", positive="#1B7240", negative="#B3261E", info="#00659A", gold="#8A6410",
    dark="#00243D", on_dark="#FFFFFF", on_dark_muted="#B4C9D6", dark_accent="#42B0D5",
    tint_accent="#DCEFF7", tint_positive="#DDEFE4", tint_negative="#F8E0DE", tint_info="#DCEFF7",
    tint_neutral="#E9EEF2", tint_gold="#FBF0CF",
    cats=["#00659A", "#42B0D5", "#00243D", "#B85C00", "#6B4FA8", "#0E7C86"],
    cat_tints=["#DCEFF7", "#E3F4FA", "#DDE4EA", "#F6E6D3", "#E9E3F4", "#D8ECEE"],
    accents=["#00659A", "#1B7240", "#00243D"], fonts=dict(head="Arial", body="Arial", num="Arial"), head_bold=True)

_WARM = dict(
    bg="#F7F3EA", panel="#F0EADC", card="#FFFDF9", ink="#1F2D38", soft="#51606B", muted="#6E655C", line="#E5DDCD",
    accent="#A84521", accent2="#D98A5F", positive="#5C6B39", negative="#A3342A", info="#2E5276", gold="#7F6210",
    dark="#1E2B38", on_dark="#F7F3EA", on_dark_muted="#C9C2B4", dark_accent="#E08A62",
    tint_accent="#F2E1D5", tint_positive="#E3E7D6", tint_negative="#F0DBD5", tint_info="#DCE5EE",
    tint_neutral="#ECE3D2", tint_gold="#F4E9CC",
    cats=["#A84521", "#2E5276", "#5C6B39", "#B07A1E", "#7A4E86", "#2E8079"],
    cat_tints=["#F2E1D5", "#DCE5EE", "#E3E7D6", "#F1E7CE", "#E8DEEC", "#D7E8E5"],
    accents=["#A84521", "#5C6B39", "#2E5276"], fonts=dict(head="Georgia", body="Calibri", num="Calibri"),
    head_bold=False)


_NIGHT = dict(  # picture-led decks: the photographs bring the colour, the page stays out of their way
    bg="#05070F", panel="#0E1322", card="#10172A", ink="#F6F4EE", soft="#CFD5E1", muted="#98A2B5", line="#2A3348",
    accent="#F2C14E", accent2="#6FA8FF", positive="#7CD6A2", negative="#FF8E7A", info="#8DBBFF", gold="#F2C14E",
    dark="#05070F", on_dark="#F6F4EE", on_dark_muted="#B9C1D0", dark_accent="#F2C14E",
    tint_accent="#2B2614", tint_positive="#12291F", tint_negative="#321A18", tint_info="#142238",
    tint_neutral="#1A2134", tint_gold="#2B2614",
    cats=["#F2C14E", "#6FA8FF", "#FF8E7A", "#7CD6A2", "#C6A2FF", "#6FDDE6"],
    cat_tints=["#2B2614", "#142238", "#321A18", "#12291F", "#231B38", "#12292C"],
    accents=["#F2C14E", "#6FA8FF", "#FF8E7A"], fonts=dict(head="Georgia", body="Calibri", num="Georgia"), head_bold=False)


# The light side of picture-led decks: one soft ground colour through the whole deck, chosen for the subject. The first
# colour is the paper, the second the dark tone of the same family for small words on it. They match the drawn scenes' tints.
GROUNDS = {"sand": ("#F8E9CF", "#7F5022"), "ice": ("#DDF0F8", "#22607A"), "blush": ("#FCE4DA", "#8C3F27"), "mint": ("#DFF3E1", "#276845"),
           "butter": ("#FFF2C6", "#785510"), "lilac": ("#ECE5FA", "#53408A")}


# The dark side has its deep colours too, the ones a drawn scene's lab takes: the page, and the cards on it.
DEEPS = {"night": ("#05070F", "#10172A"), "plum": ("#0D0518", "#201033"), "lagoon": ("#021217", "#08252C"), "wine": ("#13040D", "#2B0D1F"),
         "moss": ("#03120C", "#0B271D"), "indigo": ("#080620", "#151240")}


def _night(ground: str) -> dict:
    page, card = DEEPS[ground]
    return dict(_NIGHT, bg=page, dark=page, panel=card, card=card)


def _day(ground: str = "sand") -> dict:
    bg, deep = GROUNDS[ground]
    return dict(_NIGHT, bg=bg, panel="#FFFDF9", card="#FFFDF9", ink="#2A2118", soft="#4E443A", muted="#6B6157", line="#D9CDBB",
                accent=deep, accent2="#E2571E", positive="#276845", negative="#A3342A", info=deep, gold="#785510",
                dark=bg, on_dark="#2A2118", on_dark_muted="#6B6157", dark_accent=deep,
                tint_accent="#FFFDF9", tint_positive="#E1EEDD", tint_negative="#F6DDD6", tint_info="#FFFDF9", tint_neutral="#FFFDF9", tint_gold="#FBEFC6",
                cats=[deep, "#E2571E", "#22607A", "#785510", "#53408A", "#276845"], cat_tints=["#FFFDF9"] * 6, accents=[deep, "#E2571E", "#22607A"])


def _old(base: dict, **kw) -> dict:
    """An older theme: its own colours over a full set of roles."""
    t = {**base, **kw}
    a = kw["accents"]
    t.update(accent=a[0], info=a[-1], cats=(a * 3)[:6], panel=kw["card"], soft=kw["muted"],
             fonts=dict(head="Georgia", body="Calibri", num="Calibri"), head_bold=False)
    return t


THEMES = {
    "blue": _BLUE,
    "warm": _WARM,
    "night": _NIGHT,
    "day": _day(),
    "cool": _old(_BLUE, bg="#FFFFFF", card="#F4F7FA", ink="#1F2A37", muted="#5B6B7B", line="#DCE3EA",
                 accents=["#2F6FB0", "#2E8B7A", "#C27B2F"]),
    "mono": _old(_BLUE, bg="#FFFFFF", card="#F5F5F5", ink="#222222", muted="#666666", line="#DDDDDD", dark="#222222",
                 dark_accent="#FFFFFF", accents=["#222222", "#666666", "#999999", "#C0392B"],
                 tint_accent="#E9E9E9", tint_info="#EFEFEF", cat_tints=["#E9E9E9"] * 6),
    "ink": _old(_WARM, bg="#1E1B18", card="#27231F", ink="#EDE6DC", muted="#A89F94", line="#3A342E", dark="#14110F",
                positive="#9AAE5C", negative="#E07A55", gold="#D9B45B", accents=["#E07A55", "#9AAE5C", "#7FA0C0"],
                tint_accent="#3A2A22", tint_positive="#2C3020", tint_negative="#3A2A22", tint_info="#232C35",
                tint_neutral="#2E2924", tint_gold="#38301D",
                cat_tints=["#3A2A22", "#2C3020", "#232C35"] * 2),
}


def get(name: str | None = None, ground: str | None = None) -> dict:
    """The theme's roles as a fresh dict, with this machine's fonts applied. ground: the paper of a day deck, the deep colour of a night one."""
    name = name or DEFAULT
    if name not in THEMES:
        raise ValueError(f"theme must be one of {', '.join(THEMES)}")
    own = _day(ground) if name == "day" and ground in GROUNDS else _night(ground) if name == "night" and ground in DEEPS else None
    t = {**(own or THEMES[name]), "name": name, "ground": ground if own else "night" if name == "night" else "sand"}
    t["fonts"] = {**t["fonts"], **_local_fonts(name)}
    return t


def _local_fonts(name: str) -> dict:
    from lumacode import crafts  # lazy: settings live in the data folder, never in the repo
    f = crafts.load_settings().get("office_fonts")
    f = f.get(name) if isinstance(f, dict) else None
    return {k: v for k, v in f.items() if k in ("head", "body", "num") and isinstance(v, str) and v.strip()} \
        if isinstance(f, dict) else {}


def house_fonts() -> set[str]:
    """Every font our own files may carry; the checkers flag anything else."""
    return {f for n in THEMES for f in get(n)["fonts"].values()}


def contrast(a: str, b: str) -> float:
    def lum(h):
        c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)

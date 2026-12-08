"""Build an editable InDesign deck (IDML) for LV NBA Scheme A.

Page 1: bowl diagram (linked JPG) with headline seat counts as live text.
Page 2: seat count table (linked vector PDF) with the tier key as live text.

Images are LINKED, not embedded. Their paths are written for LINK_ROOT, the
folder this repo is cloned to on the Windows PC. Rebuild with another root:

    python deck/build_scheme_a_deck.py --link-root "D:/Projects/Testing-Ground"

Outputs: deck/Scheme A Deck.idml and an HTML preview (deck/preview/).
"""

import argparse
import re
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import quote
from xml.dom import minidom
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
OUT_DIR = REPO / "deck"
IDML_PATH = OUT_DIR / "Scheme A Deck.idml"

# GitHub Desktop's default clone location on the PC (home folder taken from the
# claude-skills README). Change with --link-root if the repo lives elsewhere.
DEFAULT_LINK_ROOT = "C:/Users/16616/Documents/GitHub/Testing-Ground"

BOWL_FILE = "PS BowlDiagram SCHEME A.jpg"
TABLE_FILE = "LV_NBA_-_Seat_Count_Scheme_A.png.pdf"

W, H = 1200, 675
FONT = "Zuume Edge"

COLORS = {  # name -> RGB
    "Deck Ink": (35, 31, 32),
    "Deck Gray": (110, 110, 110),
    "Deck Rule": (200, 200, 200),
    "Scheme Gold": (183, 176, 122),  # sampled from the table's Upper Bowl fill
}

# name -> (font style, size, leading or None for auto, color, tracking)
PSTYLES = {
    "Deck Kicker": ("Bold", 16, None, "Deck Gray", 100),
    "Deck Title": ("Bold", 64, 58, "Deck Ink", 0),
    "Deck Stat Big": ("Bold", 88, 84, "Deck Ink", 0),
    "Deck Stat Label": ("Regular", 16, None, "Deck Gray", 75),
    "Deck Row Value": ("Bold", 26, 26, "Deck Ink", 0),
    "Deck Row Label": ("Regular", 15, 17, "Deck Ink", 0),
    "Deck Footnote": ("Regular", 11, 13, "Deck Gray", 0),
}


# ---------------------------------------------------------------- data check
def read_seat_counts(pdf_path):
    """Pull every row's seat count out of the PDF and check every subtotal."""
    text = subprocess.run(
        ["pdftotext", "-layout", str(pdf_path), "-"],
        check=True, capture_output=True, text=True,
    ).stdout
    sections, current, subtotals, grand = {}, None, {}, None
    heads = {
        "Standard Seating": "standard",
        "Luxury Suites": "suites",
        "Theater Boxes": "boxes",
        "Courtside / Floor / Club Seats": "club",
    }
    for line in text.splitlines():
        for key, sec in heads.items():
            if key in line:
                current = sec
                sections.setdefault(sec, [])
        m = re.search(r"([\d,]+)\s*$", line)
        if not m or current is None:
            continue
        n = int(m.group(1).replace(",", ""))
        if line.strip().startswith("Subtotal"):
            subtotals[current] = n
        elif line.strip().startswith("GRAND TOTAL"):
            grand = n
        else:
            row = re.split(r"\s{2,}", line.strip())
            sections[current].append((row, n))
            # Units x seats/unit must equal seats where the table gives them.
            nums = [int(x.replace(",", "")) for x in row if re.fullmatch(r"[\d,]+", x)]
            if len(nums) >= 3 and current in ("suites", "boxes"):
                assert nums[-3] * nums[-2] == nums[-1], row
    for sec, rows in sections.items():
        assert sum(n for _, n in rows) == subtotals[sec], (sec, rows, subtotals[sec])
    assert sum(subtotals.values()) == grand, (subtotals, grand)
    return subtotals, grand


# ---------------------------------------------------------------- layout
class Layout:
    def __init__(self):
        self.pages = [[], []]
        self.n = 0

    def _id(self, p):
        self.n += 1
        return f"{p}{self.n}"

    def rect(self, page, x, y, w, h, color):
        self.pages[page].append(dict(kind="rect", id=self._id("r"), x=x, y=y, w=w, h=h, color=color))

    def text(self, page, x, y, w, h, style, paras):
        if isinstance(paras, str):
            paras = [paras]
        self.pages[page].append(dict(kind="text", id=self._id("f"), story=self._id("s"),
                                     x=x, y=y, w=w, h=h, style=style, paras=paras))

    def graphic(self, page, x, y, w, h, file, fmt, size, crop, scale):
        """Frame (x, y, w, h) showing the source region starting at crop (cx, cy)."""
        cx, cy = crop
        self.pages[page].append(dict(kind="graphic", id=self._id("r"), gid=self._id("i"),
                                     lid=self._id("l"), x=x, y=y, w=w, h=h, file=file,
                                     fmt=fmt, size=size, s=scale,
                                     tx=x - cx * scale, ty=y - cy * scale))


def build_layout(subtotals, grand):
    L = Layout()
    M = 56                     # outer margin
    COL_W = 280                # left text column
    AREA_X, AREA_Y = 376, 48   # right content area
    AREA_W, AREA_H = W - M - AREA_X, H - 2 * AREA_Y

    def header(page, title_lines):
        L.rect(page, M, M, 48, 6, "Scheme Gold")
        L.text(page, M, 78, COL_W, 24, "Deck Kicker", "SCHEME A")
        L.text(page, M, 108, COL_W, 134, "Deck Title", title_lines)

    # Page 1: bowl diagram
    header(0, ["SEATING", "BOWL"])
    L.text(0, M, 262, COL_W, 92, "Deck Stat Big", f"{grand:,}")
    L.text(0, M, 358, COL_W, 24, "Deck Stat Label", "TOTAL SEATS")
    L.rect(0, M, 398, COL_W, 1, "Deck Rule")
    rows = [
        (subtotals["standard"], "Standard seating"),
        (subtotals["suites"], "Luxury suites"),
        (subtotals["boxes"], "Theater & loge boxes, lofts"),
        (subtotals["club"], "Courtside, floor & club seats"),
    ]
    for i, (n, label) in enumerate(rows):
        y = 414 + i * 46
        L.text(0, M, y, 96, 30, "Deck Row Value", f"{n:,}")
        L.text(0, M + 104, y + 2, COL_W - 104, 38, "Deck Row Label", label)
    L.text(0, M, 604, COL_W, 30, "Deck Footnote",
           "Seat counts do not yet include ADA positions; to be added as the layout is finalized.")

    bowl = Image.open(REPO / BOWL_FILE)
    assert bowl.info.get("dpi", (72, 72))[0] == 72  # 1 px = 1 pt in GraphicBounds
    gray = bowl.convert("L").point(lambda v: 255 if v < 243 else 0)
    bx0, by0, bx1, by1 = gray.getbbox()
    pad = 40
    cx, cy, cw, ch = bx0 - pad, by0 - pad, bx1 - bx0 + 2 * pad, by1 - by0 + 2 * pad
    s = min(AREA_W / cw, AREA_H / ch)
    fw, fh = cw * s, ch * s
    L.graphic(0, AREA_X + (AREA_W - fw) / 2, AREA_Y + (AREA_H - fh) / 2, fw, fh,
              BOWL_FILE, "jpeg", bowl.size, (cx, cy), s)

    # Page 2: seat count table
    header(1, ["SEAT", "COUNT"])
    L.text(1, M, 262, COL_W, 24, "Deck Kicker", "SEATING TIER (ST)")
    for i, (k, name) in enumerate([("D", "Diamond"), ("G", "Gold"), ("S", "Silver"), ("B", "Bronze")]):
        y = 294 + i * 34
        L.text(1, M, y, 32, 30, "Deck Row Value", k)
        L.text(1, M + 40, y + 6, COL_W - 40, 22, "Deck Row Label", name)
    L.text(1, M, 604, COL_W, 30, "Deck Footnote",
           "Seat counts do not yet include ADA positions; to be added as the layout is finalized.")

    # Table region of the PDF page (points, top-left origin), footnotes cropped
    # off because they are live text on the left now.
    tx0, ty0, tx1, ty1 = 101, 72, 619, 537
    s = min(AREA_W / (tx1 - tx0), AREA_H / (ty1 - ty0))
    fw, fh = (tx1 - tx0) * s, (ty1 - ty0) * s
    L.graphic(1, AREA_X + (AREA_W - fw) / 2, AREA_Y + (AREA_H - fh) / 2, fw, fh,
              TABLE_FILE, "pdf", (833.68, 644.21), (tx0, ty0), s)
    return L


# ---------------------------------------------------------------- IDML
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
NS = 'xmlns:idPkg="http://ns.adobe.com/AdobeInDesign/idml/1.0/packaging" DOMVersion="8.0"'
ITEM_T = f"1 0 0 1 0 {-H / 2:g}"


def f(v):
    return f"{v:.4f}".rstrip("0").rstrip(".")


def geometry(x, y, w, h):
    pts = [(x, y), (x, y + h), (x + w, y + h), (x + w, y)]
    pp = "".join(f'<PathPointType Anchor="{f(a)} {f(b)}" LeftDirection="{f(a)} {f(b)}" '
                 f'RightDirection="{f(a)} {f(b)}"/>' for a, b in pts)
    return ('<Properties><PathGeometry><GeometryPathType PathOpen="false"><PathPointArray>'
            f"{pp}</PathPointArray></GeometryPathType></PathGeometry></Properties>")


def link_uri(root, name):
    return "file:" + quote(f"{root.rstrip('/')}/{name}", safe="/:")


def item_xml(it, link_root):
    g = geometry(it["x"], it["y"], it["w"], it["h"])
    common = f'ItemLayer="ub3" ItemTransform="{ITEM_T}"'
    if it["kind"] == "rect":
        return (f'<Rectangle Self="{it["id"]}" ContentType="Unassigned" StrokeWeight="0" '
                f'StrokeColor="Swatch/None" FillColor="Color/{it["color"]}" {common}>{g}</Rectangle>')
    if it["kind"] == "text":
        return (f'<TextFrame Self="{it["id"]}" ParentStory="{it["story"]}" PreviousTextFrame="n" '
                f'NextTextFrame="n" ContentType="TextType" StrokeWeight="0" StrokeColor="Swatch/None" '
                f'FillColor="Swatch/None" {common}>{g}<TextFramePreference TextColumnCount="1" '
                f'VerticalJustification="TopAlign" FirstBaselineOffset="CapHeight"/></TextFrame>')
    gw, gh = it["size"]
    t = f'{f(it["s"])} 0 0 {f(it["s"])} {f(it["tx"])} {f(it["ty"])}'
    uri = quoteattr(link_uri(link_root, it["file"]))
    bounds = f'<GraphicBounds Left="0" Top="0" Right="{f(gw)}" Bottom="{f(gh)}"/>'
    link_common = ('StoredState="Normal" LinkClassID="35906" LinkClientID="257" '
                   'LinkResourceModified="false" LinkObjectModified="false" ShowInUI="true" '
                   'CanEmbed="true" CanUnembed="true" CanPackage="true" '
                   'ImportPolicy="NoAutoImport" ExportPolicy="NoAutoExport"')
    if it["fmt"] == "jpeg":
        inner = (f'<Image Self="{it["gid"]}" Space="$ID/RGB" ActualPpi="72 72" '
                 f'ImageRenderingIntent="UseColorSettings" LocalDisplaySetting="Default" '
                 f'ImageTypeName="$ID/JPEG" ItemTransform="{t}"><Properties>'
                 f'<Profile type="string">$ID/Embedded</Profile>{bounds}</Properties>'
                 f'<Link Self="{it["lid"]}" LinkResourceURI={uri} LinkResourceFormat="$ID/JPEG" '
                 f'{link_common}/></Image>')
    else:
        inner = (f'<PDF Self="{it["gid"]}" LocalDisplaySetting="Default" ItemTransform="{t}">'
                 f'<Properties>{bounds}</Properties>'
                 f'<PDFAttribute PageNumber="1" PDFCrop="CropMedia" TransparentBackground="true"/>'
                 f'<Link Self="{it["lid"]}" LinkResourceURI={uri} '
                 f'LinkResourceFormat="$ID/Adobe Portable Document Format (PDF)" {link_common}/></PDF>')
    return (f'<Rectangle Self="{it["id"]}" ContentType="GraphicType" StrokeWeight="0" '
            f'StrokeColor="Swatch/None" FillColor="Swatch/None" {common}>{g}{inner}</Rectangle>')


def story_xml(it):
    ranges = []
    for i, p in enumerate(it["paras"]):
        br = "<Br/>" if i < len(it["paras"]) - 1 else ""
        ranges.append(f'<ParagraphStyleRange AppliedParagraphStyle="ParagraphStyle/{it["style"]}">'
                      '<CharacterStyleRange AppliedCharacterStyle="CharacterStyle/$ID/[No character style]">'
                      f"<Content>{escape(p)}</Content>{br}</CharacterStyleRange></ParagraphStyleRange>")
    return (HEAD + f'<idPkg:Story {NS}><Story Self="{it["story"]}" AppliedTOCStyle="n" '
            f'TrackChanges="false" StoryTitle="$ID/" AppliedNamedGrid="n">{"".join(ranges)}'
            "</Story></idPkg:Story>")


def build_idml(L, link_root):
    spreads = [("ub", "uc"), ("ud", "ue")]
    stories = [it for page in L.pages for it in page if it["kind"] == "text"]
    parts = {}

    swatches = "".join(
        f'<Color Self="Color/{n}" Model="Process" Space="RGB" ColorValue="{r} {g} {b}" Name="{n}"/>'
        for n, (r, g, b) in COLORS.items())
    parts["Resources/Graphic.xml"] = (
        HEAD + f"<idPkg:Graphic {NS}>"
        '<Color Self="Color/Black" Model="Process" Space="CMYK" ColorValue="0 0 0 100" Name="Black"/>'
        '<Color Self="Color/Paper" Model="Process" Space="CMYK" ColorValue="0 0 0 0" Name="Paper"/>'
        f'<Swatch Self="Swatch/None" Name="None"/>{swatches}</idPkg:Graphic>')

    pstyles = ""
    for n, (fs, size, lead, color, track) in PSTYLES.items():
        lead_attr = f' Leading="{lead}"' if lead else ""
        pstyles += (f'<ParagraphStyle Self="ParagraphStyle/{n}" Name="{n}" Imported="false" '
                    f'PointSize="{size}"{lead_attr} Tracking="{track}" FontStyle="{fs}" '
                    f'FillColor="Color/{color}" Justification="LeftAlign"><Properties>'
                    '<BasedOn type="object">ParagraphStyle/$ID/NormalParagraphStyle</BasedOn>'
                    f'<AppliedFont type="string">{FONT}</AppliedFont></Properties></ParagraphStyle>')
    parts["Resources/Styles.xml"] = (
        HEAD + f"<idPkg:Styles {NS}>"
        '<RootCharacterStyleGroup Self="u79"><CharacterStyle Self="CharacterStyle/$ID/[No character style]" '
        'Imported="false" Name="$ID/[No character style]"/></RootCharacterStyleGroup>'
        '<RootParagraphStyleGroup Self="u78">'
        '<ParagraphStyle Self="ParagraphStyle/$ID/[No paragraph style]" Name="$ID/[No paragraph style]" Imported="false"/>'
        '<ParagraphStyle Self="ParagraphStyle/$ID/NormalParagraphStyle" Name="$ID/NormalParagraphStyle" Imported="false">'
        '<Properties><BasedOn type="string">$ID/[No paragraph style]</BasedOn></Properties></ParagraphStyle>'
        f"{pstyles}</RootParagraphStyleGroup></idPkg:Styles>")

    parts["Resources/Preferences.xml"] = (
        HEAD + f"<idPkg:Preferences {NS}>"
        f'<DocumentPreference PageHeight="{H}" PageWidth="{W}" PagesPerDocument="{len(spreads)}" '
        'FacingPages="false" DocumentBleedTopOffset="0" DocumentBleedBottomOffset="0" '
        'DocumentBleedInsideOrLeftOffset="0" DocumentBleedOutsideOrRightOffset="0"/></idPkg:Preferences>')

    for (sid, pid), (num, items) in zip(spreads, enumerate(L.pages, 1)):
        body = "".join(item_xml(it, link_root) for it in items)
        parts[f"Spreads/Spread_{sid}.xml"] = (
            HEAD + f'<idPkg:Spread {NS}><Spread Self="{sid}" PageCount="1" BindingLocation="0" '
            'AllowPageShuffle="true" ShowMasterItems="true" FlattenerOverride="Default" '
            'ItemTransform="1 0 0 1 0 0">'
            f'<Page Self="{pid}" Name="{num}" AppliedMaster="n" GeometricBounds="0 0 {H} {W}" '
            f'ItemTransform="{ITEM_T}" MasterPageTransform="1 0 0 1 0 0" OverrideList=""/>'
            f"{body}</Spread></idPkg:Spread>")

    for it in stories:
        parts[f"Stories/Story_{it['story']}.xml"] = story_xml(it)

    parts["META-INF/container.xml"] = (
        HEAD + '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="designmap.xml" media-type="text/xml"/></rootfiles></container>')

    story_ids = " ".join(it["story"] for it in stories)
    parts["designmap.xml"] = (
        HEAD + '<?aid style="50" type="document" readerVersion="6.0" featureSet="257" product="8.0(370)" ?>\n'
        f'<Document {NS} Self="d" StoryList="{story_ids}" ActiveLayer="ub3">'
        '<idPkg:Graphic src="Resources/Graphic.xml"/><idPkg:Styles src="Resources/Styles.xml"/>'
        '<idPkg:Preferences src="Resources/Preferences.xml"/>'
        '<Layer Self="ub3" Name="Deck" Visible="true" Locked="false" IgnoreWrap="false" ShowGuides="true" '
        'LockGuides="false" UI="true" Expendable="true" Printable="true"/>'
        + "".join(f'<idPkg:Spread src="Spreads/Spread_{sid}.xml"/>' for sid, _ in spreads)
        + "".join(f'<idPkg:Story src="Stories/Story_{it["story"]}.xml"/>' for it in stories)
        + "</Document>")

    for name, xml in parts.items():  # every part must parse
        minidom.parseString(xml.encode("utf-8"))

    IDML_PATH.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(IDML_PATH, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.adobe.indesign-idml-package",
                   compress_type=zipfile.ZIP_STORED)
        for name, xml in parts.items():
            z.writestr(name, xml.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(IDML_PATH) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.testzip() is None
    return parts


# ---------------------------------------------------------------- preview
def build_preview(L, out_dir, outlines):
    """HTML preview from the same geometry (1 pt = 1 px). Inter stands in for Zuume Edge."""
    out_dir.mkdir(parents=True, exist_ok=True)
    table_png = out_dir / "_table.png"
    if not table_png.exists():
        subprocess.run(["pdftoppm", "-png", "-r", "288", "-singlefile",
                        str(REPO / TABLE_FILE), str(table_png.with_suffix(""))], check=True)
    css_color = {n: f"rgb({r},{g},{b})" for n, (r, g, b) in COLORS.items()}
    pages = []
    for items in L.pages:
        els = []
        for it in items:
            box = f'left:{it["x"]}px;top:{it["y"]}px;width:{it["w"]}px;height:{it["h"]}px;'
            if it["kind"] == "rect":
                els.append(f'<div style="{box}background:{css_color[it["color"]]}"></div>')
            elif it["kind"] == "text":
                fs, size, lead, color, track = PSTYLES[it["style"]]
                lead = lead or size * 1.2
                style = (f"{box}font-weight:{700 if fs == 'Bold' else 400};font-size:{size}px;"
                         f"line-height:{lead}px;color:{css_color[color]};letter-spacing:{track / 1000}em;"
                         f"margin-top:{-(lead - size * 0.73) / 2 - size * 0.1:.1f}px")
                cls = "t o" if outlines else "t"
                els.append(f'<div class="{cls}" style="{style}">'
                           + "<br>".join(escape(p) for p in it["paras"]) + "</div>")
            else:
                src = (REPO / it["file"]).as_uri() if it["fmt"] == "jpeg" else table_png.as_uri()
                gw = it["size"][0] * it["s"]
                cls = "g o" if outlines else "g"
                els.append(f'<div class="{cls}" style="{box}"><img src="{src}" style="position:absolute;'
                           f'left:{it["tx"] - it["x"]}px;top:{it["ty"] - it["y"]}px;width:{gw}px"></div>')
        pages.append('<div class="page">' + "".join(els) + "</div>")
    html = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>"
            "body{margin:0;background:#888;font-family:'Inter Display',Inter,sans-serif}"
            f".page{{position:relative;width:{W}px;height:{H}px;background:#fff;overflow:hidden;margin:0 0 24px}}"
            ".page>div{position:absolute}.g{overflow:hidden}.o{outline:1px dotted #e0007a}"
            "</style></head><body>" + "".join(pages) + "</body></html>")
    path = out_dir / ("preview-frames.html" if outlines else "preview.html")
    path.write_text(html)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--link-root", default=DEFAULT_LINK_ROOT)
    ap.add_argument("--preview-dir", default=str(OUT_DIR / "preview"))
    args = ap.parse_args()

    subtotals, grand = read_seat_counts(REPO / TABLE_FILE)
    print("seat counts check out:", subtotals, "grand", grand)
    L = build_layout(subtotals, grand)
    build_idml(L, args.link_root)
    print("wrote", IDML_PATH)
    for outlines in (False, True):
        print("preview", build_preview(L, Path(args.preview_dir), outlines))
    for i, items in enumerate(L.pages, 1):
        for it in items:
            if it["kind"] == "graphic":
                print(f'page {i}: {it["file"]} frame {it["w"]:.0f}x{it["h"]:.0f} pt, '
                      f'scale {it["s"] * 100:.1f}%, link {link_uri(args.link_root, it["file"])}')
                if it["fmt"] == "jpeg":
                    print(f'  effective resolution {72 / it["s"]:.0f} ppi')


if __name__ == "__main__":
    main()

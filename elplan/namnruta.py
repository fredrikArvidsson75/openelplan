"""Namnrutan för den stora ritningslayouten (ram = "ruta")."""
import pymupdf as fitz

import firma

SV, GRA = (0, 0, 0), (0.4, 0.4, 0.4)


def rita(E, sida, pl, x, y, b, blad, pap_namn, s, hojd):
    """E är programmet (elplan), för dess uppgifter om projektet. Rutan är b bred och hojd hög."""
    m = pl.get("meta") or {}

    def passa(t, bredd, pt, font):
        while pt > 5 and E.tbredd(t.replace("–", "-"), font, pt) > bredd:
            pt -= 0.5
        return pt

    def text(px, py, t, pt, font="helv", farg=SV, bredd=None):
        if t:
            sida.insert_text(fitz.Point(px, py), t, fontsize=passa(t, bredd or b - 16, pt, font), fontname=font, color=farg)

    def linje(y1, x1=x, x2=x + b, w=0.5):
        sida.draw_line(fitz.Point(x1, y1), fitz.Point(x2, y1), color=SV, width=w)

    def falt(px, py, bredd, etikett, varde, pt=10.0):
        text(px + 8, py + 9, etikett, 5.5, farg=GRA)
        text(px + 8, py + 23, str(varde or ""), pt, bredd=bredd - 14)

    sida.draw_rect(fitz.Rect(x, y, x + b, y + hojd), color=SV, width=1.2)
    yy = y
    # ritningens namn överst: det man letar efter
    rader = list(E.CFG.get("ram_rader") or [str(E.CFG.get("projekt_rad") or E.CFG["namn"])])
    dl = pl.get("_del")
    if dl and not dl.get("oversikt"):
        rader[-1] += ", " + E.del_titel(dl)
    if blad == E.FORKLARINGAR:
        rader.append("Förklaringar")
    elif blad:
        rader.append(E.BLAD[blad]["namn"].capitalize())
    if dl and dl.get("oversikt"):
        rader.append(E.del_titel(dl))
    text(x + 8, yy + 9, "RITNING", 5.5, farg=GRA)
    for i, t in enumerate(rader[:4]):
        text(x + 8, yy + 27 + 17 * i, t, 13.0, "hebo")
    yy += 92
    linje(yy)
    text(x + 8, yy + 9, "PROJEKT", 5.5, farg=GRA)
    text(x + 8, yy + 32, E.CFG["namn"], 18.0)
    yy += 46
    linje(yy)
    falt(x, yy, b / 2, "STATUS", (m.get("status") or "Preliminär").upper(), 12)
    handling = E.handling_benamning(m).upper()
    falt(x + b / 2, yy, b / 2, "HANDLING", handling, 12)
    if handling and not E.handling_gallande(m):      # inte godkänd ännu: benämningen stryks
        w = E.tbredd(handling, "helv", passa(handling, b / 2 - 14, 12, "helv"))
        linje(yy + 19, x + b / 2 + 6, x + b / 2 + 10 + w, 0.9)
    yy += 34
    linje(yy)
    for etik1, v1, etik2, v2 in (("UPPDRAG", E.CFG.get("projektnr", ""), "DATUM", E.ritningsdatum(pl)),
                                 ("RITAD AV", E.signum(m.get("ritad_av", "")), "HANDLÄGGARE", m.get("handlaggare", "")),
                                 ("ANSVARIG", (m.get("ansvarig") or "").upper(), "BESTÄLLARE", E.CFG.get("kund", ""))):
        falt(x, yy, b / 2, etik1, v1)
        falt(x + b / 2, yy, b / 2, etik2, v2)
        yy += 30
        linje(yy, w=0.3)
    # skala, ritningsnummer, revision
    nr = (pl.get("_del") or {}).get("nr") or E.ritningsnr_for(pl, blad)
    falt(x, yy, b * 0.34, "SKALA", f"{pap_namn} 1:{int(s)}" if s else pap_namn, 11)
    falt(x + b * 0.34, yy, b * 0.52, "NUMMER", nr, 16)
    falt(x + b * 0.86, yy, b * 0.14, "REV", m.get("revision", ""), 12)
    yy += 36
    linje(yy)
    # ändringar
    for k, t in ((0.0, "REV"), (0.1, "ÄNDRINGEN AVSER"), (0.72, "DATUM"), (0.88, "SIGN")):
        text(x + b * k + 8, yy + 9, t, 5.5, farg=GRA)
    for i in range(1, 4):
        linje(yy + 13 * i, w=0.3)
    yy += 52
    linje(yy)
    # byrån nederst, i det som är kvar
    ruta = fitz.Rect(x + 10, yy + 8, x + b - 10, y + hojd - 8)
    if firma.LOGO.exists():
        k = fitz.Pixmap(str(firma.LOGO))
        h = min(ruta.height * 0.55, ruta.width * k.height / k.width)
        sida.insert_image(fitz.Rect(ruta.x0, ruta.y0, ruta.x0 + h * k.width / k.height, ruta.y0 + h), filename=str(firma.LOGO))
        ruta.y0 += h + 6
    text(ruta.x0, ruta.y0 + 14, firma.BYRA, 13.0, "hebo")
    kontakt = [firma.NAMN, "  ".join(v for v in (firma.TEL, firma.MEJL, firma.WEBB) if v)]
    for i, t in enumerate(kontakt):
        text(ruta.x0, ruta.y0 + 28 + 11 * i, t, 8.0)

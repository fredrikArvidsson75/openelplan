"""Ritar den påhittade exempelplanen (8 x 6 m, skala 1:50). Kör: python gor_plan.py"""
from pathlib import Path
import fitz

K = 72 / 25.4 / 50          # PDF-punkter per verklig mm
d = fitz.open()
s = d.new_page(width=842, height=595)


def p(x, y):
    return fitz.Point(120 + x * K, 440 - y * K)


def vagg(x0, y0, x1, y1):
    # fyllning och kantlinjer var för sig, som i en CAD-ritning: då känns ytan igen som vägg
    s.draw_rect(fitz.Rect(p(x0, y1), p(x1, y0)), color=None, fill=(0.75, 0.75, 0.75))
    for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        s.draw_line(p(*a), p(*b), color=(0, 0, 0), width=0.7)


vagg(0, 0, 8000, 200); vagg(0, 5800, 8000, 6000); vagg(0, 200, 200, 5800); vagg(7800, 200, 8000, 5800)
vagg(4800, 200, 4900, 2400); vagg(4800, 3300, 4900, 5800)


def linje(x0, y0, x1, y1):
    s.draw_line(p(x0, y0), p(x1, y1), color=(0, 0, 0), width=0.4)


# fönster
for y in (0, 5800):
    for x in (1500, 6000):
        for dy in (50, 100, 150):
            linje(x, y + dy, x + 1200, y + dy)
# dörr med slagbåge
linje(4800, 2400, 4000, 2400)
s.draw_curve(p(4000, 2400), p(4050, 3150), p(4800, 3300), color=(0, 0, 0), width=0.3)
# köksbänk, säng och bord
for x in range(200, 3200, 600):
    s.draw_rect(fitz.Rect(p(x, 5800), p(x + 600, 5200)), color=(0, 0, 0), width=0.4)
for x0, y0, x1, y1 in ((5600, 700, 7400, 2700), (5750, 2150, 6450, 2550), (6550, 2150, 7250, 2550), (1400, 1200, 3000, 2100)):
    s.draw_rect(fitz.Rect(p(x0, y1), p(x1, y0)), color=(0, 0, 0), width=0.4)
for x in (1500, 2300):
    for y in (650, 2200):
        s.draw_rect(fitz.Rect(p(x, y + 450), p(x + 450, y)), color=(0, 0, 0), width=0.4)
# plattor vid köket och stolar, så att planen har lika många linjer som en enkel CAD-ritning
for x in range(400, 3200, 200):
    linje(x, 4000, x, 5200)
for y in range(4000, 5200, 400):
    linje(200, y, 3200, y)
# måttlinjer
for x0, x1 in ((0, 4800), (4800, 8000)):
    linje(x0, -250, x1, -250); linje(x0, -350, x0, -150); linje(x1, -350, x1, -150)
for text, x, y in (("KÖK OCH VARDAGSRUM", 1400, 3000), ("SOVRUM", 5900, 3000)):
    s.insert_text(p(x, y), text, fontsize=10, fontname="helv")
s.insert_text(p(0, -700), "Exempelplan, påhittad. Skala 1:50", fontsize=9, fontname="helv")
d.set_metadata({"title": "Exempelplan", "author": "", "producer": "", "creator": ""})
d.save(Path(__file__).with_name("exempelplan.pdf"))

"""Kabelstegen vet vilka kablar som går på den, och de följer med när den flyttas i sidled."""
import stegar

STEG = {"id": "S1", "typ": "kabelstege", "bredd": 600, "pts": [[10000, 1000], [10000, 9000]]}
fel = []
kabel = [[5000, 8000], [9750, 8000], [9750, 500]]
if stegar.pa_stegen(kabel, STEG) != 7000 or stegar.pa_stegen([[9000, 5000], [11000, 5000]], STEG) != 0:
    fel.append("vad som går på stegen")
ny = stegar.flyttad_dragning(kabel, STEG, -300, 0)
if ny != [[5000, 8000], [9450, 8000], [9450, 500], [9750, 500]]:
    fel.append(f"flyttad dragning: {ny}")
if stegar.flyttad_dragning(kabel, STEG, 0, 0) != kabel or stegar.flyttad_dragning([[1, 1], [1, 9000]], STEG, -300, 0) != [[1, 1], [1, 9000]]:
    fel.append("noll eller en kabel utanför ändrades")
# höjden: stegen 2 700, planets kabelhöjd 2 700, apparater på 1 000, sänkning till 2 500
S = [({"bredd": 600, "h": 2700, "pts": STEG["pts"]}, [])]
L = [(S[0][0], [(-1e6, 1e6, 2500.0)])]
SM = [(S[0][0], [(4000, 5000, 2500.0)])]
skillnad = lambda pts, ha, hb, ny: stegar.lodratt(pts, ha, hb, ny, 2700) - stegar.lodratt(pts, ha, hb, S, 2700)
av_och_pa = [[5000, 8000], [10000, 8000], [10000, 2000], [5000, 2000]]
schakt = [[10000, 700], [10000, 6000], [5000, 6000]]
for namn, fick, vill in (("av och på, ändar under", skillnad(av_och_pa, 1000, 1000, L), 400),
                         ("av och på, ändar över", skillnad(av_och_pa, 3000, 3000, L), 400),
                         ("ändar vid stegen", skillnad([[10000, 8000], [10000, 2000]], 1000, 1000, L), -400),
                         ("schakt nerifrån", skillnad(schakt, -stegar.SCHAKT, 1000, L), 0),
                         ("schakt nerifrån, ner direkt från stegen", skillnad(schakt[:2], -stegar.SCHAKT, 1000, L), -400),
                         ("schakt nerifrån, av till apparat i tak", skillnad(schakt, -stegar.SCHAKT, 3000, L), 0),
                         ("kort bit från schaktet till stegen", skillnad([[10015, 700], [10000, 700], [10000, 6000], [5000, 6000]], -stegar.SCHAKT, 1000, L), 0),
                         ("sänkt sträcka, passerar", skillnad(av_och_pa, 1000, 1000, SM), 400),
                         ("utanför stegen", skillnad([[1, 1], [1, 9000]], 1000, 1000, L), 0),
                         ("korsar", skillnad([[5000, 5000], [15000, 5000]], 1000, 1000, L), 0)):
    if fick != vill:
        fel.append(f"{namn}: {fick}, väntat {vill}")
# dragningsregeln (strak.KOST_STEGE): en lös ledning 600 mm från en stege går via stegen
import strak
stege = [{"typ": "kabelstege", "pts": [[0, 3000], [12000, 3000]], "bredd": 600}]
vag = strak.Router(stege, [], [], [0, 0, 12000, 8000], 50).dra((500, 3600), (11500, 3600))
if not any(abs(y - 3000) <= 300 for _, y in vag):
    fel.append(f"ledningen följer inte stegen: {vag}")
S = {"pts": [[0, 0], [10000, 0]]}
if stegar.delar(S) != (10.0, 4, 3, 6) or stegar.delar({"pts": [[0, 0], [6000, 0]]}) != (6.0, 2, 1, 4):
    fel.append(f"stegens delar: {stegar.delar(S)}")
print("\n".join(fel) if fel else "Alla kontroller ok.")
raise SystemExit(bool(fel))

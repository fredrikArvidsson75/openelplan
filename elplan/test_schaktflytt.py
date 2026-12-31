"""Schaktflytten flyttar allt som hör till schaktet, inget annat, och antagandelistan ser när ett värde ändrats."""
import antaganden
import schaktflytt

PL = {"objekt": [
    {"id": "VK", "typ": "vaning_ned", "x": 1000, "y": 700, "koppling": "schakt"},
    {"id": "VK2", "typ": "vaning_ned", "x": 1200, "y": 700, "koppling": "imd"},
    {"id": "C", "typ": "central", "x": 1000, "y": 650, "dold": True},
    {"id": "U", "typ": "uttag1", "x": 1050, "y": 700},
    {"id": "K", "typ": "kraftkabel", "koppling": "schakt", "pts": [[1000, 700], [1000, 4000], [500, 4000]], "fast": True},
    {"id": "L", "typ": "kraftkabel", "pts": [[9000, 700], [9000, 4000]]},
    {"id": "LS", "typ": "kabelstege", "pts": [[985, 615], [985, 715]]},
    {"id": "VS", "typ": "kabelstege", "pts": [[985, 9000], [985, 750]]},
], "meta": {"dragning": {"B1": [{"via": [[985, 700], [9000, 9000]]}]}}}

fel = []
ny, se = schaktflytt.flytta(PL, {"schakt"}, 300, 1000)
o = {x["id"]: x for x in ny["objekt"]}
if (o["VK"]["x"], o["VK"]["y"]) != (1300, 1700) or (o["C"]["x"], o["C"]["y"]) != (1300, 1650):
    fel.append("pilen eller ställföreträdaren följde inte med")
if o["VK2"] != PL["objekt"][1] or o["U"] != PL["objekt"][3] or o["L"] != PL["objekt"][5]:
    fel.append("något som inte hör till schaktet flyttades")
if o["K"]["pts"] != [[1300, 1700], [1300, 4000], [500, 4000]]:
    fel.append(f"ledningens ände: {o['K']['pts']}")
if ny["meta"]["dragning"]["B1"][0]["via"] != [[1285, 1700], [9000, 9000]]:
    fel.append(f"brytpunkten: {ny['meta']['dragning']['B1'][0]['via']}")
if o["LS"]["pts"] != [[1285, 1615], [1285, 1715]] or o["VS"] != PL["objekt"][7] or not any("VS slutar vid schaktet" in x for x in se):
    fel.append(f"kabelstegarna: {o['LS']['pts']} {o['VS']['pts']}")
if not any("imd" in x for x in se) or not any("för hand" in x for x in se):
    fel.append(f"frågorna saknas: {se}")
if schaktflytt.flytta(PL, {"finns inte"}, 300, 0)[0] != PL or PL["objekt"][0]["x"] != 1000:
    fel.append("okänt schakt ändrade något, eller förlagan ändrades")
rad = lambda n, v: antaganden.lista([(n, v, "")], {"takhöjd": {"status": "bekräftat", "varde": 2700, "kalla": "A"}})[0][2]
if (rad("takhöjd", 2700), rad("takhöjd", 3000), rad("golvhöjd", 1), rad("golvhöjd", None)) != ("bekräftat", "ändrat sedan det sattes", "källa ej angiven", "saknas"):
    fel.append("antagandenas status")
print("\n".join(fel) if fel else "Alla kontroller ok.")
raise SystemExit(bool(fel))

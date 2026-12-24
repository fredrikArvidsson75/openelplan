"""Ledningarna dras i ett rutnät där en ruta är 1 mm på papperet. Väggar tas ur bakgrundens långa axelräta linjer
(samma regel som vaggSeg i index.html). 
Inga beroenden utöver standardbiblioteket. Router bygger bara geometri, ingen längd räknas här."""
import heapq
import math

VAGGLANGD = 800.0           # mm: kortare linjer räknas inte som vägg
BAND_CELLER = 3             # rutor från väggkanten som räknas som "längs väggen"
KOST_VAGG = 6.0             # att gå i en ruta som ligger på en väggkant
KOST_BAND = 0.6             # längs väggen
KOST_STEGE = 0.35           # vid en kabelstege
KOST_HINDER = 40.0          # genom en symbol
KOST_SVANG = 3.0            # per riktningsändring
KOST_ANVAND = 2.5           # ruta som en annan ledning redan ligger i (lösa ledningar)
KOST_GRANN = 60.0
KOST_ANNAT_RUM = 0.3
RABATT_MATARE = 0.75        # ruta som en annan matare redan ligger i (matare)
HINDER_HALV_PAPPER = 2.0    # symbolens halva sida, mm på papperet
FONSTER_CELLER = 40         # sökfönster runt start och mål
LEAD_CELLER = 4             # rak sträcka längs väggen före och efter ett uttag, rutor (= mm på papperet)
_DIR = ((1, 0), (0, 1), (-1, 0), (0, -1))


def vaggar(figurer):
    """([(y, x0, x1)], [(x, y0, y1)]): långa axelräta linjer ur bakgrundens figurer ({'p': punkter, 'c': sluten})."""
    H, V = [], []
    for f in figurer:
        p = f.get("p") or []
        n = len(p)
        if n < 2:
            continue
        m = n if f.get("c") and n > 2 else n - 1
        for i in range(m):
            a, b = p[i], p[(i + 1) % n]
            dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
            if dy < 0.5 and dx >= VAGGLANGD:
                H.append((a[1], min(a[0], b[0]), max(a[0], b[0])))
            elif dx < 0.5 and dy >= VAGGLANGD:
                V.append((a[0], min(a[1], b[1]), max(a[1], b[1])))
    return H, V


def _enkel(pts):
    """Punktlistan utan upprepade punkter och utan mittpunkter på en rät linje."""
    ut = []
    for p in pts:
        p = [p[0], p[1]]
        if ut and abs(ut[-1][0] - p[0]) < 1e-6 and abs(ut[-1][1] - p[1]) < 1e-6:
            continue
        while len(ut) >= 2:
            a, b = ut[-2], ut[-1]
            kors = (b[0] - a[0]) * (p[1] - b[1]) - (b[1] - a[1]) * (p[0] - b[0])
            fram = (b[0] - a[0]) * (p[0] - b[0]) + (b[1] - a[1]) * (p[1] - b[1])
            if abs(kors) < 1e-3 and fram > 0:
                ut.pop()
            else:
                break
        ut.append(p)
    return ut


STEGE_ANSLUT_MM = 1500.0    # centralens anslutning får ligga högst så här långt från en stegs mittlinje för att matarna ska följa stegen
KOST_AVGREN = 2.0           # en meter ledning bort från stegen (grenen in mot apparaten) räknas som så här många meter stege när avgreningen väljs
STEGE_TOL = 1.0             # mm: punkter närmare än så här är samma punkt
INLEDNING_UT = 3.0          # rutor ut från centralens anslutning innan en matare viker av runt skåpet mot stegen (= mm på papperet)


class Stegenat:
    """Varje stege är en punktlista med
    axelräta sträckor och en bredd. Två stegar hänger ihop där en stege slutar mot en annan, inom halva bredden från dess mittlinje
    (UB201-03 slutar mot sidan av stegen i x 19 100, inte mot mittlinjen); en tvärstege delar då den andra vid mittlinjen. Stegar
    som korsar varandra utan att sluta mot varandra hänger inte ihop. Sneda sträckor ingår inte. Bara geometri: ingen längd räknas här."""

    def __init__(self, stegar):
        """stegar: [(punktlista [[x, y], ...], bredd mm)]."""
        self.seg = []               # [(p, q, halva bredden)] axelräta, p != q
        self.pa = []                # per sträcka: de punkter längs den som är med i nätet (ändar och förgreningar)
        self.stubbar = []           # [(ände, punkt på mittlinjen)]: ett stegs ände till den stege den slutar mot
        andar = []
        for pts, bredd in stegar:
            halv = float(bredd or 600) / 2.0
            idx = []
            for a, b in zip(pts, pts[1:]):
                if (abs(a[0] - b[0]) < STEGE_TOL) != (abs(a[1] - b[1]) < STEGE_TOL):
                    self.seg.append(((float(a[0]), float(a[1])), (float(b[0]), float(b[1])), halv))
                    self.pa.append([self.seg[-1][0], self.seg[-1][1]])
                    idx.append(len(self.seg) - 1)
            if idx:
                andar.append((self.seg[idx[0]][0], idx[0]))
                andar.append((self.seg[idx[-1]][1], idx[-1]))
        for e, k in andar:
            for j, (p, q, halv) in enumerate(self.seg):
                if j == k or self._vagrat(j) == self._vagrat(k):
                    continue
                pj = self._proj(j, e, klamma=False)
                if pj is not None and math.hypot(pj[0] - e[0], pj[1] - e[1]) <= halv + STEGE_TOL:
                    self.pa[j].append(pj)
                    if math.hypot(pj[0] - e[0], pj[1] - e[1]) > STEGE_TOL:
                        self.stubbar.append((e, pj))

    def __bool__(self):
        return bool(self.seg)

    def komponenter(self):
        """Antal sammanhängande delar stegarna bildar (1 = alla stegar hänger ihop)."""
        gr, _ = self._graf()
        sedd, antal = set(), 0
        for k in gr:
            if k in sedd:
                continue
            antal += 1
            kö = [k]
            while kö:
                x = kö.pop()
                if x not in sedd:
                    sedd.add(x)
                    kö.extend(gr.get(x, {}))
        return antal

    def _vagrat(self, j):
        """Sant för en vågrät sträcka (y konstant)."""
        return abs(self.seg[j][0][1] - self.seg[j][1][1]) < STEGE_TOL

    def _proj(self, j, pt, klamma=True):
        """Punktens vinkelräta projektion på sträcka j; None om den faller utanför sträckan och klamma är falsk."""
        p, q, _ = self.seg[j]
        if self._vagrat(j):
            lo, hi = min(p[0], q[0]), max(p[0], q[0])
            if not klamma and not lo - STEGE_TOL <= pt[0] <= hi + STEGE_TOL:
                return None
            return (min(max(pt[0], lo), hi), p[1])
        lo, hi = min(p[1], q[1]), max(p[1], q[1])
        if not klamma and not lo - STEGE_TOL <= pt[1] <= hi + STEGE_TOL:
            return None
        return (p[0], min(max(pt[1], lo), hi))

    @staticmethod
    def _nyckel(pt):
        return (round(pt[0], 1), round(pt[1], 1))

    def _graf(self, extra=()):
        """(grannar, koordinat): grannar {nyckel: {nyckel: längd}}, koordinat {nyckel: (x, y)}. extra = [(sträcka, punkt)] läggs in som noder."""
        pa = [list(x) for x in self.pa]
        for j, pt in extra:
            pa[j].append(pt)
        gr, kor = {}, {}

        def kant(a, b):
            ka, kb = self._nyckel(a), self._nyckel(b)
            kor.setdefault(ka, a)
            kor.setdefault(kb, b)
            if ka != kb:
                l = math.hypot(a[0] - b[0], a[1] - b[1])
                gr.setdefault(ka, {})[kb] = l
                gr.setdefault(kb, {})[ka] = l

        for j, pts in enumerate(pa):
            ax = 0 if self._vagrat(j) else 1
            for u, v in zip(sorted(pts, key=lambda t: t[ax]), sorted(pts, key=lambda t: t[ax])[1:]):
                kant(u, v)
        for a, b in self.stubbar:
            kant(a, b)
        return gr, kor

    def narmast(self, a):
        """(avstånd, sträcka, punkt på mittlinjen) för den stege vars mittlinje a har närmast, högst STEGE_ANSLUT_MM bort och med
        punkten vinkelrätt framför a; None om ingen. Vid lika avstånd gäller den först lagda stegen."""
        bast = None
        for j in range(len(self.seg)):
            pj = self._proj(j, a, klamma=False)
            if pj is None:
                continue
            d = math.hypot(pj[0] - a[0], pj[1] - a[1])
            if d <= STEGE_ANSLUT_MM and (bast is None or d < bast[0] - 1e-6):
                bast = (d, j, pj)
        return bast

    def vag(self, a, b):
        """(punktlista, avgreningspunkt) eller None. Ledningen går från a vinkelrätt in på närmaste stege, längs stegarnas mittlinjer till
        den avgreningspunkt som ger kortast stege plus KOST_AVGREN gånger sträckan därifrån till b, och slutar där. a måste ligga högst
        STEGE_ANSLUT_MM från en stegs mittlinje. Alla ledningar som utgår från samma a delar sträckning exakt, så att de kan slås ihop."""
        ingang = self.narmast(a)
        if ingang is None:
            return None
        _, je, pe = ingang
        kand = []                                   # (sträcka, avgreningspunkt) för varje sträcka
        for j in range(len(self.seg)):
            kand.append((j, self._proj(j, b)))
        gr, kor = self._graf([(je, pe)] + kand)
        start = self._nyckel(pe)
        dist, fore = {start: 0.0}, {}
        heap = [(0.0, start)]
        while heap:
            d, k = heapq.heappop(heap)
            if d > dist.get(k, 1e18) + 1e-9:
                continue
            for k2, l in gr.get(k, {}).items():
                if d + l < dist.get(k2, 1e18) - 1e-9:
                    dist[k2], fore[k2] = d + l, k
                    heapq.heappush(heap, (d + l, k2))
        bast = None
        for j, pt in kand:
            kn = self._nyckel(pt)
            if kn not in dist:
                continue
            gren = abs(b[0] - pt[0]) + abs(b[1] - pt[1])
            c = dist[kn] + KOST_AVGREN * gren
            if bast is None or c < bast[0] - 1e-6:
                bast = (c, kn, pt)
        if bast is None:
            return None
        rev, k = [], bast[1]
        while True:
            rev.append(kor[k])
            if k == start:
                break
            k = fore[k]
        vag = [list(a)] + [list(p) for p in reversed(rev)]
        return _enkel(vag), list(bast[2])

    def riktning_ut(self, pt, b):
        """Enhetsriktning från stegens mittlinje vid pt mot b (den stege pt ligger på), eller None om b ligger på mittlinjen."""
        for j, (p, q, _) in enumerate(self.seg):
            pj = self._proj(j, pt, klamma=False)
            if pj is None or math.hypot(pj[0] - pt[0], pj[1] - pt[1]) > STEGE_TOL:
                continue
            if self._vagrat(j):
                d = b[1] - p[1]
                if abs(d) > STEGE_TOL:
                    return (0, 1 if d > 0 else -1)
            else:
                d = b[0] - p[0]
                if abs(d) > STEGE_TOL:
                    return (1 if d > 0 else -1, 0)
        return None


def passa(C, a, b):
    """Hörnpunkter i rutmitt -> vinkelrät punktlista som börjar exakt i a och slutar exakt i b."""
    if len(C) < 2:
        return _enkel([a, [b[0], a[1]], b])
    P = [list(p) for p in C]
    horisontell0 = abs(P[0][1] - P[1][1]) < 1e-6
    if len(P) == 2:
        if horisontell0:
            xm = (a[0] + b[0]) / 2.0
            return _enkel([a, [xm, a[1]], [xm, b[1]], b])
        ym = (a[1] + b[1]) / 2.0
        return _enkel([a, [a[0], ym], [b[0], ym], b])
    if horisontell0:
        P[1][1] = a[1]
    else:
        P[1][0] = a[0]
    if abs(P[-2][1] - P[-1][1]) < 1e-6:
        P[-2][1] = b[1]
    else:
        P[-2][0] = b[0]
    P[0], P[-1] = [a[0], a[1]], [b[0], b[1]]
    return _enkel(P)


class Router:
    def __init__(self, objekt, H, V, visa, s, alla=None, rum=None, fotavtryck=None, matare_pa_stegar=True, grann=None):
        """objekt: bladets objekt (hinder); H, V: väggar (se vaggar); visa: [x0, y0, x1, y1] i mm; s: ritningsskala;
        alla: alla objekt, ur vilka kabelstegar och armaturrännor hämtas (de hör till ett annat blad);
        rum: meta.rum = [{namn, kontur: [x0, y0, x1, y1]}], för regeln att kabeln hålls i apparatens rum.
        fotavtryck: {typ: (halv längs symbolens x, halv längs dess y)} i mm på papperet för symboler större än den vanliga
        hindersrutan (centralen); vrids med objektets rot.
        matare_pa_stegar: falskt ger matarna den gamla dragningen utan hänsyn till kabelstegarna (dra_matare ger då None).
        grann: [[x0, y0, x1, y1], ...] i mm, väggarna mot grannlokalen (meta.grannvagg). Rutorna i dem kostar KOST_GRANN, så att en ledning
        går i rummet och inte inne i grannens vägg; in till ett uttag med rygg mot väggen går den ändå, det kostar bara några rutor."""
        self.c = float(s)
        self.fotavtryck = fotavtryck or {}                                   # mm per ruta = 1 mm på papperet
        marg = 10 * self.c
        self.x0, self.y0 = visa[0] - marg, visa[1] - marg
        self.W = int((visa[2] - visa[0] + 2 * marg) / self.c) + 2
        self.Hh = int((visa[3] - visa[1] + 2 * marg) / self.c) + 2
        n = self.W * self.Hh
        self.mult = [1.0] * n
        self.mult_b = None          # som mult, men armaturrännor drar till sig (belysningsgrupper)
        self.vagg = bytearray(n)
        self.anv = {}               # ruta -> antal lösa ledningar
        self.matare = {}            # ruta -> antal matare
        self.hinder = {}            # ruta -> [id(objekt)]
        self.rum = [(str(r.get("namn", "")), min(r["kontur"][0], r["kontur"][2]), min(r["kontur"][1], r["kontur"][3]),
                     max(r["kontur"][0], r["kontur"][2]), max(r["kontur"][1], r["kontur"][3]))
                    for r in (rum or []) if r.get("namn") and len(r.get("kontur") or []) == 4]
        self._masker = {}           # rumsnamn -> bytearray (1 = rutan ligger i rummet)
        self._vaggar(H, V)
        self._hinder(objekt)
        self._stegar(alla if alla is not None else objekt)
        self._grann(grann)
        self.nat = Stegenat([(o["pts"], o.get("bredd")) for o in (alla if alla is not None else objekt)
                             if matare_pa_stegar and o.get("typ") == "kabelstege" and not o.get("lodrat") and len(o.get("pts") or []) >= 2])
        self._inledningar = {}      # (a, ta, fri) -> punktlista från a till stegen; samma för alla matare från a, så att de sammanfaller exakt

    def ruta(self, x, y):
        return int(round((x - self.x0) / self.c)), int(round((y - self.y0) / self.c))

    def _i(self, i, j):
        return j * self.W + i

    def rum_av(self, x, y):
        """Namnet på rummet punkten (mm) ligger i, samma regel som elplan.rum_for: flera rektanglar med samma namn bildar ett rum,
        kanten räknas som innanför, ligger punkten i flera gäller den minsta. Utanför alla: tom sträng."""
        bast = None
        for namn, x0, y0, x1, y1 in self.rum:
            if x0 <= x <= x1 and y0 <= y <= y1:
                yta = (x1 - x0) * (y1 - y0)
                if bast is None or yta < bast[0]:
                    bast = (yta, namn)
        return bast[1] if bast else ""

    def _rumsmask(self, namn):
        """Rutorna som ligger i rektanglarna med rummet namn. Räknas en gång per rum."""
        if namn not in self._masker:
            m = bytearray(self.W * self.Hh)
            for n, x0, y0, x1, y1 in self.rum:
                if n != namn:
                    continue
                i0, j0 = self.ruta(x0, y0)
                i1, j1 = self.ruta(x1, y1)
                for j in range(max(0, j0), min(self.Hh - 1, j1) + 1):
                    for i in range(max(0, i0), min(self.W - 1, i1) + 1):
                        m[j * self.W + i] = 1
            self._masker[namn] = m
        return self._masker[namn]

    def _ok(self, i, j):
        return 0 <= i < self.W and 0 <= j < self.Hh

    def _vaggar(self, H, V):
        band = []
        for y, xa, xb in H:
            j = self.ruta(0, y)[1]
            for i in range(self.ruta(xa, 0)[0], self.ruta(xb, 0)[0] + 1):
                if self._ok(i, j):
                    self.vagg[self._i(i, j)] = 1
                    band.append((i, j, 0, 1))
        for x, ya, yb in V:
            i = self.ruta(x, 0)[0]
            for j in range(self.ruta(0, ya)[1], self.ruta(0, yb)[1] + 1):
                if self._ok(i, j):
                    self.vagg[self._i(i, j)] = 1
                    band.append((i, j, 1, 0))
        for i, j, di, dj in band:
            for d in range(1, BAND_CELLER + 1):
                for sgn in (1, -1):
                    ii, jj = i + sgn * d * di, j + sgn * d * dj
                    if self._ok(ii, jj):
                        k = self._i(ii, jj)
                        if self.mult[k] > KOST_BAND:
                            self.mult[k] = KOST_BAND
        for k in range(len(self.vagg)):
            if self.vagg[k]:
                self.mult[k] = KOST_VAGG

    def _grann(self, zoner):
        """Rutorna i grannväggarna (mm-rektanglar) får KOST_GRANN, även där en vägg eller en kabelstege annars gör dem billiga."""
        for z in (zoner or []):
            try:
                xa, ya, xb, yb = (float(v) for v in z)
            except (TypeError, ValueError):
                continue
            i0, j0 = self.ruta(min(xa, xb), min(ya, yb))
            i1, j1 = self.ruta(max(xa, xb), max(ya, yb))
            for j in range(max(0, j0), min(self.Hh - 1, j1) + 1):
                for i in range(max(0, i0), min(self.W - 1, i1) + 1):
                    k = self._i(i, j)
                    self.mult[k] = KOST_GRANN
                    if self.mult_b is not None:
                        self.mult_b[k] = KOST_GRANN

    def _hinder(self, objekt):
        h0 = int(round(HINDER_HALV_PAPPER))
        for o in objekt:
            if o.get("pts") or o.get("typ") in ("text", "kabelstege", "markror", "armranna", "vaning_upp", "vaning_ned") or o.get("bef"):      # våningspilen är ett ritsymbol, inget att gå runt
                continue
            if o.get("yta"):      # golvyta (värmeslingan): ligger i golvet och är inget hinder för ledningar
                continue
            ci, cj = self.ruta(o["x"], o["y"])
            hi = hj = h0
            fa = self.fotavtryck.get(o.get("typ"))
            if fa:
                hx, hy = int(round(fa[0])), int(round(fa[1]))
                hi, hj = (hy, hx) if round(float(o.get("rot") or 0) / 90.0) % 2 else (hx, hy)
            for i in range(ci - hi, ci + hi + 1):
                for j in range(cj - hj, cj + hj + 1):
                    if self._ok(i, j):
                        self.hinder.setdefault(self._i(i, j), []).append(id(o))

    def _stegar(self, objekt):
        self.mult_b = list(self.mult)
        for o in objekt:
            typ = o.get("typ")
            if typ not in ("kabelstege", "armranna") or len(o.get("pts") or []) < 2 or o.get("lodrat"):
                continue
            tabeller = (self.mult, self.mult_b) if typ == "kabelstege" else (self.mult_b,)
            for a, b in zip(o["pts"], o["pts"][1:]):
                steg = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / self.c))
                for t in range(steg + 1):
                    i, j = self.ruta(a[0] + (b[0] - a[0]) * t / steg, a[1] + (b[1] - a[1]) * t / steg)
                    for di in range(-2, 3):
                        for dj in range(-2, 3):
                            if self._ok(i + di, j + dj):
                                k = self._i(i + di, j + dj)
                                if not self.vagg[k]:
                                    for tab in tabeller:
                                        tab[k] = min(tab[k], KOST_STEGE)

    def dra(self, a, b, ta=None, tb=None, undan=(), matare=False, belysning=False, rum=""):
        """Vinkelrät ledning från a till b. ta: enhetsriktning (dx, dy) ledningen ska lämna a längs (förra uttagets ankomstriktning,
        så att den går förbi i stället för att vända), eller None. tb: en riktning längs väggen vid b, eller None; ledningen ska
        komma in i b längs den axeln, åt det håll som är billigast. Både första och sista sträckan är då raka, LEAD_CELLER långa.
        undan: id() för de apparater ledningen går mellan (deras symboler är inga hinder).
        rum: namnet på rummet apparaten vid b ligger i; ledningen hålls helst där (KOST_ANNAT_RUM per ruta utanför). Tom sträng
        eller okänt rum: ingen sådan kostnad."""
        mask = self._rumsmask(rum) if rum and any(r[0] == rum for r in self.rum) else None
        si, sj = self.ruta(*a)
        gi, gj = self.ruta(*b)
        if (si, sj) == (gi, gj):
            return _enkel([list(a), [b[0], a[1]], list(b)])
        for lang in (LEAD_CELLER, 1):
            led = self._sok(a, b, (si, sj), (gi, gj), ta, tb, set(undan), matare, lang, belysning, mask)
            if led is not None:
                return led
        return _enkel([list(a), [b[0], a[1]], list(b)])

    def _inledning(self, a, ta, fri):
        """Matarens första bit: från centralens anslutning a till närmaste stegs mittlinje, eller None när ingen stege ligger inom
        STEGE_ANSLUT_MM. Ligger stegen framför anslutningen (ta) går ledningen rakt dit. Ligger den bakom eller vid sidan, så att ledningen
        annars skulle gå genom skåpet, går den INLEDNING_UT ut längs ta, sedan fri åt sidan (skåpets halva bredd plus marginal, åt
        rummets mitt, annars åt +t) och tillbaka till stegen. Räknas en gång per anslutning och delas av alla matare."""
        nyckel = (round(a[0], 1), round(a[1], 1), ta, round(fri, 1))
        if nyckel in self._inledningar:
            return self._inledningar[nyckel]
        n = self._enhet(ta)
        h = self.nat.narmast(a)
        if h is None:
            ut = None
        elif h[0] < STEGE_TOL:
            ut = [list(a)]                  # anslutningen ligger redan på stegens mittlinje
        elif n is None:
            ut = [list(a), list(h[2])]
        else:
            pj = h[2]
            langs = (pj[0] - a[0]) * n[0] + (pj[1] - a[1]) * n[1]       # stegens avstånd framför anslutningen (negativt: bakom)
            vinkelratt = abs(pj[0] - a[0]) * abs(n[1]) + abs(pj[1] - a[1]) * abs(n[0]) < STEGE_TOL     # sant: pj ligger rakt framför eller bakom a
            if vinkelratt and langs > STEGE_TOL:
                ut = [list(a), list(pj)]
            else:
                ut_ = INLEDNING_UT * self.c
                p1 = [a[0] + n[0] * ut_, a[1] + n[1] * ut_]
                tan = (-n[1], n[0])
                sida = 1
                namn = self.rum_av(a[0], a[1])
                for rn, x0, y0, x1, y1 in self.rum:
                    if rn == namn and namn:
                        sida = 1 if ((x0 + x1) / 2.0 - a[0]) * tan[0] + ((y0 + y1) / 2.0 - a[1]) * tan[1] >= 0 else -1
                        break
                if vinkelratt:                      # stegen bakom skåpet: runt det och tillbaka
                    p2 = [p1[0] + tan[0] * sida * fri, p1[1] + tan[1] * sida * fri]
                    e = (pj[0] - p2[0]) * n[0] + (pj[1] - p2[1]) * n[1]
                    ut = [list(a), p1, p2, [p2[0] + n[0] * e, p2[1] + n[1] * e]]
                else:                               # stegen längs ta: ut en bit, sedan vinkelrätt in på stegen
                    q = (pj[0] - p1[0]) * tan[0] + (pj[1] - p1[1]) * tan[1]
                    ut = [list(a), p1, [p1[0] + tan[0] * q, p1[1] + tan[1] * q]]
            ut = _enkel(ut)
        self._inledningar[nyckel] = ut
        return ut

    def dra_matare(self, a, b, ta=None, tb=None, undan=(), belysning=False, rum="", fri=0.0):
        """Alla matare från samma a delar inledning och stege, så att de ligger i exakt samma linje. None när det inte finns någon stege
        inom räckhåll eller stegarna inte hänger ihop med b; anroparen dras då som förut."""
        if not self.nat:
            return None
        ing = self._inledning(a, ta, fri)
        if not ing:
            return None
        r = self.nat.vag(ing[-1], b)
        if r is None:
            return None
        vag, ut = r
        gren = self.dra(ut, b, self.nat.riktning_ut(ut, b), tb, undan, matare=True, belysning=belysning, rum=rum)
        return _enkel([list(p) for p in ing] + [list(p) for p in vag] + [list(p) for p in gren])

    @staticmethod
    def _enhet(t):
        if t is None:
            return None
        dx, dy = (t[0] > 0) - (t[0] < 0), (t[1] > 0) - (t[1] < 0)
        return (dx, dy) if bool(dx) != bool(dy) else None

    def _sok(self, a, b, S, G, ta, tb, undan, matare, L, belysning=False, mask=None):
        si, sj = S
        gi, gj = G
        i0, i1 = max(0, min(si, gi) - FONSTER_CELLER), min(self.W - 1, max(si, gi) + FONSTER_CELLER)
        j0, j1 = max(0, min(sj, gj) - FONSTER_CELLER), min(self.Hh - 1, max(sj, gj) + FONSTER_CELLER)
        mult, W = (self.mult_b if belysning else self.mult), self.W
        goal_i = gj * W + gi
        ta_d = self._enhet(ta)

        def inne(i, j):
            return i0 <= i <= i1 and j0 <= j <= j1

        # Zonen närmast b: de L sista rutorna före b ligger på raka linjen längs väggen och får bara gås längs den (åt b)
        zon = {}
        if tb is not None:
            ax = 0 if tb[0] else 1
            for d, (dx, dy) in enumerate(_DIR):
                if (0 if dx else 1) != ax:
                    continue
                rutor = [(gi - dx * m, gj - dy * m, m) for m in range(L, 0, -1)]
                if all(inne(ci, cj) for ci, cj, m in rutor):
                    for ci, cj, m in rutor:
                        zon[cj * W + ci] = (d, m)

        def kostnad(k):
            c = mult[k]
            if matare:
                if k in self.matare:
                    c *= RABATT_MATARE
            elif k in self.anv:
                c += KOST_ANVAND * self.anv[k]
            hh = self.hinder.get(k)
            if hh and any(x not in undan for x in hh):
                c += KOST_HINDER
            if mask is not None and not mask[k]:
                c += KOST_ANNAT_RUM
            return c

        heap, dist, fore, ledrutor = [], {}, {}, {}
        for d, (dx, dy) in enumerate(_DIR):
            if ta_d is not None and (dx, dy) != ta_d:
                continue
            n = L if ta_d is not None else 1
            rutor, g = [], 0.0
            for m in range(1, n + 1):
                ni, nj = si + dx * m, sj + dy * m
                if not inne(ni, nj):
                    rutor = None
                    break
                k = nj * W + ni
                g += kostnad(k)
                rutor.append(k)
            if not rutor:
                continue
            st = (rutor[-1], d)
            if g < dist.get(st, 1e18):
                dist[st], fore[st], ledrutor[st] = g, None, rutor[:-1]
                ni, nj = rutor[-1] % W, rutor[-1] // W
                heapq.heappush(heap, (g + 0.25 * (abs(ni - gi) + abs(nj - gj)), g, rutor[-1], d))
        slut = None
        while heap:
            f, g, k, d = heapq.heappop(heap)
            if g > dist.get((k, d), 1e18) + 1e-9:
                continue
            if k == goal_i:
                slut = (k, d)
                break
            i, j = k % W, k // W
            zk = zon.get(k)
            for d2, (dx, dy) in enumerate(_DIR):
                if (d2 + 2) % 4 == d:
                    continue
                if zk is not None and d2 != zk[0]:
                    continue
                ni, nj = i + dx, j + dy
                if not inne(ni, nj):
                    continue
                k2 = nj * W + ni
                if tb is not None:
                    if k2 == goal_i:
                        if zk is None:
                            continue
                    else:
                        z2 = zon.get(k2)
                        if z2 is not None and z2[1] != L and d2 != z2[0]:
                            continue
                g2 = g + kostnad(k2) + (KOST_SVANG if d2 != d else 0.0)
                st = (k2, d2)
                if g2 < dist.get(st, 1e18):
                    dist[st] = g2
                    fore[st] = (k, d)
                    heapq.heappush(heap, (g2 + 0.25 * (abs(ni - gi) + abs(nj - gj)), g2, k2, d2))
        if slut is None:
            return None
        celler, st = [], slut
        while True:
            celler.append((st[0] % W, st[0] // W))
            if fore[st] is None:
                break
            st = fore[st]
        for k in reversed(ledrutor[st]):
            celler.append((k % W, k // W))
        celler.append((si, sj))
        celler.reverse()
        hornen = [celler[0]]
        for t in range(1, len(celler) - 1):
            a1, b1, c1 = celler[t - 1], celler[t], celler[t + 1]
            if (b1[0] - a1[0], b1[1] - a1[1]) != (c1[0] - b1[0], c1[1] - b1[1]):
                hornen.append(b1)
        hornen.append(celler[-1])
        C = [[self.x0 + i * self.c, self.y0 + j * self.c] for i, j in hornen]
        led = passa(C, list(a), list(b))
        tabell = self.matare if matare else self.anv
        for i, j in celler:
            k = j * W + i
            tabell[k] = tabell.get(k, 0) + 1
        return led

"""Styr en installerad Chrome eller Edge (DevTools-protokollet) för webbläsartesterna. Kräver paketet websocket-client."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


def hitta_webblasare():
    kand = [os.environ.get("ELPLAN_WEBBLASARE")]
    if os.name == "nt":
        for rot in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
            if rot:
                kand += [Path(rot) / "Google/Chrome/Application/chrome.exe", Path(rot) / "Microsoft/Edge/Application/msedge.exe"]
    elif sys.platform == "darwin":
        kand += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    kand += [shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge")]
    return next((str(k) for k in kand if k and Path(k).is_file()), None)


class Flik:
    """En flik i en egen, tom webbläsarprofil. fel = sidans undantag och console.error."""

    def __init__(self, exe, profil, url, extra=()):
        import websocket
        self.fel, self._nr = [], 0
        flaggor = ["--headless=new", f"--user-data-dir={profil}", "--remote-debugging-port=0", "--no-first-run",
                   "--no-default-browser-check", "--window-size=1500,900", "--disable-gpu"]
        flaggor += list(extra)
        if os.environ.get("CI"):
            flaggor.append("--no-sandbox")
        self.proc = subprocess.Popen([exe, *flaggor, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        portfil = Path(profil) / "DevToolsActivePort"
        slut = time.time() + 60
        while True:
            try:      # på Windows går filen inte att läsa medan webbläsaren skriver den
                port = int(portfil.read_text().split()[0])
                break
            except (OSError, IndexError, ValueError):
                assert self.proc.poll() is None and time.time() < slut, "webbläsaren startade inte"
                time.sleep(0.2)
        while True:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=20) as r:
                sidor = [s for s in json.load(r) if s.get("type") == "page"]
            if sidor:
                break
            assert time.time() < slut, "ingen flik"
            time.sleep(0.2)
        self.ws = websocket.create_connection(sidor[0]["webSocketDebuggerUrl"], timeout=90, suppress_origin=True)
        for d in ("Runtime", "Page", "DOM"):
            self.skicka(f"{d}.enable")
        self.skicka("Page.navigate", url=url)

    def stang(self):
        try:
            self.ws.close()
        finally:
            if os.name == "nt":      # terminate() tar bara huvudprocessen: underprocesserna blev kvar och fyllde minnet
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True)
            else:
                self.proc.terminate()
            self.proc.wait(timeout=30)

    def _handelse(self, m):
        p = m.get("params") or {}
        if m.get("method") == "Runtime.exceptionThrown":
            d = p.get("exceptionDetails") or {}
            self.fel.append((d.get("exception") or {}).get("description") or d.get("text", "?"))
        elif m.get("method") == "Runtime.consoleAPICalled" and p.get("type") == "error":
            self.fel.append(" ".join(str(a.get("value") or a.get("description")) for a in p.get("args", [])))
        elif m.get("method") == "Page.javascriptDialogOpening":      # bekräftelserutor: ja
            self._nr += 1
            self.ws.send(json.dumps({"id": self._nr, "method": "Page.handleJavaScriptDialog", "params": {"accept": True}}))

    def skicka(self, metod, **params):
        self._nr += 1
        nr = self._nr
        self.ws.send(json.dumps({"id": nr, "method": metod, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == nr:
                assert "error" not in m, f"{metod}: {m['error']}"
                return m.get("result") or {}
            self._handelse(m)

    def js(self, uttryck):
        r = self.skicka("Runtime.evaluate", expression=uttryck, awaitPromise=True, returnByValue=True)
        assert "exceptionDetails" not in r, f"{uttryck[:80]}: {r['exceptionDetails'].get('exception', {}).get('description')}"
        return r["result"].get("value")

    def vanta(self, uttryck, tid=60, vad=""):
        slut = time.time() + tid
        while True:
            r = self.skicka("Runtime.evaluate", expression=uttryck, awaitPromise=True, returnByValue=True)
            if "exceptionDetails" not in r and r["result"].get("value"):
                return r["result"]["value"]
            assert time.time() < slut, f"väntade förgäves på {vad or uttryck[:80]}; sidans fel: {self.fel[:3]}"
            time.sleep(0.15)

    def klick(self, x, y):
        for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.skicka("Input.dispatchMouseEvent", type=typ, x=x, y=y, button="left", clickCount=1)

    def dra(self, x0, y0, x1, y1):
        self.skicka("Input.dispatchMouseEvent", type="mouseMoved", x=x0, y=y0)
        self.skicka("Input.dispatchMouseEvent", type="mousePressed", x=x0, y=y0, button="left", clickCount=1)
        for i in (1, 2, 3, 4):
            self.skicka("Input.dispatchMouseEvent", type="mouseMoved", x=x0 + (x1 - x0) * i / 4, y=y0 + (y1 - y0) * i / 4, button="left", buttons=1)
        self.skicka("Input.dispatchMouseEvent", type="mouseReleased", x=x1, y=y1, button="left", clickCount=1)

    def tangent(self, key, kod, ctrl=False):
        vk = {"Delete": 46, "Escape": 27, "Enter": 13}[key] if len(key) > 1 else ord(key.upper())
        for typ in ("keyDown", "keyUp"):
            self.skicka("Input.dispatchKeyEvent", type=typ, key=key, code=kod, windowsVirtualKeyCode=vk, modifiers=2 if ctrl else 0)

    def valj_fil(self, selektor, fil):
        rot = self.skicka("DOM.getDocument")["root"]["nodeId"]
        nod = self.skicka("DOM.querySelector", nodeId=rot, selector=selektor)["nodeId"]
        self.skicka("DOM.setFileInputFiles", nodeId=nod, files=[str(fil)])

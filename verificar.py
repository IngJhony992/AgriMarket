"""Prueba de integración con una base temporal. Ejecutar: python verificar.py"""
import http.cookiejar
import re
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path
import app


def client():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


class SolicitudesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        app.DB = Path(temporary.name) / "test.sqlite"
        app.init()
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = "http://127.0.0.1:" + str(server.server_port)
        self.buyer, self.farmer = client(), client()

    def visit(self, browser, path, **fields):
        data = urllib.parse.urlencode(fields).encode() if fields else None
        with browser.open(self.base+path,data) as response:
            return response.read().decode()

    def test_lifecycle(self):
        form = self.visit(self.buyer,"/acceso", email="comprador@demo.test",
                          password="Campo2026!", id=1)
        tokens = dict(re.findall(r'name="(csrf|nonce)" value="([^"]+)"',form))
        params = dict(tokens,id=1,mode="Recogida acordada",message="El sábado")
        invalid = self.visit(self.buyer,"/solicitar",amount=81,**params)
        self.assertIn("entre 1 y 80",invalid)
        for _ in range(2):
            self.assertIn("Solicitud enviada",self.visit(self.buyer,"/solicitar",amount=10,**params))
        page = self.visit(self.farmer,"/acceso",email="productor@demo.test",password="Campo2026!")
        self.assertEqual(page.count("<article>"),1)
        csrf = re.search(r'name="csrf" value="([^"]+)"',page)[1]
        self.visit(self.farmer,"/responder",id=1,state="Atendida",csrf=csrf)
        self.assertIn('class="badge">Enviada',self.visit(self.buyer,"/solicitudes"))
        self.visit(self.farmer,"/responder",id=1,state="Rechazada",csrf=csrf)
        app.init()
        self.assertIn('class="badge">Rechazada',self.visit(self.buyer,"/solicitudes"))


if __name__ == "__main__":
    unittest.main()

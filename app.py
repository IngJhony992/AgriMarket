"""AgriMarket: servidor local de demostración. Ejecutar con Python 3.9+."""
import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from html import escape
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv("AGRIMARKET_DB", ROOT / "agrimarket.sqlite"))
CSS = (ROOT / "estilos.css").read_text(encoding="utf8")
CATEGORIES = ("Tubérculos", "Hortalizas", "Frutas")
TOWNS = ("Tunja", "Cómbita", "Arcabuco")
GUIDES = {"Enviada": "Espera la respuesta del productor.", "Aceptada": "Coordina la recogida o entrega con el productor.", "Rechazada": "Puedes consultar otra oferta en el catálogo.", "Atendida": "La gestión terminó. Puedes consultar el historial."}


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 300000).hex()


def account(db, name, email, password, role):
    salt = secrets.token_hex(16)
    db.execute("INSERT INTO users(name,email,salt,pw,role) VALUES(?,?,?,?,?)",
               (name, email, salt, digest(password, salt), role))


def init():
    with closing(sqlite3.connect(DB)) as db, db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT,email TEXT UNIQUE,salt TEXT,pw TEXT,role TEXT);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid INTEGER);
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,name TEXT,category TEXT,town TEXT,price INTEGER,qty INTEGER,owner INTEGER,description TEXT,updated TEXT);
        CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY,product INTEGER,buyer INTEGER,amount INTEGER,mode TEXT,message TEXT,status TEXT,nonce TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY,request INTEGER,state TEXT,actor INTEGER,stamp TEXT);
        """)
        if not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            account(db, "Carlos Reyes", "productor@demo.test", "Campo2026!", "Productor")
            account(db, "Nidia Martínez", "comprador@demo.test", "Campo2026!", "Comprador")
            db.executemany("INSERT INTO products VALUES(NULL,?,?,?,?,?,1,?,?)", [
                ("Papa criolla","Tubérculos","Tunja",3200,80,"Papa de pulpa amarilla, seleccionada para consumo doméstico o restaurante.",now()),
                ("Zanahoria","Hortalizas","Cómbita",2400,45,"Zanahoria fresca por kilogramo. Se acuerda la recogida con el productor.",now()),
                ("Mora de Castilla","Frutas","Arcabuco",6800,20,"Fruta fresca por kilogramo, disponible para coordinar la entrega.",now())])


def e(value):
    return escape(str(value), quote=True)


def link(path, label, cls="button secondary"):
    return f'<a class="{cls}" href="{e(path)}">{e(label)}</a>'


def options(values, current=""):
    return "".join(f'<option{" selected" if x == current else ""}>{e(x)}</option>' for x in values)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_page(False)

    def do_POST(self):
        self.handle_page(True)

    def handle_page(self, post):
        path = urlsplit(self.path)
        data = path.query
        if post:
            size = int(self.headers.get("Content-Length", "0"))
            if size > 12000:
                self.send_error(413)
                return
            data = self.rfile.read(size).decode()
        self.form = {k:v[0].strip() for k,v in parse_qs(data).items()}
        self.cookie_out = None
        with closing(sqlite3.connect(DB,timeout=10)) as self.db:
            self.db.row_factory = sqlite3.Row
            jar = SimpleCookie(self.headers.get("Cookie",""))
            self.token = jar["agri"].value if "agri" in jar else ""
            self.user = self.one("SELECT users.* FROM sessions JOIN users ON users.id=sessions.uid WHERE token=?",self.token)
            try:
                if post:
                    origin = self.headers.get("Origin")
                    if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                        raise ValueError("Origen de formulario inválido.")
                    if self.user and not hmac.compare_digest(self.get("csrf"),self.csrf()):
                        raise ValueError("Actualiza la página para continuar.")
                target = {("/",False):self.catalog,("/producto",False):self.detail,("/acceso",False):self.login,
                          ("/registro",False):self.login,("/acceso",True):self.authenticate,("/registro",True):self.authenticate,
                          ("/salir",True):self.logout,("/solicitar",False):self.order,("/solicitar",True):self.submit,
                          ("/solicitudes",False):self.inbox,("/responder",True):self.respond,
                          ("/confirmacion",False):self.confirm}.get((path.path,post))
                if not target:
                    self.send_error(404)
                    return
                self.path_only = path.path
                result = target()
                self.db.commit()
                if isinstance(result,tuple):
                    self.send_response(303)
                    self.send_header("Location",result[0])
                    if self.cookie_out:
                        self.send_header("Set-Cookie",self.cookie_out)
                    self.end_headers()
                else:
                    self.page(result)
            except ValueError as err:
                self.db.rollback()
                self.page('<h1>Revisa la información</h1><p role="alert">'+e(err)+'</p>'+link("/","Volver al catálogo"),400)

    def one(self, sql, *args):
        return self.db.execute(sql,args).fetchone()

    def get(self,key,default=""):
        return self.form.get(key,default)

    def csrf(self):
        return hmac.digest(self.token.encode(),b"form","sha256").hex()

    def hidden(self):
        return f'<input type="hidden" name="csrf" value="{self.csrf()}">'

    def page(self, body, status=200):
        auth = link("/acceso","Ingresar","navlink")
        if self.user:
            auth = f'<span>{e(self.user["name"])}</span><form method="post" action="/salir">{self.hidden()}<button class="text">Salir</button></form>'
        inbox = "Solicitudes recibidas" if self.user and self.user["role"]=="Productor" else "Mis solicitudes"
        html = f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AgriMarket · Mercado agrícola de Boyacá</title><style>{CSS}</style>
        <header><a class="brand" href="/">AgriMarket<span>.</span></a><nav>{link("/","Catálogo","navlink")}{link("/solicitudes",inbox,"navlink")}{auth}</nav></header>
        <main>{body}</main><footer>AgriMarket · Proyecto académico · Datos de demostración · Boyacá, Colombia</footer></html>""".encode()
        self.send_response(status)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def catalog(self):
        q,c,t = (self.get(k) for k in ("q","c","t"))
        rows = self.db.execute("""SELECT p.*,u.name AS producer FROM products p JOIN users u ON u.id=p.owner
            WHERE instr(lower(p.name),lower(?)) > 0 AND (?='' OR category=?) AND (?='' OR town=?) ORDER BY p.id""",(q,c,c,t,t)).fetchall()
        cards = ""
        for r in rows:
            cards += f'<article><small>{e(r["category"])}</small><h2>{e(r["name"])}</h2><p>{e(r["town"])} · {e(r["producer"])}</p><strong>{self.price(r)} COP / kg</strong><p>Disponible · {r["qty"]} kg</p>{link("/producto?id="+str(r["id"]),"Ver producto")}</article>'
        return f"""<h1>Lo que buscas, cerca de ti.</h1><p>Productos locales de Boyacá. Contacta al productor sin pagos en la plataforma.</p>
        <form class="filters"><label>Buscar producto<input type="search" name="q" value="{e(q)}" placeholder="Ej. papa criolla"></label>
        <label>Categoría<select name="c"><option value="">Todas</option>{options(CATEGORIES,c)}</select></label>
        <label>Municipio<select name="t"><option value="">Todos</option>{options(TOWNS,t)}</select></label>
        <div class="actions"><button>Buscar productos</button>{link("/","Limpiar filtros","navlink")}</div></form>
        <h2 class="section">Ofertas disponibles <span>({len(rows)})</span></h2><div class="grid">{cards or '<p>Sin resultados. Cambia el municipio o limpia los filtros.</p>'}</div>"""

    def price(self,r):
        return "$"+format(r["price"],",").replace(",",".")

    def product(self):
        row = self.one("SELECT p.*,u.name AS producer FROM products p JOIN users u ON u.id=p.owner WHERE p.id=?",self.get("id"))
        if not row:
            raise ValueError("El producto solicitado no existe.")
        return row

    def detail(self):
        r = self.product()
        return f'<small>{e(r["category"])} · {e(r["town"])}</small><h1>{e(r["name"])}</h1><p>{e(r["description"])}</p><strong>{self.price(r)} COP / kg</strong><p>Disponibilidad publicada: {r["qty"]} kg</p><p>Productor: {e(r["producer"])}<br>Actualizado: {e(r["updated"])}</p><aside>La solicitud expresa interés. El productor debe responder para coordinar.</aside><div class="actions">{link("/solicitar?id="+str(r["id"]),"Solicitar producto","button")}{link("/","Volver al catálogo")}</div>'

    def login(self,error=""):
        reg = self.path_only == "/registro"
        route = "/registro" if reg else "/acceso"
        nextid = self.get("id")
        tail = "?"+urlencode({"id":nextid})
        if self.user:
            return ("/solicitudes",)
        fields = '<label>Nombre<input name="name" required maxlength="60"></label>' if reg else ""
        note = '<p>Usa un alias y un correo de prueba. Los datos se guardan en este equipo para identificar tus solicitudes.</p>' if reg else '<aside><b>Cuentas de demostración</b><br>Comprador: comprador@demo.test<br>Productor: productor@demo.test<br>Contraseña de ambas: Campo2026!</aside>'
        title = "Crear cuenta de comprador" if reg else "Iniciar sesión"
        return f'<h1>{title}</h1>{note}<p role="alert">{e(error)}</p><form class="stack" action="{route}" method="post"><input type="hidden" name="id" value="{e(nextid)}">{fields}<label>Correo electrónico<input type="email" name="email" required maxlength="120"></label><label>Contraseña<input type="password" name="password" required minlength="8" maxlength="100"></label><button>{title}</button></form>'+link(("/acceso" if reg else "/registro")+tail,"Ya tengo cuenta" if reg else "Registrarme como comprador","navlink")

    def authenticate(self):
        if self.user:
            return ("/solicitudes",)
        email,pw = self.get("email").lower(),self.get("password")
        if self.path_only == "/registro":
            if not self.get("name") or len(self.get("name"))>60 or "@" not in email or len(email)>120 or not 8<=len(pw)<=100:
                return self.login("Revisa tu nombre, correo y contraseña (mínimo 8 caracteres).")
            try:
                account(self.db,self.get("name"),email,pw,"Comprador")
            except sqlite3.IntegrityError:
                return self.login("Ese correo ya tiene una cuenta. Inicia sesión.")
        u = self.one("SELECT * FROM users WHERE email=?",email)
        if not u or not hmac.compare_digest(digest(pw,u["salt"]),u["pw"]):
            return self.login("Verifica tu correo y contraseña.")
        token = secrets.token_hex(32)
        self.db.execute("INSERT INTO sessions VALUES(?,?)",(token,u["id"]))
        self.cookie_out = "agri="+token+"; HttpOnly; SameSite=Lax; Path=/"
        return ("/solicitar?"+urlencode({"id":self.get("id")}) if self.get("id") and u["role"]=="Comprador" else "/solicitudes",)

    def logout(self):
        self.db.execute("DELETE FROM sessions WHERE token=?",(self.token,))
        self.cookie_out = "agri=; Max-Age=0; Path=/; SameSite=Lax"
        return ("/",)

    def order(self,error=""):
        r = self.product()
        if not self.user:
            return ("/acceso?id="+str(r["id"]),)
        if self.user["role"]!="Comprador":
            raise ValueError("Ingresa con una cuenta de comprador.")
        return f'<small>{e(r["town"])} · {e(r["producer"])}</small><h1>Solicitar {e(r["name"].lower())}</h1><p>{self.price(r)} COP / kg · Disponibles {r["qty"]} kg</p><aside>Sin pago. El envío expresa interés y queda pendiente de respuesta.</aside><p role="alert">{e(error)}</p><form method="post" class="stack">{self.hidden()}<input type="hidden" name="id" value="{r["id"]}"><input type="hidden" name="nonce" value="{secrets.token_hex(16)}"><label>Cantidad en kg<input type="number" min="1" max="{r["qty"]}" step="1" required name="amount" value="{e(self.get("amount"))}"></label><label>Modalidad preferida<select name="mode">{options(("Recogida acordada","Entrega por acordar"),self.get("mode"))}</select></label><label>Mensaje opcional<textarea name="message" maxlength="400">{e(self.get("message"))}</textarea></label><button>Enviar solicitud sin pago</button></form>'

    def submit(self):
        r = self.product()
        if not self.user or self.user["role"]!="Comprador":
            raise ValueError("Se necesita una cuenta de comprador.")
        n = self.get("amount")
        if not n.isascii() or not n.isdigit() or len(n)>6 or not 1<=int(n)<=r["qty"]:
            return self.order("Indica una cantidad entera entre 1 y "+str(r["qty"])+" kg.")
        mode,msg,nonce = self.get("mode"),self.get("message"),self.get("nonce")
        if mode not in ("Recogida acordada","Entrega por acordar") or len(msg)>400 or len(nonce)!=32:
            raise ValueError("Revisa los datos de la solicitud.")
        cur = self.db.execute("INSERT OR IGNORE INTO requests VALUES(NULL,?,?,?,?,?,?,?)",(r["id"],self.user["id"],int(n),mode,msg,"Enviada",nonce))
        if cur.rowcount:
            self.event(cur.lastrowid,"Enviada")
        saved = self.one("SELECT id FROM requests WHERE nonce=? AND buyer=?",nonce,self.user["id"])
        if not saved:
            raise ValueError("Abre de nuevo el formulario.")
        return ("/confirmacion?id="+str(saved["id"]),)

    def event(self,rid,state):
        self.db.execute("INSERT INTO history VALUES(NULL,?,?,?,?)",(rid,state,self.user["id"],now()))

    def confirm(self):
        if not self.user or not self.one("SELECT id FROM requests WHERE id=? AND buyer=?",self.get("id"),self.user["id"]):
            raise ValueError("La confirmación no está disponible.")
        return f'<small>Seguimiento · AM-{int(self.get("id")):03}</small><h1>Solicitud enviada</h1><aside>El productor recibió tu solicitud. Todavía no hay una compra confirmada.</aside>'+link("/solicitudes","Ver mis solicitudes","button")

    def inbox(self):
        if not self.user:
            return ("/acceso",)
        producer = self.user["role"]=="Productor"
        field = "p.owner" if producer else "r.buyer"
        rows = self.db.execute(f"""SELECT r.*,p.name,p.town,b.name AS buyername,u.name AS prodname FROM requests r JOIN products p ON r.product=p.id JOIN users b ON r.buyer=b.id JOIN users u ON p.owner=u.id WHERE {field}=? ORDER BY r.id DESC""",(self.user["id"],))
        cards = ""
        for r in rows:
            history = "".join(f'<li>{e(h["state"])} · {e(h["name"])} · {e(h["stamp"])}</li>' for h in self.db.execute("SELECT h.*,u.name FROM history h JOIN users u ON h.actor=u.id WHERE request=? ORDER BY h.id",(r["id"],)))
            actions = ""
            if producer:
                choices = {"Enviada":[("Aceptada","Aceptar solicitud"),("Rechazada","Rechazar solicitud")],"Aceptada":[("Atendida","Marcar como atendida")]}.get(r["status"],[])
                if choices:
                    buttons = "".join(f'<button name="state" value="{state}">{label}</button>' for state,label in choices)
                    actions = f'<p>{"Marca como atendida solo después de completar la gestión." if r["status"]=="Aceptada" else "Aceptar permite coordinar. Rechazar cierra esta solicitud."}</p><form class="actions" method="post" action="/responder">{self.hidden()}<input type="hidden" name="id" value="{r["id"]}">{buttons}</form>'
            cards += f'<article><small>AM-{r["id"]:03} · {e(r["town"])}</small><h2>{e(r["name"])} · {r["amount"]} kg</h2><b class="badge">{e(r["status"])}</b><p>Comprador: {e(r["buyername"])} · Productor: {e(r["prodname"])}</p><p>{e(r["mode"])} · {e(r["message"] or "Sin mensaje")}</p><aside>{e(GUIDES[r["status"]])}</aside>{actions}<details><summary>Historial de estados</summary><ul>{history}</ul></details></article>'
        return "<h1>"+("Solicitudes recibidas" if producer else "Mis solicitudes")+"</h1>"+(cards or '<p>Todavía no tienes solicitudes.</p>')+link("/","Volver al catálogo")

    def respond(self):
        target = self.get("state")
        previous = {"Aceptada":"Enviada","Rechazada":"Enviada","Atendida":"Aceptada"}.get(target)
        if not self.user or self.user["role"]!="Productor" or not previous:
            raise ValueError("Acción no disponible.")
        cur = self.db.execute("UPDATE requests SET status=? WHERE id=? AND status=? AND product IN (SELECT id FROM products WHERE owner=?)",(target,self.get("id"),previous,self.user["id"]))
        if cur.rowcount:
            self.event(self.get("id"),target)
        return ("/solicitudes",)


if __name__ == "__main__":
    init()
    print("Abre http://127.0.0.1:8000 en tu navegador. Ctrl+C para cerrar.",flush=True)
    ThreadingHTTPServer(("127.0.0.1",8000),Handler).serve_forever()

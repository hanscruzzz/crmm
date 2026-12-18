import os, csv, io, json, sqlite3, secrets, hmac, hashlib, requests
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, request, redirect, url_for, session, flash, render_template, jsonify, make_response
from werkzeug.security import generate_password_hash, check_password_hash

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(APP_DIR, "four_seas.db"))
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "CHANGE-ME-before-deployment-" + secrets.token_hex(24))
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
                  MAX_CONTENT_LENGTH=8 * 1024 * 1024)

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'sales', active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS leads(id INTEGER PRIMARY KEY, company TEXT NOT NULL, phone TEXT DEFAULT '', email TEXT DEFAULT '', website TEXT DEFAULT '', address TEXT DEFAULT '', category TEXT DEFAULT '', product TEXT DEFAULT '', import_evidence TEXT DEFAULT '', import_type TEXT DEFAULT 'Belum diketahui', source_url TEXT DEFAULT '', source_note TEXT DEFAULT '', pic TEXT DEFAULT '', owner_id INTEGER, status TEXT DEFAULT 'New Lead', consent INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '', created_at TEXT NOT NULL, FOREIGN KEY(owner_id) REFERENCES users(id));
        CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY, lead_id INTEGER, wa_id TEXT, direction TEXT NOT NULL, body TEXT NOT NULL, message_id TEXT, status TEXT DEFAULT 'logged', created_at TEXT NOT NULL, FOREIGN KEY(lead_id) REFERENCES leads(id));
        CREATE TABLE IF NOT EXISTS campaigns(id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone_number_id TEXT DEFAULT '', template_name TEXT NOT NULL, language TEXT DEFAULT 'id', body_preview TEXT DEFAULT '', status TEXT DEFAULT 'Draft', created_by INTEGER, created_at TEXT NOT NULL, FOREIGN KEY(created_by) REFERENCES users(id));
        CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY, user_id INTEGER, action TEXT NOT NULL, detail TEXT DEFAULT '', created_at TEXT NOT NULL, FOREIGN KEY(user_id) REFERENCES users(id));
        CREATE INDEX IF NOT EXISTS idx_leads_company ON leads(company);
        CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads(phone);
        """)
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            username = os.environ.get("ADMIN_USERNAME", "admin")
            password = os.environ.get("ADMIN_PASSWORD", "ChangeThisNow!2026")
            c.execute("INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",
                      (username, generate_password_hash(password), "admin", now()))
            print(f"[FIRST RUN] Admin created: {username}. Set ADMIN_PASSWORD before deployment.")

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def current_user():
    if not session.get("uid"): return None
    with db() as c:
        return c.execute("SELECT id,username,role,active FROM users WHERE id=? AND active=1", (session["uid"],)).fetchone()

def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not current_user(): return redirect(url_for("login"))
        return fn(*a, **kw)
    return wrapper

def admin_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        u=current_user()
        if not u: return redirect(url_for("login"))
        if u["role"] not in ("admin","supervisor"):
            flash("Akses khusus admin/supervisor.", "error"); return redirect(url_for("dashboard"))
        return fn(*a, **kw)
    return wrapper

@app.before_request
def csrf_init():
    if "csrf" not in session: session["csrf"] = secrets.token_urlsafe(24)

@app.context_processor
def inject_globals():
    return {"me": current_user(), "csrf_token": session.get("csrf",""), "wa_ready": bool(os.environ.get("WA_ACCESS_TOKEN") and os.environ.get("WA_PHONE_NUMBER_ID"))}

@app.before_request
def csrf_check():
    if request.method == "POST" and request.path != "/webhook":
        token=request.form.get("_csrf") or request.headers.get("X-CSRF-Token","")
        if not token or not hmac.compare_digest(token, session.get("csrf","")):
            return "Permintaan tidak valid (CSRF). Muat ulang halaman.", 400

def log(action, detail=""):
    u=current_user()
    with db() as c:
        c.execute("INSERT INTO activity(user_id,action,detail,created_at) VALUES(?,?,?,?)",
                  (u["id"] if u else None, action, detail[:500], now()))

@app.route("/health")
def health():
    return jsonify({"ok":True,"service":"FOUR SEAS CRM","whatsapp_configured":bool(os.environ.get("WA_ACCESS_TOKEN") and os.environ.get("WA_PHONE_NUMBER_ID"))})

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method=="POST":
        with db() as c:
            u=c.execute("SELECT * FROM users WHERE username=? AND active=1",(request.form.get("username","").strip(),)).fetchone()
        if u and check_password_hash(u["password_hash"],request.form.get("password","")):
            session.clear(); session["uid"]=u["id"]; session["csrf"]=secrets.token_urlsafe(24)
            return redirect(url_for("dashboard"))
        flash("Username atau password salah.","error")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear(); return redirect(url_for("login"))

@app.route("/")
@login_required
def dashboard():
    with db() as c:
        stats={
          "leads":c.execute("SELECT COUNT(*) FROM leads").fetchone()[0],
          "customers":c.execute("SELECT COUNT(*) FROM leads WHERE status='Customer'").fetchone()[0],
          "followups":c.execute("SELECT COUNT(*) FROM leads WHERE status IN ('Follow-up','Interested')").fetchone()[0],
          "users":c.execute("SELECT COUNT(*) FROM users WHERE active=1").fetchone()[0],
        }
        recent=c.execute("SELECT l.*,u.username owner FROM leads l LEFT JOIN users u ON u.id=l.owner_id ORDER BY l.id DESC LIMIT 8").fetchall()
        acts=c.execute("SELECT a.*,u.username FROM activity a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 8").fetchall()
    return render_template("dashboard.html",stats=stats,recent=recent,acts=acts)

@app.route("/leads")
@login_required
def leads():
    q=request.args.get("q","").strip(); status=request.args.get("status","")
    sql="SELECT l.*,u.username owner FROM leads l LEFT JOIN users u ON u.id=l.owner_id WHERE 1=1"
    args=[]
    if q:
        sql+=" AND (l.company LIKE ? OR l.phone LIKE ? OR l.category LIKE ? OR l.product LIKE ?)"
        args += [f"%{q}%"]*4
    if status: sql+=" AND l.status=?"; args.append(status)
    sql+=" ORDER BY l.id DESC"
    with db() as c:
        rows=c.execute(sql,args).fetchall()
        users=c.execute("SELECT id,username FROM users WHERE active=1 ORDER BY username").fetchall()
    return render_template("leads.html",rows=rows,users=users,q=q,status=status)

@app.route("/leads/add", methods=["POST"])
@login_required
def lead_add():
    company=request.form.get("company","").strip()
    if not company: flash("Nama perusahaan wajib diisi.","error"); return redirect(url_for("leads"))
    u=current_user(); owner=request.form.get("owner_id") or u["id"]
    with db() as c:
        c.execute("""INSERT INTO leads(company,phone,email,website,address,category,product,import_evidence,import_type,source_url,source_note,pic,owner_id,status,consent,notes,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (company,request.form.get("phone","").strip(),request.form.get("email",""),request.form.get("website",""),request.form.get("address",""),request.form.get("category",""),request.form.get("product",""),request.form.get("import_evidence",""),request.form.get("import_type","Belum diketahui"),request.form.get("source_url",""),request.form.get("source_note",""),request.form.get("pic",""),owner,request.form.get("status","New Lead"),1 if request.form.get("consent")=="on" else 0,request.form.get("notes",""),now()))
    log("Lead ditambahkan",company); flash("Lead berhasil disimpan.","success")
    return redirect(url_for("leads"))

@app.route("/leads/<int:lead_id>/update", methods=["POST"])
@login_required
def lead_update(lead_id):
    u=current_user()
    with db() as c:
        lead=c.execute("SELECT * FROM leads WHERE id=?",(lead_id,)).fetchone()
        if not lead: return "Lead tidak ditemukan",404
        if u["role"]=="sales" and lead["owner_id"] not in (None,u["id"]): return "Tidak memiliki akses",403
        c.execute("UPDATE leads SET status=?,owner_id=?,notes=?,consent=? WHERE id=?",
          (request.form.get("status",lead["status"]),request.form.get("owner_id") or lead["owner_id"],request.form.get("notes",lead["notes"]),1 if request.form.get("consent")=="on" else 0,lead_id))
    log("Lead diperbarui",str(lead_id)); flash("Perubahan disimpan.","success")
    return redirect(url_for("leads"))

@app.route("/leads/import", methods=["POST"])
@login_required
def import_csv():
    f=request.files.get("file")
    if not f or not f.filename.lower().endswith(".csv"):
        flash("Pilih file CSV UTF-8.","error"); return redirect(url_for("leads"))
    try:
        stream=io.StringIO(f.stream.read().decode("utf-8-sig")); reader=csv.DictReader(stream); count=0
        with db() as c:
            for r in reader:
                company=(r.get("company") or r.get("nama_perusahaan") or r.get("Nama Perusahaan") or "").strip()
                if not company: continue
                c.execute("INSERT INTO leads(company,phone,email,website,address,category,product,source_url,import_type,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (company,r.get("phone") or r.get("whatsapp") or "",r.get("email",""),r.get("website",""),r.get("address") or r.get("alamat",""),r.get("category") or r.get("kategori",""),r.get("product") or r.get("produk",""),r.get("source_url",""),r.get("import_type","Belum diketahui"),now()))
                count+=1
        log("Import CSV",f"{count} baris"); flash(f"{count} lead berhasil diimpor.","success")
    except Exception as e: flash("Gagal membaca CSV: "+str(e),"error")
    return redirect(url_for("leads"))

@app.route("/leads/export")
@login_required
def export_csv():
    with db() as c: rows=c.execute("SELECT company,phone,email,website,address,category,product,import_evidence,import_type,source_url,pic,status,consent,notes FROM leads ORDER BY id DESC").fetchall()
    out=io.StringIO(); w=csv.writer(out); w.writerow(["company","phone","email","website","address","category","product","import_evidence","import_type","source_url","pic","status","consent","notes"])
    w.writerows([tuple(r) for r in rows])
    resp=make_response("\\ufeff"+out.getvalue()); resp.headers["Content-Type"]="text/csv; charset=utf-8"; resp.headers["Content-Disposition"]="attachment; filename=four_seas_leads.csv"; return resp

@app.route("/team", methods=["GET","POST"])
@admin_required
def team():
    if request.method=="POST":
        username=request.form.get("username","").strip(); password=request.form.get("password",""); role=request.form.get("role","sales")
        if len(password)<12: flash("Password minimal 12 karakter.","error")
        elif role not in ("admin","supervisor","sales"): flash("Role tidak valid.","error")
        else:
            try:
                with db() as c: c.execute("INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?)",(username,generate_password_hash(password),role,now()))
                log("User dibuat",username); flash("User berhasil dibuat.","success")
            except sqlite3.IntegrityError: flash("Username sudah digunakan.","error")
    with db() as c: users=c.execute("SELECT id,username,role,active,created_at FROM users ORDER BY id").fetchall()
    return render_template("team.html",users=users)

@app.route("/campaigns", methods=["GET","POST"])
@login_required
def campaigns():
    if request.method=="POST":
        name=request.form.get("name","").strip(); template=request.form.get("template_name","").strip()
        if not name or not template: flash("Nama campaign dan nama template Meta wajib diisi.","error")
        else:
            with db() as c: c.execute("INSERT INTO campaigns(name,template_name,language,body_preview,created_by,created_at) VALUES(?,?,?,?,?,?)",(name,template,request.form.get("language","id"),request.form.get("body_preview",""),current_user()["id"],now()))
            log("Campaign dibuat",name); flash("Draft campaign tersimpan. Belum ada pesan yang dikirim.","success")
    with db() as c: rows=c.execute("SELECT ca.*,u.username FROM campaigns ca LEFT JOIN users u ON u.id=ca.created_by ORDER BY ca.id DESC").fetchall()
    return render_template("campaigns.html",rows=rows)

@app.route("/inbox")
@login_required
def inbox():
    with db() as c:
        rows=c.execute("SELECT cv.*,l.company,l.phone FROM conversations cv LEFT JOIN leads l ON l.id=cv.lead_id ORDER BY cv.id DESC LIMIT 100").fetchall()
    return render_template("inbox.html",rows=rows)

def wa_send_template(to, template_name, language="id", components=None):
    token=os.environ.get("WA_ACCESS_TOKEN"); phone_id=os.environ.get("WA_PHONE_NUMBER_ID")
    if not token or not phone_id: raise RuntimeError("WhatsApp Cloud API belum dikonfigurasi.")
    payload={"messaging_product":"whatsapp","to":to,"type":"template","template":{"name":template_name,"language":{"code":language}}}
    if components: payload["template"]["components"]=components
    r=requests.post(f"https://graph.facebook.com/v21.0/{phone_id}/messages",headers={"Authorization":f"Bearer {token}","Content-Type":"application/json"},json=payload,timeout=20)
    if r.status_code>=300: raise RuntimeError(f"Meta API {r.status_code}: {r.text[:500]}")
    return r.json()

@app.route("/send-template", methods=["POST"])
@login_required
def send_template():
    lead_id=request.form.get("lead_id",type=int); template=request.form.get("template_name","").strip()
    with db() as c: lead=c.execute("SELECT * FROM leads WHERE id=?",(lead_id,)).fetchone()
    if not lead or not lead["phone"]: flash("Lead tidak memiliki nomor telepon.","error"); return redirect(url_for("inbox"))
    if not lead["consent"]: flash("Customer belum tercatat memberikan persetujuan menerima pesan.","error"); return redirect(url_for("inbox"))
    try:
        result=wa_send_template(lead["phone"],template,request.form.get("language","id"))
        msg_id=(result.get("messages") or [{}])[0].get("id","")
        with db() as c: c.execute("INSERT INTO conversations(lead_id,wa_id,direction,body,message_id,status,created_at) VALUES(?,?,?,?,?,?,?)",(lead_id,lead["phone"],"out",f"Template: {template}",msg_id,"accepted",now()))
        log("WhatsApp template dikirim",lead["company"]); flash("Pesan diterima API Meta untuk diproses.","success")
    except Exception as e: flash("Pesan tidak terkirim: "+str(e),"error")
    return redirect(url_for("inbox"))

@app.route("/webhook", methods=["GET","POST"])
def webhook():
    if request.method=="GET":
        verify=request.args.get("hub.verify_token"); challenge=request.args.get("hub.challenge")
        if verify and hmac.compare_digest(verify,os.environ.get("WA_VERIFY_TOKEN","")): return challenge or "",200
        return "Verification failed",403
    # Verify Meta webhook signature before processing production events.
    app_secret=os.environ.get("WA_APP_SECRET","")
    signature=request.headers.get("X-Hub-Signature-256","")
    raw=request.get_data()
    if not app_secret:
        return "Webhook app secret is not configured",503
    expected="sha256="+hmac.new(app_secret.encode(),raw,hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(signature,expected):
        return "Invalid webhook signature",403
    data=request.get_json(silent=True) or {}
    try:
        for entry in data.get("entry",[]):
            for change in entry.get("changes",[]):
                value=change.get("value",{})
                for msg in value.get("messages",[]):
                    wa_id=msg.get("from",""); body=(msg.get("text") or {}).get("body") or f"[{msg.get('type','message')}]"
                    with db() as c:
                        lead=c.execute("SELECT id FROM leads WHERE phone=?",(wa_id,)).fetchone()
                        c.execute("INSERT INTO conversations(lead_id,wa_id,direction,body,message_id,status,created_at) VALUES(?,?,?,?,?,?,?)",(lead["id"] if lead else None,wa_id,"in",body,msg.get("id",""),"received",now()))
        return "EVENT_RECEIVED",200
    except Exception as e: app.logger.exception(e); return "Webhook processing error",500

@app.route("/settings")
@login_required
def settings():
    return render_template("settings.html")

if __name__=="__main__":
    init_db()
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT","5000")),debug=False)

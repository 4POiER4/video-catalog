import os, re, secrets, sqlite3, hmac, time, uuid, shutil, sys, difflib, threading, zipfile, io
import quick_preview
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta
from pathlib import Path
from flask import Flask, abort, flash, g, redirect, render_template, request, send_file, send_from_directory, session, url_for
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.exceptions import RequestEntityTooLarge

DATA = Path(os.environ.get("DATA_DIR", "./data")).resolve()
MEDIA = DATA / "media"
DOCUMENTS = DATA / "documents"
PREVIEWS = DATA / "previews"
DATA.mkdir(parents=True, exist_ok=True)
MEDIA.mkdir(exist_ok=True)
DOCUMENTS.mkdir(exist_ok=True)
PREVIEWS.mkdir(exist_ok=True)
(DATA / "tmp").mkdir(exist_ok=True)
DB = DATA / "catalog.sqlite3"
MAX_VIDEO = int(float(os.getenv("MAX_VIDEO_GB", "2")) * 1024**3)
MAX_BATCH = int(float(os.getenv("MAX_BATCH_GB", "8")) * 1024**3)
EXTENSIONS = {".mp4":"video/mp4", ".m4v":"video/mp4", ".webm":"video/webm", ".mov":"video/quicktime", ".ogv":"video/ogg", ".ogg":"video/ogg"}
DOC_MAX_MB = int(os.getenv("MAX_DOCUMENT_MB","100"))
MAX_DOCUMENT = DOC_MAX_MB * 1024**2
DOC_BATCH, DOC_PER_VIDEO = 10, 50
DOCUMENT_TYPES = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp", ".txt", ".csv"}
DOCUMENT_ACCEPT = ",".join(sorted(DOCUMENT_TYPES))
PAGE_SIZE = 24
def private_write(path, text):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
def secret():
    path = DATA / ".session-key"
    if not path.exists():
        try: private_write(path, secrets.token_hex(48))
        except FileExistsError: pass
    return path.read_text().strip()
def connect():
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=30000")
    return db
def init():
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS videos (
          id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
          tags TEXT NOT NULL DEFAULT '', filename TEXT NOT NULL UNIQUE,
          original_name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL,
          position INTEGER NOT NULL, created TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS video_order ON videos(position,id);
        CREATE TABLE IF NOT EXISTS documents (
          id TEXT PRIMARY KEY, video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
          filename TEXT NOT NULL UNIQUE, original_name TEXT NOT NULL, size INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS documents_video ON documents(video_id);
        CREATE TABLE IF NOT EXISTS admin (id INTEGER PRIMARY KEY CHECK(id=1), hash TEXT NOT NULL);
        CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(title, description, tags, tokenize='unicode61');
        CREATE VIRTUAL TABLE IF NOT EXISTS search_vocab USING fts5vocab(search_index,'row');
        """)
        if not db.execute("SELECT id FROM admin WHERE id=1").fetchone():
            password = secrets.token_urlsafe(20)
            path = DATA / "admin-password.txt"
            if path.exists(): password = path.read_text().strip()
            else: private_write(path, password+"\n")
            db.execute("INSERT INTO admin VALUES(1,?)", (generate_password_hash(password),))
init()
app = Flask(__name__)
app.config.update(SECRET_KEY=secret(), MAX_CONTENT_LENGTH=MAX_BATCH, MAX_FORM_MEMORY_SIZE=512*1024,
    MAX_FORM_PARTS=200, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE","0")=="1", PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
def db():
    if "db" not in g: g.db = connect()
    return g.db
@app.teardown_appcontext
def close(_):
    if "db" in g: g.db.close()
@app.context_processor
def common():
    if "csrf" not in session: session["csrf"] = secrets.token_urlsafe(32)
    return dict(csrf=session["csrf"], max_video=round(MAX_VIDEO/1024**3,1), max_batch=round(MAX_BATCH/1024**3,1), max_document=DOC_MAX_MB, doc_batch=DOC_BATCH, doc_per_video=DOC_PER_VIDEO, document_accept=DOCUMENT_ACCEPT)
@app.before_request
def guard():
    if request.path.startswith("/admin") and request.endpoint != "login" and not session.get("admin"):
        abort(403)
    if request.endpoint == "upload_documents":
        request.max_content_length = min(MAX_BATCH, DOC_BATCH * MAX_DOCUMENT + 1024**2)
    if request.method == "POST":
        expected = session.get("csrf","")
        supplied = request.form.get("csrf","")
        if not expected or not hmac.compare_digest(expected,supplied): abort(403)
@app.after_request
def headers(response):
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    response.headers["Referrer-Policy"]="same-origin"
    response.headers["Content-Security-Policy"]="default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
    if request.path.startswith("/admin") or session.get("admin"): response.headers["Cache-Control"]="no-store"
    return response
@app.errorhandler(403)
def forbidden(_): return render_template("error.html", title="Доступ запрещён", message="Эта страница доступна только администратору."),403
@app.errorhandler(413)
def too_large(_): return render_template("error.html", title="Файлы слишком большие", message="Загрузите меньший объём за один раз или увеличьте лимит в настройках."),413
@app.errorhandler(404)
def missing(_): return render_template("error.html", title="Страница не найдена", message="Возможно, видео было удалено."),404

# Unicode lexical indexing: Cyrillic normalization, concise Russian suffix heuristics and typo fallback.
WORDS = re.compile(r"[0-9a-zа-я]+", re.I)
SUFFIXES = tuple(sorted(("иями","ями","ами","ями","ого","ему","ыми","ими","иях","ах","ях","овать","ировать","ение","ения","ению","ений","анию","ания","ание","ность","ности","остями","остью","остях","ов","ев","ей","ом","ем","ий","ый","ая","ое","ые","ую","юю","ия","ие","ии","ию","ям","ам","а","я","у","ю","ы","и","е","о"), key=len, reverse=True))
GROUPS = (("инструкция","руководство","мануал","обучение","урок"), ("видеоролик","видео","ролик","клип"), ("настройка","конфигурация"), ("ошибка","сбой","проблема"))
def words(s): return WORDS.findall(s.lower().replace("ё","е"))
def stem(w):
    if re.fullmatch(r"[а-я]+",w) and len(w)>=5:
        for suff in SUFFIXES:
            if w.endswith(suff) and len(w)-len(suff)>=3: return w[:-len(suff)]
    return w
SYN = [{stem(w) for w in group} for group in GROUPS]
def index_text(s): return " ".join(dict.fromkeys([x for w in words(s) for x in (w,stem(w))]))
def reindex(c,id,title,desc,tags):
    c.execute("DELETE FROM search_index WHERE rowid=?",(id,))
    c.execute("INSERT INTO search_index(rowid,title,description,tags) VALUES(?,?,?,?)",(id,index_text(title),index_text(desc),index_text(tags)))
def expression(terms, fuzzy=False):
    result=[]
    for w in terms:
        base=stem(w); alts={w,base}
        for group in SYN:
            if base in group: alts |= group
        if fuzzy and len(w)>=4:
            candidates=[r[0] for r in db().execute("SELECT term FROM search_vocab WHERE length(term) BETWEEN ? AND ? LIMIT 15000",(max(3,len(base)-2),len(w)+2))]
            alts.update(difflib.get_close_matches(base,candidates,n=3,cutoff=.72))
            alts.update(difflib.get_close_matches(w,candidates,n=2,cutoff=.76))
        result.append("("+" OR ".join('"'+a+'"*' for a in sorted(alts) if a)+")")
    return " AND ".join(result)
def search(q,page):
    c=db()
    terms=list(dict.fromkeys(words(q)))[:10]
    if not terms:
        total=c.execute("SELECT count(*) FROM videos").fetchone()[0]
        rows=c.execute("SELECT * FROM videos ORDER BY position,id LIMIT ? OFFSET ?",(PAGE_SIZE,(page-1)*PAGE_SIZE)).fetchall()
        return rows,total,False
    expr=expression(terms)
    count=lambda e:c.execute("SELECT count(*) FROM search_index WHERE search_index MATCH ?",(e,)).fetchone()[0]
    total=count(expr); fuzzy=False
    if not total:
        expr=expression(terms,True); total=count(expr); fuzzy=bool(total)
    rows=c.execute("""SELECT videos.* FROM search_index JOIN videos ON videos.id=search_index.rowid
        WHERE search_index MATCH ? ORDER BY bm25(search_index,8.0,1.0,5.0), videos.position, videos.id
        LIMIT ? OFFSET ?""",(expr,PAGE_SIZE,(page-1)*PAGE_SIZE)).fetchall()
    return rows,total,fuzzy
def document_map(videos):
    if not videos: return {}
    result=defaultdict(list)
    ids=[v["id"] for v in videos]
    for start in range(0,len(ids),500):
        batch=ids[start:start+500]
        marks=",".join("?" for _ in batch)
        for row in db().execute(f"SELECT * FROM documents WHERE video_id IN ({marks}) ORDER BY rowid",batch):
            result[row["video_id"]].append(row)
    return result
@app.get("/")
def catalog():
    q=request.args.get("q","").strip()[:180]
    page=max(1,min(100000,request.args.get("page",1,type=int)))
    rows,total,fuzzy=search(q,page)
    pages=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE)
    if page>pages: return redirect(url_for("catalog",q=q,page=pages))
    context=dict(videos=rows,documents=document_map(rows),total=total,q=q,page=page,pages=pages,fuzzy=fuzzy)
    if request.args.get("partial")=="1": return render_template("results.html",**context)
    return render_template("catalog.html",**context)
@app.get("/health")
def health():
    db().execute("SELECT 1")
    return {"ok":True}
@app.get("/video/<int:id>")
def video(id):
    row=db().execute("SELECT filename,mime,original_name FROM videos WHERE id=?",(id,)).fetchone()
    if not row: abort(404)
    return send_from_directory(MEDIA,row["filename"],mimetype=row["mime"],conditional=True,download_name=row["original_name"],max_age=3600)

@app.get("/video/<int:id>/documents/<doc_id>")
def download_document(id,doc_id):
    row=db().execute("SELECT * FROM documents WHERE video_id=? AND id=?",(id,doc_id)).fetchone()
    if not row: abort(404)
    response=send_from_directory(DOCUMENTS,row["filename"],mimetype="application/octet-stream",
        as_attachment=True,download_name=row["original_name"],conditional=True,max_age=0)
    response.headers["Cache-Control"]="no-store"
    return response

def clear_preview(filename):
    for suffix in (".pdf",".request",".failed",".part"):
        (PREVIEWS/(filename+suffix)).unlink(missing_ok=True)

def renderer_online():
    try:return time.time()-(PREVIEWS/".worker-heartbeat").stat().st_mtime<150
    except OSError:return False

@app.get("/video/<int:id>/documents/<doc_id>/preview")
def preview_document(id,doc_id):
    row=db().execute("SELECT * FROM documents WHERE video_id=? AND id=?",(id,doc_id)).fetchone()
    if not row:abort(404)
    path=DOCUMENTS/row["filename"]
    if not path.is_file():abort(404)
    ext=path.suffix.lower()
    if ext in quick_preview.QUICK_EXT:
        try:blocks=quick_preview.extract(path,ext)
        except quick_preview.PreviewError:
            return render_template("document_preview.html",document=row,state="unsupported",full_available=renderer_online())
        return render_template("document_preview.html",document=row,state="quick",blocks=blocks,full_available=renderer_online() or (PREVIEWS/(row["filename"]+".pdf")).is_file())
    return full_document_preview(id,doc_id)

@app.get("/video/<int:id>/documents/<doc_id>/preview-image")
def preview_image(id,doc_id):
    row=db().execute("SELECT filename FROM documents WHERE video_id=? AND id=?",(id,doc_id)).fetchone()
    if not row:abort(404)
    member=request.args.get("member","")
    try:
        data,mime=quick_preview.load_image(DOCUMENTS/row["filename"],member)
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile,KeyError,NotImplementedError):abort(404)
    return send_file(io.BytesIO(data),mimetype=mime,max_age=0)

@app.get("/video/<int:id>/documents/<doc_id>/preview/full")
def full_document_preview(id,doc_id):
    row=db().execute("SELECT * FROM documents WHERE video_id=? AND id=?",(id,doc_id)).fetchone()
    if not row: abort(404)
    filename=row["filename"]
    original=DOCUMENTS/filename
    if not original.is_file(): abort(404)
    ext=Path(filename).suffix.lower()
    if ext==".pdf":
        response=send_from_directory(DOCUMENTS,filename,mimetype="application/pdf",
            as_attachment=False,download_name=row["original_name"],conditional=True,max_age=0)
        response.headers["Cache-Control"]="no-store"
        return response
    if ext in {".txt",".csv"}:
        with original.open("rb") as f: content=f.read(1024**2+1)
        truncated=len(content)>1024**2
        content=content[:1024**2]
        try: decoded=content.decode("utf-16" if content.startswith((bytes.fromhex("fffe"),bytes.fromhex("feff"))) else "utf-8-sig")
        except UnicodeDecodeError: decoded=content.decode("cp1251",errors="replace")
        return render_template("document_preview.html",document=row,text=decoded,truncated=truncated,state="text")
    pdf=PREVIEWS/(filename+".pdf")
    if pdf.is_file():
        response=send_from_directory(PREVIEWS,pdf.name,mimetype="application/pdf",as_attachment=False,
            download_name=Path(row["original_name"]).stem+".pdf",conditional=True,max_age=0)
        response.headers["Cache-Control"]="no-store"
        return response
    if not renderer_online():
        return render_template("document_preview.html",document=row,state="offline")
    failed=PREVIEWS/(filename+".failed")
    job=PREVIEWS/(filename+".request")
    try:
        # A failed render can be retried after a short cooldown; repeated clicks do not create extra jobs.
        if failed.exists() and time.time()-failed.stat().st_mtime<300:
            return render_template("document_preview.html",document=row,state="failed")
        failed.unlink(missing_ok=True)
        try:
            fd=os.open(job,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
        except FileExistsError: pass
        if time.time()-job.stat().st_mtime>240:
            return render_template("document_preview.html",document=row,state="waiting")
    except FileNotFoundError:
        # The worker may finish between the existence check and stat; pick up the result on refresh.
        pass
    return render_template("document_preview.html",document=row,state="pending")

attempts=defaultdict(deque); attempt_lock=threading.Lock()
@app.route("/admin/login",methods=["GET","POST"])
def login():
    if session.get("admin"): return redirect(url_for("admin"))
    if request.method=="POST":
        ip=request.remote_addr or "local"
        now=time.monotonic()
        with attempt_lock:
            a=attempts[ip]
            while a and now-a[0]>300: a.popleft()
            if len(a)>=8: return render_template("login.html",error="Слишком много попыток. Подождите 5 минут."),429
            a.append(now)
            if len(attempts)>10000: attempts.clear()
        if request.form.get("username")=="admin" and check_password_hash(db().execute("SELECT hash FROM admin WHERE id=1").fetchone()[0],request.form.get("password","")[:512]):
            with attempt_lock: attempts.pop(ip,None)
            session.clear();session["admin"]=True;session.permanent=True
            return redirect(url_for("admin"))
        return render_template("login.html",error="Неверный логин или пароль."),401
    return render_template("login.html")
@app.post("/admin/logout")
def logout(): session.clear();return redirect(url_for("catalog"))
def fields(title,desc,tags):
    title=title.strip()[:160]
    if not title: raise ValueError("Введите название.")
    return title,desc.strip()[:6000],tags.strip()[:400]
@app.get("/admin")
def admin():
    rows=db().execute("SELECT * FROM videos ORDER BY position,id").fetchall()
    docs=document_map(rows)
    return render_template("admin.html",videos=rows,documents=docs,
        used=sum(r["size"] for r in rows)+sum(d["size"] for group in docs.values() for d in group),
        free=shutil.disk_usage(DATA).free)
def file_valid(file,ext):
    head=file.stream.read(64);file.stream.seek(0)
    if ext in (".mp4",".m4v"): return len(head)>=12 and head[4:8]==b"ftyp"
    if ext==".mov": return len(head)>=8 and head[4:8] in (b"ftyp",b"moov",b"mdat",b"wide",b"free")
    if ext==".webm": return head.startswith(b"\x1a\x45\xdf\xa3")
    return head.startswith(b"OggS")
@app.post("/admin/upload")
def upload():
    files=[f for f in request.files.getlist("videos") if f.filename]
    if not files: flash("Выберите хотя бы один видеофайл.","error");return redirect(url_for("admin"))
    if len(files)>50: flash("Не более 50 файлов за один запрос.","error");return redirect(url_for("admin"))
    saved=[];errors=[]
    for f in files:
        name=Path(f.filename.replace("\\","/")).name[:255];ext=Path(name).suffix.lower()
        if ext not in EXTENSIONS or not file_valid(f,ext):
            errors.append(name+": неподдерживаемый формат.");continue
        filename=uuid.uuid4().hex+ext
        target=MEDIA/filename;tmp=MEDIA/(filename+".part")
        try:
            title,desc,tags=fields(request.form.get("title","") if len(files)==1 and request.form.get("title","").strip() else Path(name).stem,
                request.form.get("description",""),request.form.get("tags",""))
            size=0
            with tmp.open("xb") as out:
                while True:
                    chunk=f.stream.read(1024*1024)
                    if not chunk: break
                    size+=len(chunk)
                    if size>MAX_VIDEO: raise ValueError("Превышен лимит одного файла.")
                    if shutil.disk_usage(DATA).free<64*1024**2: raise ValueError("Недостаточно места на диске.")
                    out.write(chunk)
            if not size: raise ValueError("Пустой файл.")
            tmp.replace(target)
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                pos=c.execute("SELECT coalesce(max(position),0)+1 FROM videos").fetchone()[0]
                cur=c.execute("INSERT INTO videos(title,description,tags,filename,original_name,mime,size,position,created) VALUES(?,?,?,?,?,?,?,?,?)",
                    (title,desc,tags,filename,name,EXTENSIONS[ext],size,pos,datetime.now(timezone.utc).isoformat()))
                reindex(c,cur.lastrowid,title,desc,tags)
            saved.append(title)
        except (ValueError,OSError,sqlite3.Error) as e:
            tmp.unlink(missing_ok=True);target.unlink(missing_ok=True);errors.append(name+": "+(str(e) if isinstance(e,ValueError) else "Не удалось сохранить файл."))
    if saved: flash(f"Добавлено видео: {len(saved)}.","success")
    for e in errors[:10]: flash(e,"error")
    return redirect(url_for("admin"))
def document_valid(f,ext):
    f.stream.seek(0)
    head=f.stream.read(1024)
    f.stream.seek(0)
    if ext==".pdf": return head.startswith(b"%PDF-")
    if ext in {".doc",".xls",".ppt"}:
        return head.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
    package_parts={".docx":"word/document.xml",".xlsx":"xl/workbook.xml",".pptx":"ppt/presentation.xml",
                   ".odt":"content.xml",".ods":"content.xml",".odp":"content.xml"}
    if ext in package_parts:
        if not head.startswith(b"PK"): return False
        try:
            with zipfile.ZipFile(f.stream) as z:
                names=set(z.namelist())
                part=package_parts[ext]
                if ext in {".docx",".xlsx",".pptx"}:
                    return part in names and "[Content_Types].xml" in names and not any(
                        n.lower().endswith("vbaproject.bin") for n in names)
                info=z.getinfo("mimetype")
                return part in names and info.file_size < 128 and z.read(info)=={
                    ".odt":b"application/vnd.oasis.opendocument.text",
                    ".ods":b"application/vnd.oasis.opendocument.spreadsheet",
                    ".odp":b"application/vnd.oasis.opendocument.presentation"}[ext]
        except (KeyError,ValueError,OSError,zipfile.BadZipFile,RuntimeError,NotImplementedError):
            return False
        finally:
            f.stream.seek(0)
    return ext in {".txt",".csv"} and bool(head) and (b"\x00" not in head or head.startswith((b"\xff\xfe",b"\xfe\xff")))

@app.post("/admin/video/<int:id>/documents")
def upload_documents(id):
    if not db().execute("SELECT 1 FROM videos WHERE id=?",(id,)).fetchone(): abort(404)
    files=[f for f in request.files.getlist("documents") if f.filename]
    back=url_for("admin",_anchor=f"v{id}")
    if not files or len(files)>DOC_BATCH:
        flash(f"Выберите от 1 до {DOC_BATCH} документов.","error");return redirect(back)
    saved=0
    for f in files:
        name=Path(f.filename.replace(chr(92),"/")).name
        name="".join(ch for ch in name if ch.isprintable())[:255]
        ext=Path(name).suffix.lower()
        doc_id=uuid.uuid4().hex; filename=doc_id+ext
        target=DOCUMENTS/filename;tmp=DOCUMENTS/(filename+".part")
        try:
            f.stream.seek(0,2);size=f.stream.tell();f.stream.seek(0)
            if not 0<size<=MAX_DOCUMENT: raise ValueError(f"Файл пустой или больше {DOC_MAX_MB} МБ.")
            if ext not in DOCUMENT_TYPES or not document_valid(f,ext): raise ValueError("Неподдерживаемый или неверный формат документа.")
            if shutil.disk_usage(DATA).free<size+64*1024**2: raise ValueError("Недостаточно места на диске.")
            with tmp.open("xb") as out:
                shutil.copyfileobj(f.stream,out,1024*1024)
            if tmp.stat().st_size != size: raise ValueError("Не удалось полностью сохранить файл.")
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                if not c.execute("SELECT 1 FROM videos WHERE id=?",(id,)).fetchone(): raise ValueError("Видео было удалено.")
                if c.execute("SELECT count(*) FROM documents WHERE video_id=?",(id,)).fetchone()[0]>=DOC_PER_VIDEO:
                    raise ValueError(f"Не более {DOC_PER_VIDEO} документов на видео.")
                tmp.replace(target)
                c.execute("INSERT INTO documents VALUES(?,?,?,?,?)",(doc_id,id,filename,name,size))
            saved+=1
        except (ValueError,OSError,sqlite3.Error) as e:
            tmp.unlink(missing_ok=True);target.unlink(missing_ok=True)
            flash(name+": "+(str(e) if isinstance(e,ValueError) else "Не удалось сохранить файл."),"error")
    if saved: flash(f"Добавлено документов: {saved}.","success")
    return redirect(back)

@app.post("/admin/video/<int:id>/documents/<doc_id>/delete")
def delete_document(id,doc_id):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT filename FROM documents WHERE video_id=? AND id=?",(id,doc_id)).fetchone()
        if not row: abort(404)
        c.execute("DELETE FROM documents WHERE video_id=? AND id=?",(id,doc_id))
    (DOCUMENTS/row["filename"]).unlink(missing_ok=True)
    clear_preview(row["filename"])
    flash("Документ удалён.","success")
    return redirect(url_for("admin",_anchor=f"v{id}"))

@app.post("/admin/video/<int:id>/edit")
def edit(id):
    try: title,desc,tags=fields(request.form.get("title",""),request.form.get("description",""),request.form.get("tags",""))
    except ValueError as e: flash(str(e),"error");return redirect(url_for("admin"))
    with db() as c:
        if not c.execute("UPDATE videos SET title=?,description=?,tags=? WHERE id=?",(title,desc,tags,id)).rowcount: abort(404)
        reindex(c,id,title,desc,tags)
    flash("Изменения сохранены.","success"); return redirect(url_for("admin",_anchor=f"v{id}"))
@app.post("/admin/video/<int:id>/delete")
def delete(id):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row=c.execute("SELECT filename FROM videos WHERE id=?",(id,)).fetchone()
        if not row: abort(404)
        docs=c.execute("SELECT filename FROM documents WHERE video_id=?",(id,)).fetchall()
        c.execute("DELETE FROM search_index WHERE rowid=?",(id,));c.execute("DELETE FROM videos WHERE id=?",(id,))
    (MEDIA/row["filename"]).unlink(missing_ok=True)
    for doc in docs:
        (DOCUMENTS/doc["filename"]).unlink(missing_ok=True)
        clear_preview(doc["filename"])
    flash("Видео удалено.","success");return redirect(url_for("admin"))
def ordered(c): return [r[0] for r in c.execute("SELECT id FROM videos ORDER BY position,id")]
def set_order(c,ids):
    c.executemany("UPDATE videos SET position=? WHERE id=?",[(n,id) for n,id in enumerate(ids,1)])
@app.post("/admin/video/<int:id>/move")
def move(id):
    with db() as c:
        c.execute("BEGIN IMMEDIATE");ids=ordered(c)
        if id not in ids: abort(404)
        i=ids.index(id);action=request.form.get("direction","")
        j={"first":0,"last":len(ids)-1,"up":max(0,i-1),"down":min(len(ids)-1,i+1)}.get(action)
        if j is None: abort(400)
        ids.pop(i);ids.insert(j,id);set_order(c,ids)
    return redirect(url_for("admin",_anchor=f"v{id}"))
@app.post("/admin/reorder")
def reorder():
    try: ids=[int(x) for x in request.form.get("order","").split(",") if x]
    except ValueError: abort(400)
    with db() as c:
        c.execute("BEGIN IMMEDIATE");current=ordered(c)
        if len(ids)!=len(current) or set(ids)!=set(current): abort(409)
        set_order(c,ids)
    flash("Порядок сохранён.","success");return redirect(url_for("admin"))
@app.template_filter("size")
def size(n):
    if n>=1024**3:return f"{n/1024**3:.1f} ГБ"
    if n<1024**2: return f"{max(1,(n+1023)//1024)} КБ"
    return f"{n/1024**2:.1f} МБ"
if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="reset-password":
        password=secrets.token_urlsafe(20)
        with connect() as c: c.execute("UPDATE admin SET hash=? WHERE id=1",(generate_password_hash(password),))
        tmp=DATA/"admin-password.new"
        tmp.unlink(missing_ok=True);private_write(tmp,password+"\n");tmp.replace(DATA/"admin-password.txt")
        print("Пароль обновлён. Получите его из /data/admin-password.txt.")
    else: app.run("127.0.0.1",8170)

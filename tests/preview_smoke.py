"""Integration with a real, separate Office conversion service and disposable data."""
import io, os, time
from pathlib import Path
import app as mod

admin=mod.app.test_client(); public=mod.app.test_client()
admin.get("/admin/login")
with admin.session_transaction() as s: csrf=s["csrf"]
assert admin.post("/admin/login",data={"username":"admin","password":(mod.DATA/"admin-password.txt").read_text().strip(),"csrf":csrf}).status_code==302
admin.get("/admin")
with admin.session_transaction() as s: csrf=s["csrf"]
video=io.BytesIO(bytes.fromhex("000000186674797069736f6d")+b"0"*128)
assert admin.post("/admin/upload",data={"csrf":csrf,"videos":(video,"preview-test.mp4")},content_type="multipart/form-data").status_code==302
with mod.connect() as c: lesson=c.execute("SELECT id FROM videos").fetchone()[0]
fixtures=Path("/fixtures")
payload=[(io.BytesIO((fixtures/f).read_bytes()),f) for f in ("lesson.docx","lesson.xlsx","lesson.pptx")]
payload.extend([(io.BytesIO(b"%PDF-1.4\n%%EOF"),"test.pdf"),(io.BytesIO(b"<script>alert(1)</script>"),"test.txt")])
assert admin.post(f"/admin/video/{lesson}/documents",data={"csrf":csrf,"documents":payload},content_type="multipart/form-data").status_code==302
with mod.connect() as c: docs=c.execute("SELECT * FROM documents WHERE video_id=?",(lesson,)).fetchall()
assert len(docs)==5, len(docs)
html=public.get("/").get_data(as_text=True)
assert "Просмотреть" in html and "Скачать" in html
office=[]
for d in docs:
    url=f"/video/{lesson}/documents/{d['id']}/preview"
    if d["filename"].endswith((".docx",".xlsx",".pptx")):url+="/full"
    resp=public.get(url)
    assert resp.status_code==200
    if d["filename"].endswith(".pdf"):
        assert resp.mimetype=="application/pdf" and resp.headers["Content-Disposition"].startswith("inline")
    elif d["filename"].endswith(".txt"):
        assert b"&lt;script&gt;" in resp.data and b"<script>alert(1)</script>" not in resp.data
    else:
        office.append((d,url))
        assert "Подготавливаем" in resp.get_data(as_text=True) or resp.mimetype=="application/pdf"
    resp.close()
deadline=time.monotonic()+120
while office and time.monotonic()<deadline:
    for d,url in office[:]:
        resp=public.get(url)
        if resp.mimetype=="application/pdf":
            assert resp.data.startswith(b"%PDF-") and len(resp.data)>1000
            assert resp.headers["Content-Disposition"].startswith("inline")
            original=public.get(url.removesuffix("/preview/full"))
            assert original.data==(fixtures/d["original_name"]).read_bytes()
            original.close()
            (mod.DATA/(d["original_name"]+".pdf")).write_bytes(resp.data)
            office.remove((d,url))
            print(d["original_name"],"preview and original OK",flush=True)
        elif "Не удалось подготовить" in resp.get_data(as_text=True):
            raise AssertionError("Converter failed: "+d["original_name"])
        resp.close()
    if office: time.sleep(2)
assert not office, "Timed out: "+str([d["original_name"] for d,_ in office])
# All files were attached to the original lesson; remove just a disposable document and check cache cleanup.
with mod.connect() as c: first=c.execute("SELECT * FROM documents WHERE original_name='lesson.docx'").fetchone()
assert admin.post(f"/admin/video/{lesson}/documents/{first['id']}/delete",data={"csrf":csrf}).status_code==302
assert public.get(f"/video/{lesson}/documents/{first['id']}/preview").status_code==404
assert not (mod.PREVIEWS/(first["filename"]+".pdf")).exists()
print("PDF, text, office preview, downloads and deletion OK")

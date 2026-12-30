import os, io, re, tempfile
from pathlib import Path
import unittest
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="videocatalog-test-",dir="/tmp")
import app as mod

def csrf(client,path="/admin/login"):
    client.get(path)
    with client.session_transaction() as s:return s["csrf"]

class Smoke(unittest.TestCase):
    def test_end_to_end(self):
        admin=mod.app.test_client(); public=mod.app.test_client()
        self.assertEqual(public.get("/health").json,{"ok":True})
        self.assertEqual(public.get("/admin").status_code,403)
        self.assertEqual(public.post("/admin/upload").status_code,403)
        self.assertNotIn(b"/admin/login", public.get("/").data)
        token=csrf(admin)
        self.assertEqual(admin.post("/admin/login",data={"username":"admin","password":"bad","csrf":token}).status_code,401)
        self.assertEqual(admin.post("/admin/login",data={"username":"admin","password":"bad","csrf":"bad"}).status_code,403)
        pw=(mod.DATA/"admin-password.txt").read_text().strip()
        self.assertEqual(admin.post("/admin/login",data={"username":"admin","password":pw,"csrf":token}).status_code,302)
        token=csrf(admin,"/admin")
        self.assertEqual(admin.get("/admin").status_code,200)
        # Signature fixture (only verifies upload/storage/range; not a playable video).
        fixture=Path(os.environ["VIDEO_FIXTURE_PATH"]).read_bytes() if os.environ.get("VIDEO_FIXTURE_PATH") else b"\x00\x00\x00\x18ftypisom"+b"0"*128
        for i in range(1,11):
            resp=admin.post("/admin/upload",data={"csrf":token,"title":f"Ролик {i}","description":"Настройка офисных ноутбуков" if i==10 else "Обзор", "tags":"техника", "videos":(io.BytesIO(fixture),f"clip{i}.mp4")},content_type="multipart/form-data")
            self.assertEqual(resp.status_code,302)
        with mod.connect() as c:
            ids=mod.ordered(c);self.assertEqual(len(ids),10)
        admin_html=admin.get("/admin").get_data(as_text=True)
        self.assertRegex(admin_html, r'lesson-admin-actions.*?Удалить урок.*?</form></div><details>')
        self.assertEqual(admin_html.count('class="delete-form"'),10)
        catalog=public.get("/").get_data(as_text=True)
        self.assertNotIn("Удалить урок",catalog)
        self.assertLess(catalog.index('data-title="Ролик 1"'),catalog.index('data-title="Ролик 10"'))
        self.assertEqual(admin.post(f"/admin/video/{ids[-1]}/move",data={"csrf":token,"direction":"first"}).status_code,302)
        catalog=public.get("/").get_data(as_text=True)
        self.assertLess(catalog.index('data-title="Ролик 10"'),catalog.index('data-title="Ролик 1"'))
        self.assertEqual(admin.post("/admin/reorder",data={"csrf":token,"order":",".join(map(str,ids[::-1]))}).status_code,302)
        self.assertEqual(admin.post("/admin/reorder",data={"csrf":token,"order":"1,1"}).status_code,409)
        self.assertIn("Ролик 10",public.get("/",query_string={"q":"ноутбук"}).get_data(as_text=True))
        self.assertIn("Ролик 10",public.get("/",query_string={"q":"ноутбку"}).get_data(as_text=True))
        self.assertNotIn("Ролик 10",public.get("/",query_string={"q":"несуществующаяфраза"}).get_data(as_text=True))
        self.assertEqual(admin.post(f"/admin/video/{ids[-1]}/edit",data={"csrf":token,"title":"<script>alert(1)</script>","description":"Инструкция по калибровке","tags":"оборудование"}).status_code,302)
        result=public.get("/",query_string={"q":"руководство"}).get_data(as_text=True)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;",result)
        self.assertNotIn("<script>alert(1)</script>",result)
        self.assertIn("калибровке",public.get("/",query_string={"q":"калибровка"}).get_data(as_text=True))
        # Add multiple documents to just one existing lesson.
        lesson=ids[-1]; other=ids[0]
        upload_url=f"/admin/video/{lesson}/documents"
        self.assertEqual(public.post(upload_url).status_code,403)
        self.assertEqual(admin.post(upload_url,data={"csrf":"wrong"}).status_code,403)
        pdf=b"%PDF-1.4\nSynthetic lesson\n%%EOF"
        text=b"Test lesson instructions"
        import zipfile
        office=io.BytesIO()
        with zipfile.ZipFile(office,"w") as z:
            z.writestr("[Content_Types].xml","<Types/>")
            z.writestr("word/document.xml","<document/>")
        docx=office.getvalue()
        resp=admin.post(upload_url,data={"csrf":token,"documents":[(io.BytesIO(pdf),"Памятка.pdf"),(io.BytesIO(text),"Инструкция.txt"),(io.BytesIO(docx),"Руководство.docx")]},content_type="multipart/form-data")
        self.assertEqual(resp.status_code,302)
        with mod.connect() as c:
            docs=c.execute("SELECT * FROM documents WHERE video_id=? ORDER BY rowid",(lesson,)).fetchall()
            self.assertEqual(len(docs),3)
            self.assertEqual(c.execute("SELECT count(*) FROM documents WHERE video_id=?",(other,)).fetchone()[0],0)
        self.assertEqual(len(list(mod.DOCUMENTS.iterdir())),3)
        html=public.get("/").get_data(as_text=True)
        self.assertIn("Памятка.pdf",html)
        self.assertIn("Материалы к уроку",html)
        self.assertIn("Руководство.docx",public.get("/",query_string={"q":"калибровка","partial":"1"}).get_data(as_text=True))
        self.assertIn("Добавить документы",admin.get("/admin").get_data(as_text=True))
        for row,expected in zip(docs,(pdf,text,docx)):
            dl=f"/video/{lesson}/documents/{row['id']}"
            result=public.get(dl)
            self.assertEqual(result.status_code,200);self.assertEqual(result.data,expected)
            self.assertTrue(result.headers["Content-Disposition"].startswith("attachment"))
            self.assertEqual(result.mimetype,"application/octet-stream")
            self.assertEqual(public.get(f"/video/{other}/documents/{row['id']}").status_code,404)
        self.assertEqual(admin.post(upload_url,data={"csrf":token,"documents":[(io.BytesIO(b"<html>not a PDF</html>"),"wrong.pdf"),(io.BytesIO(b"executable"),"evil.exe"),(io.BytesIO(b"PKfake"),"bad.docx")]},content_type="multipart/form-data").status_code,302)
        self.assertEqual(len(list(mod.DOCUMENTS.iterdir())),3)
        to_delete=docs[0];del_url=f"/admin/video/{lesson}/documents/{to_delete['id']}/delete"
        self.assertEqual(public.post(del_url).status_code,403)
        self.assertEqual(admin.post(f"/admin/video/{other}/documents/{to_delete['id']}/delete",data={"csrf":token}).status_code,404)
        self.assertEqual(admin.post(del_url,data={"csrf":token}).status_code,302)
        self.assertEqual(public.get(f"/video/{lesson}/documents/{to_delete['id']}").status_code,404)
        self.assertEqual(len(list(mod.DOCUMENTS.iterdir())),2)
        mod.init() # Existing data and attachments survive schema init/restart.
        with mod.connect() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM documents").fetchone()[0],2)
        streamed=public.get(f"/video/{ids[-1]}",headers={"Range":"bytes=0-9"})
        self.assertEqual(streamed.status_code,206);self.assertEqual(streamed.data,fixture[:10])
        full=public.get(f"/video/{ids[-1]}");self.assertEqual(full.data,fixture)
        if os.environ.get("VIDEO_FIXTURE_PATH"):
            import subprocess, imageio_ffmpeg
            dest=mod.DATA/"roundtrip.mp4";dest.write_bytes(full.data)
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-loglevel","error","-i",str(dest),"-f","null","-"],check=True)
            print("Real MP4 upload, HTTP retrieval and decode: OK")
        self.assertEqual(public.post(f"/admin/video/{ids[-1]}/delete",data={"csrf":token}).status_code,403)
        bogus=admin.post("/admin/upload",data={"csrf":token,"videos":(io.BytesIO(b"<html>not video</html>"),"evil.mp4")},content_type="multipart/form-data")
        self.assertEqual(bogus.status_code,302)
        with mod.connect() as c:self.assertEqual(c.execute("select count(*) from videos").fetchone()[0],10)
        self.assertEqual(admin.post(f"/admin/video/{ids[-1]}/delete",data={"csrf":token}).status_code,302)
        self.assertEqual(public.get(f"/video/{ids[-1]}").status_code,404)
        self.assertEqual(len(list(mod.DOCUMENTS.iterdir())),0)
        with mod.connect() as c:self.assertEqual(c.execute("select count(*) from documents").fetchone()[0],0)
        self.assertEqual(admin.post("/admin/logout",data={"csrf":token}).status_code,302)
        self.assertEqual(admin.get("/admin").status_code,403)
        with mod.connect() as c:self.assertEqual(c.execute("select count(*) from videos").fetchone()[0],9)
        self.assertEqual(len(list(mod.MEDIA.iterdir())),9)
if __name__=="__main__":unittest.main()

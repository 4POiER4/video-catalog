import os, io, base64, tempfile, zipfile, time
os.environ["DATA_DIR"]=tempfile.mkdtemp(prefix="office-quick-test-",dir="/tmp")
import app as mod

W="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
A="http://schemas.openxmlformats.org/drawingml/2006/main"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS="http://schemas.openxmlformats.org/package/2006/relationships"
png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=")
def pack(parts):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml","<Types/>")
        for name,content in parts.items():z.writestr(name,content)
    return b.getvalue()
doc=pack({"word/document.xml":f'<w:document xmlns:w="{W}" xmlns:a="{A}" xmlns:r="{R}"><w:body><w:p><w:r><w:t>Регистрация записки &lt;script&gt;</w:t></w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Проверка</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>',
          "word/_rels/document.xml.rels":f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Target="media/image1.png"/><Relationship Id="external" TargetMode="External" Target="https://invalid.invalid/pic.png"/></Relationships>',
          "word/media/image1.png":png})
xlsx=pack({"xl/workbook.xml":f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets><sheet name="Данные" r:id="rId1"/></sheets></workbook>',
           "xl/_rels/workbook.xml.rels":f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
           "xl/sharedStrings.xml":f'<sst xmlns="{S}"><si><t>Таблица</t></si></sst>',
           "xl/worksheets/sheet1.xml":f'<worksheet xmlns="{S}"><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="C1"><v>42</v></c></row></sheetData></worksheet>'})
ppt=pack({"ppt/presentation.xml":"<presentation/>","ppt/slides/slide1.xml":f'<sld xmlns:a="{A}"><a:p><a:r><a:t>Слайд с инструкцией</a:t></a:r></a:p></sld>'})
admin=mod.app.test_client();public=mod.app.test_client()
admin.get("/admin/login")
with admin.session_transaction() as s:csrf=s["csrf"]
assert admin.post("/admin/login",data={"username":"admin","password":(mod.DATA/"admin-password.txt").read_text().strip(),"csrf":csrf}).status_code==302
admin.get("/admin")
with admin.session_transaction() as s:csrf=s["csrf"]
for n in (1,2):
    video=io.BytesIO(bytes.fromhex("000000186674797069736f6d")+b"0"*128)
    assert admin.post("/admin/upload",data={"csrf":csrf,"videos":(video,f"lesson{n}.mp4")},content_type="multipart/form-data").status_code==302
with mod.connect() as c:lesson,other=[r[0] for r in c.execute("SELECT id FROM videos ORDER BY id")]
assert admin.post(f"/admin/video/{lesson}/documents",data={"csrf":csrf,"documents":[(io.BytesIO(doc),"Памятка.docx"),(io.BytesIO(xlsx),"Лист.xlsx"),(io.BytesIO(ppt),"Презентация.pptx")]},content_type="multipart/form-data").status_code==302
with mod.connect() as c: rows=c.execute("SELECT * FROM documents WHERE video_id=? ORDER BY rowid",(lesson,)).fetchall()
assert len(rows)==3
for row,needle,original in zip(rows,("Регистрация записки","Таблица","Слайд с инструкцией"),(doc,xlsx,ppt)):
    url=f"/video/{lesson}/documents/{row['id']}/preview"
    started=time.monotonic();response=public.get(url);elapsed=time.monotonic()-started
    page=response.get_data(as_text=True)
    assert response.status_code==200 and needle in page and "Быстрый предпросмотр" in page and elapsed<2
    assert "Подготавливаем просмотр" not in page
    assert public.get(url.replace(f"/video/{lesson}/",f"/video/{other}/")).status_code==404
    assert public.get(url.removesuffix("/preview")).data==original
    assert "конвертер не запущен" in public.get(url+"/full").get_data(as_text=True)
    print(row["original_name"], round(elapsed*1000), "ms",flush=True)
d=rows[0];url=f"/video/{lesson}/documents/{d['id']}/preview"
page=public.get(url).get_data(as_text=True);assert "&lt;script&gt;" in page and "<script>" not in page
assert "Проверка" in page and "word/media/image1.png" in page
image_url=url+"-image"
response=public.get(image_url,query_string={"member":"word/media/image1.png"})
assert response.mimetype=="image/png" and response.data==png
assert public.get(image_url,query_string={"member":"word/document.xml"}).status_code==404
assert public.get(image_url.replace(f"/video/{lesson}/",f"/video/{other}/"),query_string={"member":"word/media/image1.png"}).status_code==404
assert not list(mod.PREVIEWS.glob("*.request"))
print("Quick preview without converter: all tests passed")

"""Bounded read-only Office previews; no network, executable content or conversion."""
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET

XML_LIMIT=8*1024**2
IMAGE_LIMIT=12*1024**2
W="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A="{http://schemas.openxmlformats.org/drawingml/2006/main}"
S="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
T="{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
O="{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TB="{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
DRAW="{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
XLINK="{http://www.w3.org/1999/xlink}"
QUICK_EXT={".docx",".xlsx",".pptx",".odt",".ods",".odp"}

class PreviewError(ValueError): pass

def bounded(z,name,maximum):
    info=z.getinfo(name)
    if info.file_size>maximum: raise PreviewError("Часть документа слишком большая для быстрого просмотра.")
    with z.open(info) as f:
        data=f.read(maximum+1)
    if len(data)>maximum: raise PreviewError("Часть документа слишком большая.")
    return data

def xml(z,name):
    data=bounded(z,name,XML_LIMIT)
    if b"\x00" in data or b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise PreviewError("Неподдерживаемый XML.")
    return ET.fromstring(data)

def rels(z,part):
    directory,base=posixpath.split(part)
    try: root=xml(z,posixpath.join(directory,"_rels",base+".rels"))
    except KeyError:return {}
    targets={}
    for rel in root:
        if rel.get("TargetMode","").lower()=="external":continue
        target=rel.get("Target","")
        if not target or "\\" in target or ":" in target:continue
        path=posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(directory,target))
        targets[rel.get("Id","")]=path
    return targets

def image_type(member):
    if not re.fullmatch(r"(?:word/media|ppt/media|Pictures)/[A-Za-z0-9._ -]+[.](?:png|jpe?g|gif|webp)",member,re.I):return None
    ext=member.rsplit(".",1)[-1].lower()
    return {"png":"image/png","jpg":"image/jpeg","jpeg":"image/jpeg","gif":"image/gif","webp":"image/webp"}[ext]

def valid_image(data,mime):
    return ((mime=="image/png" and data.startswith(b"\x89PNG\r\n\x1a\n")) or
            (mime=="image/jpeg" and data.startswith(b"\xff\xd8\xff")) or
            (mime=="image/gif" and data.startswith((b"GIF87a",b"GIF89a"))) or
            (mime=="image/webp" and data[:4]==b"RIFF" and data[8:12]==b"WEBP"))

def load_image(path,member):
    mime=image_type(member)
    if not mime:raise PreviewError("Недопустимое изображение.")
    with zipfile.ZipFile(path) as z:data=bounded(z,member,IMAGE_LIMIT)
    if not valid_image(data,mime):raise PreviewError("Недопустимое изображение.")
    return data,mime

def text_nodes(element,tag):return "".join(t.text or "" for t in element.iter(tag))[:8000]
def text_block(value):return {"kind":"text","text":value}
def heading(value):return {"kind":"heading","text":value[:500]}
def image_block(member):
    return {"kind":"image","member":member} if image_type(member) else None

def word(z):
    part="word/document.xml"
    root=xml(z,part);target=rels(z,part)
    body=root.find(W+"body")
    if body is None:raise PreviewError("Текст не найден.")
    blocks=[]
    for node in list(body)[:250]:
        if node.tag==W+"p":
            value=text_nodes(node,W+"t")
            if value.strip():blocks.append(text_block(value))
        elif node.tag==W+"tbl":
            rows=[]
            for row in node.findall(W+"tr")[:40]:
                rows.append([text_nodes(cell,W+"t")[:500] for cell in row.findall(W+"tc")[:20]])
            if rows:blocks.append({"kind":"table","rows":rows})
        for img in node.iter(A+"blip"):
            item=image_block(target.get(img.get(R+"embed",""),""))
            if item and sum(b["kind"]=="image" for b in blocks)<40:blocks.append(item)
        if len(blocks)>=250:break
    return blocks

def column(ref):
    chars=re.match(r"([A-Z]+)",ref or "")
    if not chars:return None
    value=0
    for ch in chars.group(1):value=value*26+ord(ch)-64
    return value-1

def workbook(z):
    book=xml(z,"xl/workbook.xml")
    relation=rels(z,"xl/workbook.xml")
    shared=[]
    try:shared=[text_nodes(entry,S+"t")[:500] for entry in xml(z,"xl/sharedStrings.xml").findall(S+"si")[:100000]]
    except KeyError:pass
    blocks=[]
    for sheet in list(book.iter(S+"sheet"))[:5]:
        part=relation.get(sheet.get(R+"id",""),"")
        if not re.fullmatch(r"xl/worksheets/[^/]+\.xml",part):continue
        blocks.append(heading(sheet.get("name","Лист")))
        root=xml(z,part);rows=[]
        for row in list(root.iter(S+"row"))[:60]:
            cells=[""]*20;last=-1
            for c in row.findall(S+"c"):
                pos=column(c.get("r"))
                if pos is None:pos=last+1
                if not 0<=pos<20:continue
                value=c.findtext(S+"v","")
                if c.get("t")=="s":
                    try:
                        idx=int(value);value=shared[idx] if 0<=idx<len(shared) else ""
                    except ValueError:value=""
                elif c.get("t")=="inlineStr":value=text_nodes(c,S+"t")
                elif not value and c.find(S+"f") is not None:value="="+c.findtext(S+"f","")
                cells[pos]=value[:500];last=max(last,pos)
            if last>=0:rows.append(cells[:last+1])
        if rows:blocks.append({"kind":"table","rows":rows})
    return blocks

def slides(z):
    names=sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide[0-9]+\.xml",n)),
                 key=lambda n:int(re.search(r"slide([0-9]+)",n).group(1)))
    blocks=[]
    for n,part in enumerate(names[:10],1):
        root=xml(z,part);relation=rels(z,part);blocks.append(heading(f"Слайд {n}"))
        for paragraph in list(root.iter(A+"p"))[:60]:
            value=text_nodes(paragraph,A+"t")
            if value.strip():blocks.append(text_block(value))
        for img in list(root.iter(A+"blip"))[:10]:
            item=image_block(relation.get(img.get(R+"embed",""),""))
            if item and sum(b["kind"]=="image" for b in blocks)<40:blocks.append(item)
    return blocks

def odf(z,ext):
    root=xml(z,"content.xml");blocks=[]
    if ext==".ods":
        for table in list(root.iter(TB+"table"))[:5]:
            blocks.append(heading(table.get(TB+"name","Лист")))
            rows=[]
            for row in list(table.iter(TB+"table-row"))[:60]:
                values=[]
                for cell in row.findall(TB+"table-cell"):
                    value=" ".join("".join(p.itertext()) for p in cell.iter(T+"p"))[:500]
                    try: repeat=max(1,min(20,int(cell.get(TB+"number-columns-repeated","1"))))
                    except ValueError:repeat=1
                    values.extend([value]*repeat)
                    if len(values)>=20:break
                if values:rows.append(values[:20])
            if rows:blocks.append({"kind":"table","rows":rows})
    else:
        for node in root.iter():
            if node.tag in (T+"p",T+"h"):
                value="".join(node.itertext())[:8000]
                if value.strip():blocks.append(text_block(value))
            elif node.tag==DRAW+"image":
                item=image_block(node.get(XLINK+"href",""))
                if item and sum(b["kind"]=="image" for b in blocks)<40:blocks.append(item)
            if len(blocks)>=250:break
    return blocks

def extract(path,ext):
    try:
        with zipfile.ZipFile(path) as z:
            if len(z.infolist())>10000:raise PreviewError("Слишком много частей документа.")
            blocks=word(z) if ext==".docx" else workbook(z) if ext==".xlsx" else slides(z) if ext==".pptx" else odf(z,ext)
        return blocks[:250]
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile,KeyError,ET.ParseError,NotImplementedError) as e:
        if isinstance(e,PreviewError):raise
        raise PreviewError("Не удалось прочитать структуру документа.") from e

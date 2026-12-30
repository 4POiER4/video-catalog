"use strict";
document.addEventListener("DOMContentLoaded", () => {
  const search=document.querySelector("#search-form"), input=document.querySelector("#q"), results=document.querySelector("#results");
  if(search&&input&&results){
    let timer, controller;
    const run=async()=>{
      if(controller)controller.abort();
      controller=new AbortController();
      const p=new URLSearchParams({q:input.value,partial:"1"});
      try {
        const response=await fetch("/?"+p,{signal:controller.signal});
        if(!response.ok)throw Error();
        results.innerHTML=await response.text();
        const dest=input.value?"/?"+new URLSearchParams({q:input.value}):"/";
        history.replaceState(null,"",dest);
      } catch(e){if(e.name!=="AbortError"){}}
    };
    input.addEventListener("input",()=>{clearTimeout(timer);timer=setTimeout(run,220);});
    search.addEventListener("submit",e=>{e.preventDefault();clearTimeout(timer);run();});
  }
  const dialog=document.querySelector("#player"), video=document.querySelector("#player-video");
  if(dialog&&video){
    document.addEventListener("click",e=>{
      const b=e.target.closest("[data-video]");
      if(!b)return;
      document.querySelector("#player-title").textContent=b.dataset.title;
      document.querySelector("#player-desc").textContent=b.dataset.desc;
      document.querySelector("#open-video").href=b.dataset.video;
      const materials=b.closest(".card")?.querySelector(".lesson-docs");
      const playerDocs=document.querySelector("#player-docs");
      playerDocs.replaceChildren(...(materials?[materials.cloneNode(true)]:[]));
      video.src=b.dataset.video; dialog.showModal();video.play().catch(()=>{});
    });
    document.querySelector("#close-player").addEventListener("click",()=>dialog.close());
    dialog.addEventListener("close",()=>{video.pause();video.removeAttribute("src");video.load();});
    dialog.addEventListener("click",e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();}});
  }
  const files=document.querySelector("#videos"), fileText=document.querySelector("#selected-files");
  if(files&&fileText){
    files.addEventListener("change",()=>{fileText.textContent=files.files.length?Array.from(files.files).map(f=>f.name).join(" · "):"Файлы не выбраны";});
    const drop=files.closest(".drop-area");
    ["dragenter","dragover"].forEach(event=>drop.addEventListener(event,e=>{e.preventDefault();drop.classList.add("dragover");}));
    ["dragleave","drop"].forEach(event=>drop.addEventListener(event,e=>{e.preventDefault();drop.classList.remove("dragover");}));
    drop.addEventListener("drop",e=>{files.files=e.dataTransfer.files;files.dispatchEvent(new Event("change"));});
  }
  const upload=document.querySelector("#upload-form");
  if(upload)upload.addEventListener("submit",()=>{document.querySelector("#upload-button").disabled=true;document.querySelector("#upload-status").textContent="Загрузка… не закрывайте страницу.";});
  document.querySelectorAll(".delete-form").forEach(f=>f.addEventListener("submit",e=>{
    if(!confirm("Удалить урок «"+f.dataset.title+"»?\nБудут удалены видео и прикреплённые документы ("+f.dataset.docCount+"). Восстановление невозможно.")){e.preventDefault();return;}
    f.querySelector("button").disabled=true;
  }));
  document.querySelectorAll(".delete-document-form").forEach(f=>f.addEventListener("submit",e=>{if(!confirm("Удалить этот документ?"))e.preventDefault();}));
  document.querySelectorAll(".attachment-upload").forEach(f=>f.addEventListener("submit",()=>{const b=f.querySelector("button");b.disabled=true;b.textContent="Загрузка…";}));
  if(location.hash.startsWith("#v")){const row=document.getElementById(location.hash.slice(1));if(row){const details=row.querySelector(".manage-docs");if(details)details.open=true;}}
  const list=document.querySelector("#sortable"), order=document.querySelector("#order");
  if(list&&order){
    let dragged;
    const refresh=()=>{const rows=Array.from(list.querySelectorAll(".manage-row"));order.value=rows.map(r=>r.dataset.id).join(",");rows.forEach((r,i)=>r.querySelector(".order-number").textContent=i+1);};
    list.addEventListener("dragstart",e=>{if(!e.target.matches(".grip"))return;dragged=e.target.closest(".manage-row");dragged.classList.add("dragging");e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("text/plain",dragged.dataset.id);});
    list.addEventListener("dragover",e=>{if(!dragged)return;e.preventDefault();const row=e.target.closest(".manage-row");if(!row||row===dragged)return;const box=row.getBoundingClientRect();list.insertBefore(dragged,e.clientY<box.top+box.height/2?row:row.nextElementSibling);refresh();});
    list.addEventListener("drop",e=>{if(dragged)e.preventDefault();refresh();});
    list.addEventListener("dragend",()=>{if(dragged)dragged.classList.remove("dragging");dragged=null;refresh();});
  }
});

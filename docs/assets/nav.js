// Menú lateral común de la documentación.
// Para agregar una página nueva: créala en docs/ y añádela a NAV (rutas relativas a docs/).
const NAV = [
  { titulo: "Inicio", href: "index.html" },
  { titulo: "1. Requisitos", items: [
    { titulo: "Funcionales", href: "01-requisitos/funcionales.html" },
    { titulo: "No funcionales", href: "01-requisitos/no-funcionales.html" },
  ]},
  { titulo: "2. Casos de uso", items: [
    { titulo: "Diagrama de casos de uso", href: "02-casos-de-uso/diagrama.html" },
  ]},
  { titulo: "3. Arquitectura", items: [
    { titulo: "Vista general", href: "03-arquitectura/vista-general.html" },
  ]},
  { titulo: "4. Secuencias", items: [
    { titulo: "Emisión", href: "04-secuencias/emision.html" },
    { titulo: "Reintentos y consulta", href: "04-secuencias/reintentos-y-consulta.html" },
    { titulo: "Contingencia", href: "04-secuencias/contingencia.html" },
    { titulo: "Invalidación", href: "04-secuencias/invalidacion.html" },
  ]},
  { titulo: "5. Configuración de ERPNext", items: [
    { titulo: "Introducción", href: "05-configuracion-erpnext/index.html" },
    { titulo: "Instalación y conexión", href: "05-configuracion-erpnext/instalacion.html" },
    { titulo: "Datos requeridos", href: "05-configuracion-erpnext/datos-requeridos.html" },
    { titulo: "Uso diario", href: "05-configuracion-erpnext/uso.html" },
  ]},
  { titulo: "6. Trazabilidad", items: [
    { titulo: "Matriz de trazabilidad", href: "trazabilidad.html" },
  ]},
];

(function () {
  const base = new URL("..", document.currentScript.src); // carpeta docs/
  const actual = location.href.split("#")[0].split("?")[0].replace(/\/$/, "/index.html");

  // Estado colapsado del panel (escritorio), recordado entre páginas.
  const CLAVE = "docs-menu-colapsado";
  function leerColapsado() { try { return localStorage.getItem(CLAVE) === "1"; } catch (e) { return false; } }
  function guardarColapsado(v) { try { localStorage.setItem(CLAVE, v ? "1" : "0"); } catch (e) {} }
  // Se aplica antes de pintar la página para que no parpadee.
  if (leerColapsado()) document.documentElement.classList.add("menu-colapsado");

  function lista(items) {
    const ul = document.createElement("ul");
    for (const it of items) {
      const li = document.createElement("li");
      if (it.href) {
        const a = document.createElement("a");
        a.href = new URL(it.href, base).href;
        a.textContent = it.titulo;
        if (a.href === actual) { a.className = "actual"; a.setAttribute("aria-current", "page"); }
        li.appendChild(a);
      } else {
        const s = document.createElement("span");
        s.className = "grupo";
        s.textContent = it.titulo;
        li.appendChild(s);
      }
      if (it.items) li.appendChild(lista(it.items));
      ul.appendChild(li);
    }
    return ul;
  }

  function montar() {
    const inicio = new URL("index.html", base).href;
    const logo = new URL("assets/logo-sc.svg", base).href;

    const nav = document.createElement("nav");
    nav.className = "side";
    nav.setAttribute("aria-label", "Documentación");
    nav.innerHTML =
      '<div class="side-top">' +
        '<a class="marca" href="' + inicio + '" aria-label="Santa Clarita Digital Labs · Inicio">' +
          '<img src="' + logo + '" alt="">' +
          '<span class="wordmark"><span class="w1">Santa Clarita</span><span class="w2">Digital Labs</span></span>' +
        '</a>' +
        '<button class="colapsar" type="button" aria-controls="side-links">' +
          '<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path d="M12.5 5 7.5 10l5 5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>' +
        '</button>' +
        '<button class="menu-toggle" type="button" aria-expanded="false" aria-controls="side-links">Menú</button>' +
      '</div>' +
      '<p class="side-proyecto">Documentación DTE<span>erpnext_dte_sv</span></p>';
    const cont = document.createElement("div");
    cont.className = "side-links";
    cont.id = "side-links";
    cont.appendChild(lista(NAV));
    nav.appendChild(cont);

    const btn = nav.querySelector(".menu-toggle");
    btn.addEventListener("click", function () {
      const abierto = nav.classList.toggle("abierto");
      btn.setAttribute("aria-expanded", String(abierto));
      btn.textContent = abierto ? "Cerrar" : "Menú";
    });

    const col = nav.querySelector(".colapsar");
    function pintarColapsar() {
      const c = document.documentElement.classList.contains("menu-colapsado");
      const texto = c ? "Expandir menú" : "Colapsar menú";
      col.setAttribute("aria-label", texto);
      col.title = texto;
      col.setAttribute("aria-expanded", String(!c));
    }
    col.addEventListener("click", function () {
      const c = document.documentElement.classList.toggle("menu-colapsado");
      guardarColapsado(c);
      pintarColapsar();
    });
    pintarColapsar();

    if (!document.querySelector('link[rel="icon"]')) {
      const ico = document.createElement("link");
      ico.rel = "icon"; ico.href = logo;
      document.head.appendChild(ico);
    }
    document.body.classList.add("con-menu");
    document.body.insertBefore(nav, document.querySelector("main"));
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", montar);
  else montar();
})();

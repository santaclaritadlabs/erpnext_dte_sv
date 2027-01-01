// Menú lateral común de la documentación.
// Para agregar una página nueva: créala en docs/ y añádela a NAV (rutas relativas a docs/).
const NAV = [
  { titulo: "Inicio", href: "index.html" },
  { titulo: "Límites del conector", href: "limites.html" },
  { titulo: "1. Requisitos", items: [
    { titulo: "Funcionales", href: "01-requisitos/funcionales.html" },
    { titulo: "No funcionales", href: "01-requisitos/no-funcionales.html" },
  ]},
  { titulo: "2. Casos de uso", items: [
    { titulo: "Diagrama de casos de uso", href: "02-casos-de-uso/diagrama.html" },
  ]},
  { titulo: "3. Arquitectura", items: [
    { titulo: "Vista general", href: "03-arquitectura/vista-general.html" },
    { titulo: "Modelo de datos", href: "03-arquitectura/modelo-de-datos.html" },
  ]},
  { titulo: "4. Secuencias", items: [
    { titulo: "Estados del DTE", href: "04-secuencias/estados.html" },
    { titulo: "Emisión", href: "04-secuencias/emision.html" },
    { titulo: "Reintentos y consulta", href: "04-secuencias/reintentos-y-consulta.html" },
    { titulo: "Contingencia", href: "04-secuencias/contingencia.html" },
    { titulo: "Invalidación", href: "04-secuencias/invalidacion.html" },
  ]},
  { titulo: "5. Configuración de ERPNext", items: [
    { titulo: "Introducción", href: "05-configuracion-erpnext/index.html" },
    { titulo: "Instalación y conexión", href: "05-configuracion-erpnext/instalacion.html" },
    { titulo: "Credenciales del MH", href: "05-configuracion-erpnext/credenciales-mh.html" },
    { titulo: "Datos requeridos", href: "05-configuracion-erpnext/datos-requeridos.html" },
    { titulo: "Uso diario", href: "05-configuracion-erpnext/uso.html" },
  ]},
  { titulo: "6. Trazabilidad", items: [
    { titulo: "Matriz de trazabilidad", href: "trazabilidad.html" },
  ]},
  { titulo: "7. Especificaciones", items: [
    { titulo: "Pruebas en el ambiente del MH", href: "specs/pruebas-ambiente-mh.html" },
    { titulo: "App y configuración del emisor", href: "specs/app-y-configuracion.html" },
    { titulo: "Firma y autenticación", href: "specs/firma-y-autenticacion.html" },
    { titulo: "Factura de punta a punta", href: "specs/factura-punta-a-punta.html" },
    { titulo: "Maqueta de la representación gráfica", href: "specs/maqueta-representacion-grafica.html" },
    { titulo: "Reintentos y contingencia", href: "specs/reintentos-y-contingencia.html" },
    { titulo: "Invalidación", href: "specs/invalidacion.html" },
    { titulo: "Maqueta del Evento de Invalidación", href: "specs/maqueta-invalidacion.html" },
    { titulo: "Crédito fiscal, notas y retorno", href: "specs/credito-fiscal-notas-y-retorno.html" },
    { titulo: "Maqueta del crédito fiscal, notas y retorno", href: "specs/maqueta-credito-fiscal-notas-retorno.html" },
    { titulo: "Factura de exportación", href: "specs/factura-exportacion.html" },
    { titulo: "Maqueta de la factura de exportación", href: "specs/maqueta-factura-exportacion.html" },
    { titulo: "Compras: sujeto excluido y retención", href: "specs/sujeto-excluido-y-retencion.html" },
    { titulo: "Maqueta de la FSEE, su retorno y el CRE", href: "specs/maqueta-sujeto-excluido-y-retencion.html" },
    { titulo: "Nota de remisión", href: "specs/nota-de-remision.html" },
    { titulo: "Maqueta de la nota de remisión", href: "specs/maqueta-nota-de-remision.html" },
    { titulo: "Terceros y liquidaciones", href: "specs/terceros-y-liquidaciones.html" },
    { titulo: "Maqueta del comprobante de liquidación", href: "specs/maqueta-liquidaciones.html" },
    { titulo: "Comprobante de donación", href: "specs/comprobante-donacion.html" },
    { titulo: "Maqueta del comprobante de donación", href: "specs/maqueta-comprobante-donacion.html" },
    { titulo: "Retención de renta", href: "specs/retencion-renta.html" },
    { titulo: "Maqueta de la constancia de retención de renta", href: "specs/maqueta-constancia-retencion-renta.html" },
    { titulo: "Administración DTE", href: "specs/administracion-dte.html" },
    { titulo: "Maqueta de Administración DTE", href: "specs/maqueta-administracion-dte.html" },
    { titulo: "Uso con agentes de IA", href: "specs/agentes-de-ia.html" },
    { titulo: "Propina y turismo", href: "specs/propina-y-turismo.html" },
    { titulo: "Respaldo de los DTE", href: "specs/respaldo-de-los-dte.html" },
    { titulo: "Un ambiente por sitio y copia sin datos", href: "specs/un-ambiente-por-sitio.html" },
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

  // Tema: "auto" sigue al navegador; "light" o "dark" lo fijan. Se recuerda entre páginas
  // y se aplica antes de pintar (data-theme en <html>, ver assets/tema-oscuro.css).
  const CLAVE_TEMA = "docs-tema";
  const TEMAS = ["auto", "light", "dark"];
  const ICONOS = {
    auto: '<circle cx="10" cy="10" r="6.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 3.5a6.5 6.5 0 0 1 0 13z" fill="currentColor"/>',
    light: '<circle cx="10" cy="10" r="3.4" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 2v2.2M10 15.8V18M2 10h2.2M15.8 10H18M4.3 4.3l1.6 1.6M14.1 14.1l1.6 1.6M4.3 15.7l1.6-1.6M14.1 5.9l1.6-1.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>',
    dark: '<path d="M16 12.3A6.6 6.6 0 0 1 7.7 4a6.6 6.6 0 1 0 8.3 8.3z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/>',
  };
  const NOMBRES = { auto: "Tema: automático (según el navegador)", light: "Tema: claro", dark: "Tema: oscuro" };
  function leerTema() { try { const t = localStorage.getItem(CLAVE_TEMA); return TEMAS.includes(t) ? t : "auto"; } catch (e) { return "auto"; } }
  function aplicarTema(t) {
    if (t === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", t);
  }
  aplicarTema(leerTema());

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
        '<button class="tema" type="button"></button>' +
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

    const tema = nav.querySelector(".tema");
    function pintarTema() {
      const t = leerTema();
      const siguiente = TEMAS[(TEMAS.indexOf(t) + 1) % TEMAS.length];
      tema.innerHTML = '<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">' + ICONOS[t] + '</svg>';
      tema.title = NOMBRES[t] + ". Clic para cambiar a " + NOMBRES[siguiente].replace("Tema: ", "") + ".";
      tema.setAttribute("aria-label", tema.title);
    }
    tema.addEventListener("click", function () {
      const t = TEMAS[(TEMAS.indexOf(leerTema()) + 1) % TEMAS.length];
      try { localStorage.setItem(CLAVE_TEMA, t); } catch (e) {}
      aplicarTema(t);
      pintarTema();
    });
    // Otra pestaña cambió el tema.
    window.addEventListener("storage", function (e) { if (e.key === CLAVE_TEMA) { aplicarTema(leerTema()); pintarTema(); } });
    pintarTema();
    });
    pintarColapsar();

    const tema = nav.querySelector(".tema");
    function pintarTema() {
      const t = leerTema();
      const siguiente = TEMAS[(TEMAS.indexOf(t) + 1) % TEMAS.length];
      tema.innerHTML = '<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">' + ICONOS[t] + '</svg>';
      tema.title = NOMBRES[t] + ". Clic para cambiar a " + NOMBRES[siguiente].replace("Tema: ", "") + ".";
      tema.setAttribute("aria-label", tema.title);
    }
    tema.addEventListener("click", function () {
      const t = TEMAS[(TEMAS.indexOf(leerTema()) + 1) % TEMAS.length];
      try { localStorage.setItem(CLAVE_TEMA, t); } catch (e) {}
      aplicarTema(t);
      pintarTema();
    });
    // Otra pestaña cambió el tema.
    window.addEventListener("storage", function (e) { if (e.key === CLAVE_TEMA) { aplicarTema(leerTema()); pintarTema(); } });
    pintarTema();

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

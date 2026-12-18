// Diagramas Mermaid de la documentación, con colores para tema claro y oscuro.
// Uso: <script type="module" src="../assets/mermaid.js"></script> y bloques <pre class="mermaid">.
// Se vuelven a dibujar cuando cambia el tema del navegador o el botón de tema del menú.
import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";

const claro = {
  primaryColor: "#E8F5F1", primaryBorderColor: "#0F6E56", primaryTextColor: "#121C19", lineColor: "#4A5A55",
  clusterBkg: "#F4F7F6", clusterBorder: "#D4DDDA", titleColor: "#121C19", edgeLabelBackground: "#FFFFFF",
  actorBkg: "#E8F5F1", actorBorder: "#0F6E56", actorTextColor: "#121C19", signalColor: "#4A5A55", signalTextColor: "#121C19",
  noteBkgColor: "#FBF0DF", noteBorderColor: "#A04907", noteTextColor: "#121C19", labelBoxBkgColor: "#E8F5F1", labelTextColor: "#121C19",
  attributeBackgroundColorOdd: "#FFFFFF", attributeBackgroundColorEven: "#F4F7F6",
};
const oscuro = {
  primaryColor: "#11302A", primaryBorderColor: "#3FB28C", primaryTextColor: "#E8EEEC", lineColor: "#98A7A2",
  clusterBkg: "#1A2622", clusterBorder: "#3A4A44", titleColor: "#E8EEEC", edgeLabelBackground: "#15201D",
  actorBkg: "#11302A", actorBorder: "#3FB28C", actorTextColor: "#E8EEEC", signalColor: "#98A7A2", signalTextColor: "#E8EEEC",
  noteBkgColor: "#3A2A12", noteBorderColor: "#E0A458", noteTextColor: "#E8EEEC", labelBoxBkgColor: "#11302A", labelTextColor: "#E8EEEC",
  attributeBackgroundColorOdd: "#15201D", attributeBackgroundColorEven: "#1A2622",
};

const raiz = document.documentElement;
const consulta = matchMedia("(prefers-color-scheme: dark)");
const esOscuro = () => (raiz.dataset.theme ? raiz.dataset.theme === "dark" : consulta.matches);
const bloques = [...document.querySelectorAll("pre.mermaid")].map((el) => [el, el.innerHTML]);
let actual = null;

async function dibujar() {
  const o = esOscuro();
  if (o === actual) return;
  actual = o;
  mermaid.initialize({ startOnLoad: false, securityLevel: "antiscript", theme: "base", themeVariables: { fontFamily: "DM Sans, sans-serif", ...(o ? oscuro : claro) } });
  for (const [el, src] of bloques) { el.removeAttribute("data-processed"); el.innerHTML = src; }
  await document.fonts.ready; // medir el texto con la fuente final, no con la de respaldo
  await mermaid.run({ nodes: bloques.map(([el]) => el) });
  // Un diagrama dibujado a tamaño natural no se encoge por debajo de ese tamaño: si no cabe, se desplaza.
  for (const [el] of bloques) {
    const svg = el.querySelector("svg");
    if (svg && svg.getAttribute("width")) svg.style.minWidth = svg.getAttribute("width") + "px";
  }
}

dibujar();
consulta.addEventListener("change", dibujar);
new MutationObserver(dibujar).observe(raiz, { attributes: true, attributeFilter: ["data-theme"] });

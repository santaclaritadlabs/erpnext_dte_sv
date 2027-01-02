// Lo que comparten «Inicio» y «Por atender». Qué se atiende, cuándo vence y con qué botón lo decide el servidor.
frappe.provide("erpnext_dte_sv.asuntos");

(() => {
	const e = frappe.utils.escape_html;
	const RECORDADA = "dte_empresa";

	function abrir(a) {
		if (a.registrar) registrar(a.nombre);
		else if (a.nombre) frappe.set_route("Form", a.tipo, a.nombre);
		else frappe.new_doc(a.tipo, a.valores);
	}

	// El documento de un DTE recuperado, sin guardar. Una devolución ya trae los datos de su factura; en los demás, los pone elegir a la persona.
	async function registrar(nombre) {
		const doc = await frappe.xcall("erpnext_dte_sv.recuperacion.registrar", { nombre }, "GET", { freeze: true });
		doc.__run_link_triggers = !doc.return_against;
		frappe.model.sync(doc);
		frappe.set_route("Form", doc.doctype, doc.name);
	}

	function fila(a, orden) {
		const quien = [a.persona, a.nombre].filter(Boolean).map(e).join(" · ");
		const $fila = $(`<div class="d-flex flex-wrap align-items-center py-3 ${orden ? "border-top" : ""}" style="gap: var(--margin-sm)">
			<div style="width: 170px"><span class="indicator-pill ${a.color}" title="${e(a.vence || "")}">${e(a.cuando)}</span></div>
			<div style="flex: 1 1 260px; min-width: 0; overflow-wrap: anywhere">
				<div class="text-color">${e(a.problema)}</div><div class="text-muted small">${quien}</div></div>
			<button type="button" class="btn btn-default btn-sm">${e(a.accion)}</button></div>`);
		$fila.find("button").on("click", () => abrir(a));
		return $fila;
	}

	Object.assign(erpnext_dte_sv.asuntos, {
		asuntos: (lista) => $("<div></div>").append(lista.map(fila)),
		tarjeta: (titulo) =>
			$(`<div class="frappe-card mb-4 p-4">${titulo ? `<h4 class="mt-0">${e(titulo)}</h4>` : ""}</div>`),
		estado: ({ estado, empresa }) =>
			$(`<div class="d-flex flex-wrap mb-4" style="gap: var(--margin-sm)"></div>`).append(estado.map((f) =>
				$(`<a href="#" class="indicator-pill ${f.color}">${e(f.dato)}: ${e(f.situacion)}</a>`).on("click", (ev) => {
					ev.preventDefault();
					frappe.set_route("query-report", "Estado del conector", { empresa });
				}))),
		aviso: (titulo, revision) =>
			erpnext_dte_sv.asuntos.tarjeta(titulo).append(
				revision ? `<div class="text-muted">Última revisión: ${e(revision)}</div>` : ""),
	});

	// Arma una pantalla de la sección. Quien la abre llama a wrapper.leer, que pide los datos y recuerda la empresa elegida.
	erpnext_dte_sv.pantalla = (wrapper, titulo, metodo, dibujar) => {
		const page = frappe.ui.make_app_page({ parent: wrapper, title: titulo, single_column: true });
		let empresas;
		const $cuerpo = $(`<div class="p-3"></div>`).appendTo(page.body);
		const leer = () =>
			frappe.xcall(`erpnext_dte_sv.panel.${metodo}`, { empresa: localStorage.getItem(RECORDADA) }).then((r) => {
				$cuerpo.empty();
				page.set_secondary_action("Configuración", () => r.empresa
					? frappe.set_route("Form", "Emisor DTE", r.empresa) : frappe.set_route("List", "Emisor DTE"));
				if (!r.empresa) return;
				if (!empresas && r.empresas.length > 1) {
					empresas = page.add_field({
						fieldname: "empresa", fieldtype: "Select", label: "Empresa", options: r.empresas, default: r.empresa,
						change() {
							const elegida = empresas.get_value();
							if (!elegida || elegida === localStorage.getItem(RECORDADA)) return;
							localStorage.setItem(RECORDADA, elegida);
							leer();
						},
					});
				}
				dibujar($cuerpo, r, page);
			});
		wrapper.leer = leer;
	};
})();

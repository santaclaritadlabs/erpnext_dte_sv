// La vista «Reporte» de Frappe de un registro del conector: columnas iniciales, enlaces en sus celdas y botones a la vista.
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.escapar = frappe.utils.escape_html;
erpnext_dte_sv.color_del_estado = (doctype, estado) =>
	(frappe.get_meta(doctype).states.find((s) => s.title === estado)?.color || "Gray").toLowerCase();
erpnext_dte_sv.enlace_al_registro = (doctype, texto, nombre) =>
	`<a href="${frappe.utils.get_form_link(doctype, nombre)}">${erpnext_dte_sv.escapar(texto)}</a>`;
erpnext_dte_sv.descarga_de_archivo = (nombre, archivo) =>
	`/api/method/erpnext_dte_sv.archivos.descargar?nombre=${encodeURIComponent(nombre)}&archivo=${encodeURIComponent(archivo)}`;
erpnext_dte_sv.celda_de_estado = (doctype) => (valor) =>
	`<span class="indicator-pill ${erpnext_dte_sv.color_del_estado(doctype, valor)}">${erpnext_dte_sv.escapar(valor)}</span>`;
// base(nombre, fila): cómo empiezan los nombres de sus archivos.
erpnext_dte_sv.celda_de_archivos = (base) => (valor, nombre, fila) =>
	(valor || "").split(", ").filter(Boolean).map((tipo) =>
		`<a target="_blank" href="${erpnext_dte_sv.descarga_de_archivo(nombre, `${base(nombre, fila)}.${tipo.toLowerCase()}`)}">${
			tipo === "PDF" ? "PDF" : "JSON"}</a>`).join(" · ");

// La empresa y el ambiente con que se abre la lista: los que la persona eligió la última vez en esta sección.
erpnext_dte_sv.empresa_en_uso = () => {
	const emisores = frappe.boot.dte_emisores || {};
	const recordada = localStorage.getItem("dte_empresa");
	const empresa = recordada in emisores ? recordada : Object.keys(emisores)[0];
	return empresa ? { empresa, ambiente: emisores[empresa] } : null;
};

// columnas y anchos: {computadora, celular}. celdas: {campo: (valor, nombre, fila) => html}. ocultos: campos que no se ofrecen.
// botones: las opciones del menú que además van a la vista.
erpnext_dte_sv.vista_reporte = function (lista, { doctype, titulo, columnas, anchos, celdas, ocultos, botones }) {
	const aparato = frappe.is_mobile() ? "celular" : "computadora";
	const iniciales = () => ["name", ...columnas[aparato]].map((c) => [c, doctype]);

	function columna(construir, campo) {
		if (ocultos.includes(campo[0])) return;
		const c = construir(campo);
		if (!c || campo[1] !== doctype) return c;
		c.width = c.width || anchos[aparato][campo[0]];
		const celda = celdas[campo[0]];
		if (celda) {
			const original = c.format;
			c.format = (valor, fila, ...resto) => {
				const nombre = Array.isArray(fila) && fila.find((x) => x.doctype === doctype)?.name;
				return nombre ? celda(valor, nombre, lista.data.find((d) => d.name === nombre)) : original(valor, fila, ...resto);
			};
		}
		return c;
	}

	function boton_columnas(del_menu) {
		lista.page.add_button("Columnas", () => {
			$(document).one("frappe.ui.Dialog:shown", () => {
				cur_dialog.set_secondary_action_label("Restablecer");
				cur_dialog.set_secondary_action(() => {
					cur_dialog.hide();
					lista.fields = iniciales();
					lista.columns = null;
					lista.datatable?.destroy();
					lista.datatable = null;
					lista.refresh();
				});
			});
			del_menu("Pick Columns").action();
		});
	}

	// Sin el filtro de ambiente, cada fila dice el suyo.
	function decir_el_ambiente() {
		const filtrado = lista.filter_area.get().some(([, campo]) => campo === "ambiente");
		if (filtrado || lista.fields.some(([campo]) => campo === "ambiente")) return;
		lista.fields.push(["ambiente", doctype]);
		lista.build_fields();
		lista.setup_columns();
		lista.datatable = null;
	}

	lista.page_title = titulo;
	lista.set_title();
	lista.set_breadcrumbs();
	const guardar = lista.save_view_user_settings.bind(lista);
	const elegidas = lista.view_user_settings.fields;
	if (frappe.is_mobile()) {
		// En el celular se empieza con menos columnas, sin cambiar las que la persona eligió en la computadora.
		lista.save_view_user_settings = ({ fields, ...resto }) => guardar(resto);
	}
	if (frappe.is_mobile() || !elegidas) lista.fields = iniciales();
	const construir = lista.build_column.bind(lista);
	lista.build_column = (campo) => columna(construir, campo);

	const del_menu = (nombre) => lista.menu_items.find((m) => m.label === __(nombre));
	boton_columnas(del_menu);
	const antes_de_leer = lista.before_refresh.bind(lista);
	lista.before_refresh = () => antes_de_leer().then(decir_el_ambiente);
	botones.forEach((nombre) => {
		const opcion = del_menu(nombre);
		if (opcion) lista.page.add_button(__(nombre), opcion.action);
	});
};

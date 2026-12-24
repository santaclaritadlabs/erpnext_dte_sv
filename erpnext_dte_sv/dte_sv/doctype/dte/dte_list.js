// «DTE y eventos»: el registro DTE en la vista «Reporte» de Frappe, con sus columnas iniciales y sus enlaces.
(() => {
	const COLUMNAS = ["fecha_emision", "numero_control", "tipo_dte", "receptor", "total_pagar", "estado", "descargables"];
	const COLUMNAS_EN_CELULAR = ["receptor", "total_pagar", "estado", "numero_control"];
	const ANCHOS = { fecha_emision: 115, numero_control: 325, tipo_dte: 105, receptor: 125, total_pagar: 110, estado: 125, descargables: 100 };
	const ANCHOS_EN_CELULAR = { ...ANCHOS, receptor: 100, total_pagar: 95 };

	const seguro = frappe.utils.escape_html;
	const color = (estado) =>
		(frappe.get_meta("DTE").states.find((s) => s.title === estado)?.color || "Gray").toLowerCase();
	const abre = (texto, nombre) => `<a href="${frappe.utils.get_form_link("DTE", nombre)}">${seguro(texto)}</a>`;
	const archivo = (nombre, tipo) =>
		`<a target="_blank" href="/api/method/erpnext_dte_sv.conservacion.descargar?nombre=${encodeURIComponent(nombre)}` +
		`&archivo=${encodeURIComponent(`${nombre}.${tipo.toLowerCase()}`)}">${tipo === "PDF" ? "PDF" : "JSON"}</a>`;
	const CELDAS = {
		numero_control: (valor, nombre) => abre(valor || "Sin número", nombre),
		receptor: (valor, nombre) => abre(valor || "", nombre),
		estado: (valor) => `<span class="indicator-pill ${color(valor)}">${seguro(valor)}</span>`,
		descargables: (valor, nombre) =>
			(valor || "").split(", ").filter(Boolean).map((tipo) => archivo(nombre, tipo)).join(" · "),
	};

	function columna(construir, campo) {
		// El nombre del registro es el código de generación, que ya es un campo que se puede agregar.
		if (["name", "docstatus"].includes(campo[0])) return;
		const c = construir(campo);
		if (!c || campo[1] !== "DTE") return c;
		c.width = c.width || (frappe.is_mobile() ? ANCHOS_EN_CELULAR : ANCHOS)[campo[0]];
		const celda = CELDAS[campo[0]];
		if (celda) {
			const original = c.format;
			c.format = (valor, fila, ...resto) => {
				const nombre = Array.isArray(fila) && fila.find((x) => x.doctype === "DTE")?.name;
				return nombre ? celda(valor, nombre) : original(valor, fila, ...resto);
			};
		}
		return c;
	}

	function boton_columnas(lista, del_menu) {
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
	function decir_el_ambiente(lista) {
		const filtrado = lista.filter_area.get().some(([, campo]) => campo === "ambiente");
		if (filtrado || lista.fields.some(([campo]) => campo === "ambiente")) return;
		lista.fields.push(["ambiente", "DTE"]);
		lista.build_fields();
		lista.setup_columns();
		lista.datatable = null;
	}

	const iniciales = () =>
		["name", ...(frappe.is_mobile() ? COLUMNAS_EN_CELULAR : COLUMNAS)].map((c) => [c, "DTE"]);

	function preparar(lista) {
		lista.page_title = "DTE y eventos";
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
		boton_columnas(lista, del_menu);
		const antes_de_leer = lista.before_refresh.bind(lista);
		lista.before_refresh = () => antes_de_leer().then(() => decir_el_ambiente(lista));
		["Print", "Export"].forEach((nombre) => {
			const opcion = del_menu(nombre);
			if (opcion) lista.page.add_button(__(nombre), opcion.action);
		});
	}

	function de_la_empresa() {
		const emisores = frappe.boot.dte_emisores || {};
		const recordada = localStorage.getItem("dte_empresa");
		const empresa = recordada in emisores ? recordada : Object.keys(emisores)[0];
		return empresa ? [["empresa", "=", empresa], ["ambiente", "=", emisores[empresa]]] : [];
	}

	frappe.listview_settings["DTE"] = {
		filters: [["fecha_emision", "Timespan", "this month"], ...de_la_empresa()],
		get_indicator: (doc) => [doc.estado, color(doc.estado), `estado,=,${doc.estado}`],
		onload: (lista) => lista.view_name === "Report" && !lista.report_name && preparar(lista),
	};
})();

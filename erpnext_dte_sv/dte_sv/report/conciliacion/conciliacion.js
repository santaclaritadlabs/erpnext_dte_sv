{% include "erpnext_dte_sv/public/js/periodo.js" %}
{% include "erpnext_dte_sv/public/js/columnas.js" %}
{% include "erpnext_dte_sv/public/js/recibidos.js" %}

(() => {
	const REPORTE = "Conciliacion";
	const ACCION = "accion";
	const EN_CELULAR = { documento: 197, situacion: 122, accion: 145, contraparte: 140, total: 90 };
	const DOCUMENTOS = ["Sales Invoice", "POS Invoice", "Purchase Invoice", "Delivery Note", "Stock Entry",
		"Liquidacion a Mandante DTE", "Donacion recibida DTE"];

	frappe.query_reports[REPORTE] = {
		filters: erpnext_dte_sv.periodo([
			{ fieldname: "documento", label: "Tipo de documento", fieldtype: "Select",
				options: [{ value: "", label: "" }, ...DOCUMENTOS.map((d) => ({ value: d, label: __(d) }))] },
			{ fieldname: "sin_dte", label: "Mostrar también los que no llevan DTE", fieldtype: "Check" },
			{ fieldname: "columnas", label: "Columnas", fieldtype: "Data", hidden: 1 },
		]),
		export_hidden_cols: true,
		get_datatable_options: (opciones) => frappe.is_mobile()
			? { ...opciones, columns: Object.entries(EN_CELULAR).map(([campo, width]) => ({ ...opciones.columns.find((c) => c.fieldname === campo), width })) }
			: opciones,
		formatter(valor, fila, columna, datos, original) {
			if (!datos) return original(valor, fila, columna, datos);
			if (columna.fieldname === ACCION) {
				if (!valor) return "";
				const [que, con] = /^(Subir|Agregar) /.test(valor) ? ["sube", { doctype: datos.doctype, documento: datos.documento, accion: valor }] : ["abre", datos.abre];
				return `<button type="button" class="btn btn-default btn-xs" data-${que}="${frappe.utils.escape_html(JSON.stringify(con))}">${valor}</button>`;
			}
			if (columna.fieldname === "situacion") return `<span class="indicator-pill ${datos.color}">${valor}</span>`;
			return original(valor, fila, columna, datos);
		},
		onload(reporte) {
			reporte.get_no_result_message = () => frappe.ui.empty_state({ icon: "check", title: "Nada por revisar" })[0].outerHTML;
			// En el celular las cifras van de dos en dos, para que la lista quede cerca.
			if (frappe.is_mobile()) reporte.$summary.css({ display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", gap: "16px" });
			const columnas = reporte.get_filter("columnas");
			const poner = (elegidas) => (columnas.value = elegidas.join(","));
			if (frappe.model.can_export("DTE")) reporte.page.add_button(__("Export"), () => reporte.export_report());
			if (!frappe.is_mobile()) {
				reporte.boton_columnas = reporte.page.add_button("Columnas", () =>
					erpnext_dte_sv.columnas.elegir(REPORTE, reporte.columns.filter((c) => c.fieldname !== ACCION), (elegidas) => {
						poner(elegidas);
						reporte.refresh();
					}));
			}
			reporte.$report.off("click.dte").on("click.dte", "[data-abre]", (ev) => frappe.set_route("Form", ...JSON.parse(ev.currentTarget.dataset.abre)))
				.on("click.dte", "[data-sube]", (ev) => erpnext_dte_sv.recibidos.subir_el_que_falta(
					{ ...JSON.parse(ev.currentTarget.dataset.sube), empresa: reporte.get_filter_value("empresa") }, () => reporte.refresh()));
			reporte.$summary.off("click.dte").on("click.dte", "[data-saldos]", (ev) => {
				ev.preventDefault();
				reporte.set_filter_value("sin_dte", 1);
			});
			return erpnext_dte_sv.columnas.leer(REPORTE).then(poner);
		},
		after_refresh(reporte) {
			if (frappe.is_mobile()) {
				reporte.$summary.find(".summary-item").css({ margin: 0, minWidth: 0, height: "auto" });
				reporte.$summary.find(".summary-label").css({ whiteSpace: "normal" });
			}
			reporte.boton_columnas?.toggle(Boolean(reporte.data?.length));
			// «Saldos iniciales, sin DTE» abre la lista que los tiene.
			const $saldos = reporte.$summary.find(".summary-item").filter((_, n) => n.innerText.includes("Saldos iniciales"));
			if ($saldos.length && !reporte.get_filter_value("sin_dte")) $saldos.find(".summary-label").wrapInner(`<a href="#" data-saldos style="text-decoration: underline"></a>`);
		},
	};
})();

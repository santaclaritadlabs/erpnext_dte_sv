{% include "erpnext_dte_sv/public/js/periodo.js" %}

(() => {
	// El número abre «DTE y eventos» con lo que cuenta.
	const enlace = (texto, filtros) =>
		`<a href="#" style="text-decoration: underline" data-filtros="${frappe.utils.escape_html(JSON.stringify(filtros))}">${texto}</a>`;

	frappe.query_reports["Resumen del periodo"] = {
		filters: erpnext_dte_sv.periodo([
			{ fieldname: "vista", label: "Ver", fieldtype: "Select", options: ["Montos con sello", "Cantidades"], default: "Montos con sello" },
		]),
		export_hidden_cols: true, // el valor sin IVA, separado en gravado, exento, no sujeto, exportación y otro valor
		// En el celular caben el documento y su total.
		get_datatable_options: (opciones) => frappe.is_mobile()
			? { ...opciones, columns: opciones.columns.filter((c) => ["documento", "total"].includes(c.fieldname)).map((c) => ({ ...c, width: c.fieldname === "total" ? 110 : 190 })) }
			: opciones,
		formatter(valor, fila, columna, datos, original) {
			if (!datos) return original(valor, fila, columna, datos);
			const vacio = valor === undefined || valor === null || valor === "";
			if (vacio) return "";
			let texto = original(valor, fila, columna, datos);
			if (columna.fieldname === "documento") {
				texto = datos.nivel ? `<span style="padding-left: var(--padding-md)">${texto}</span>` : texto;
			} else if (columna.fieldtype === "Int" && datos.filtros) {
				const del_estado = "nivel" in datos || columna.fieldname === "total" ? {} : { estado: columna.fieldname };
				texto = enlace(texto, { ...datos.filtros, ...del_estado });
			}
			return datos.nivel === 0 ? `<b>${texto}</b>` : texto;
		},
		onload(reporte) {
			if (frappe.model.can_export("DTE")) reporte.page.add_button(__("Export"), () => reporte.export_report());
			reporte.$report.on("click", "[data-filtros]", (ev) => {
				ev.preventDefault();
				frappe.set_route("List", "DTE", "Report", JSON.parse(ev.currentTarget.dataset.filtros));
			});
		},
	};
})();

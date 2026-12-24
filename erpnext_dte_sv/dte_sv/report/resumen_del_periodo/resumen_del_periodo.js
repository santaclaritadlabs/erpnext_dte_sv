(() => {
	const emisores = frappe.boot.dte_emisores || {};
	const recordada = localStorage.getItem("dte_empresa");
	const empresa = recordada in emisores ? recordada : Object.keys(emisores)[0];
	const mes_pasado = frappe.datetime.add_months(frappe.datetime.month_start(), -1);

	// El número abre «DTE y eventos» con lo que cuenta.
	const enlace = (texto, filtros) =>
		`<a href="#" style="text-decoration: underline" data-filtros="${frappe.utils.escape_html(JSON.stringify(filtros))}">${texto}</a>`;

	frappe.query_reports["Resumen del periodo"] = {
		filters: [
			{ fieldname: "empresa", label: "Empresa", fieldtype: "Link", options: "Emisor DTE", reqd: 1, default: empresa,
				on_change: (reporte) => {
					reporte.set_filter_value({ ambiente: emisores[reporte.get_filter_value("empresa")], establecimiento: "" });
					reporte.refresh();
				} },
			{ fieldname: "desde", label: "Desde", fieldtype: "Date", reqd: 1, default: mes_pasado },
			{ fieldname: "hasta", label: "Hasta", fieldtype: "Date", reqd: 1, default: frappe.datetime.add_days(frappe.datetime.month_start(), -1) },
			{ fieldname: "vista", label: "Ver", fieldtype: "Select", options: ["Montos con sello", "Cantidades"], default: "Montos con sello" },
			{ fieldname: "establecimiento", label: "Establecimiento", fieldtype: "Link", options: "Establecimiento DTE",
				get_query: () => ({ filters: { emisor: frappe.query_report.get_filter_value("empresa") } }) },
			// Un emisor en Pruebas solo tiene DTE de Pruebas.
			{ fieldname: "ambiente", label: "Ambiente", fieldtype: "Select", options: ["Producción", "Pruebas"], default: emisores[empresa],
				depends_on: "eval:(frappe.boot.dte_emisores || {})[doc.empresa] === 'Producción'" },
		],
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

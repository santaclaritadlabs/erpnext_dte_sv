// Los filtros que comparten los reportes de «Cierre del mes».
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.periodo = (() => {
	const emisores = frappe.boot.dte_emisores || {};
	const recordada = localStorage.getItem("dte_empresa");
	const empresa = recordada in emisores ? recordada : Object.keys(emisores)[0];
	const mes_pasado = frappe.datetime.add_months(frappe.datetime.month_start(), -1);
	return (propios) => [
		{ fieldname: "empresa", label: "Empresa", fieldtype: "Link", options: "Emisor DTE", reqd: 1, default: empresa,
			on_change: (reporte) => {
				reporte.set_filter_value({ ambiente: emisores[reporte.get_filter_value("empresa")], establecimiento: "" });
				reporte.refresh();
			} },
		{ fieldname: "desde", label: "Desde", fieldtype: "Date", reqd: 1, default: mes_pasado },
		{ fieldname: "hasta", label: "Hasta", fieldtype: "Date", reqd: 1, default: frappe.datetime.add_days(frappe.datetime.month_start(), -1) },
		...propios,
		{ fieldname: "establecimiento", label: "Establecimiento", fieldtype: "Link", options: "Establecimiento DTE",
			get_query: () => ({ filters: { emisor: frappe.query_report.get_filter_value("empresa") } }) },
		// Un emisor en Pruebas solo tiene DTE de Pruebas.
		{ fieldname: "ambiente", label: "Ambiente", fieldtype: "Select", options: ["Producción", "Pruebas"], default: emisores[empresa],
			depends_on: "eval:(frappe.boot.dte_emisores || {})[doc.empresa] === 'Producción'" },
	];
})();

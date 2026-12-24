frappe.query_reports["Renta retenida a proveedores"] = {
	filters: [
		{ fieldname: "company", label: __("Empresa"), fieldtype: "Link", options: "Company", reqd: 1, default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "ano", label: __("Año"), fieldtype: "Int", reqd: 1, default: Number(frappe.datetime.get_today().slice(0, 4)) },
		{ fieldname: "mes", label: __("Mes"), fieldtype: "Select", default: String(Number(frappe.datetime.get_today().slice(5, 7))),
			options: ["Todo el año", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
				.map((label, i) => ({ value: String(i), label: __(label) })) },
		{ fieldname: "vista", label: __("Ver"), fieldtype: "Select", default: "Resumen del F14", options: ["Resumen del F14", "Detalle"] },
	],
};
